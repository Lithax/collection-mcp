"""Settings: where the router is, which token to use, and the saved profiles (the config file).

Precedence, highest first: command-line flag, environment variable, the selected profile, built-in default.
A token is never accepted as a plain flag (it would land in shell history and `ps`): use `routerctl login`,
$ROUTERCTL_TOKEN, or --token-file.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse, urlunparse

from .errors import ConfigError

DEFAULT_URL = "http://172.17.0.1:10443/mcp"
DEFAULT_TIMEOUT = 60.0
DEFAULT_SANDBOX_SERVER = "sandbox"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def normalize_url(raw: str) -> str:
    """Accept host:port, http(s)://host:port or a full URL. The MCP endpoint defaults to /mcp."""
    raw = (raw or "").strip()
    if not raw:
        raise ConfigError("the router URL is empty")
    if "://" not in raw:
        raw = "http://" + raw
    u = urlparse(raw)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ConfigError(f"not a usable router URL: {raw!r}", hint="for example http://172.17.0.1:10443/mcp")
    if u.username or u.password:
        raise ConfigError("do not put credentials in the URL", hint="use `routerctl login` or --token-file")
    return urlunparse((u.scheme, u.netloc, u.path.rstrip("/") or "/mcp", "", "", ""))


def check_token(token: str) -> str:
    """Strip and validate (a token ends up in an HTTP header, so no spaces or control characters)."""
    token = (token or "").strip()
    if not token:
        raise ConfigError("the token is empty")
    if any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ConfigError("the token contains spaces or non-ASCII characters", hint="copy it again, as one line")
    return token


def check_profile_name(name: str) -> str:
    if not _NAME.fullmatch(name or ""):
        raise ConfigError(f"bad profile name {name!r}", hint="letters, digits, . _ - (at most 64)")
    return name


def mask(token: str | None) -> str:
    """Enough to recognise a token, never enough to use it."""
    if not token:
        return "(none)"
    return (token[:5] if token.startswith("mcpr_") else "") + f"... ({len(token)} chars)"


@dataclass(frozen=True)
class Settings:
    url: str = DEFAULT_URL
    token: str | None = field(default=None, repr=False)
    token_source: str = "none"
    profile: str = "default"
    timeout: float = DEFAULT_TIMEOUT  # seconds without any data from the router
    sandbox_server: str = DEFAULT_SANDBOX_SERVER  # the router's name for the sandbox server
    handle: str | None = None
    verbose: bool = False

    @property
    def base_url(self) -> str:
        """The router without the /mcp endpoint (where /admin/... lives)."""
        return self.url[: -len("/mcp")] if self.url.endswith("/mcp") else self.url


class ConfigStore:
    """The config file: {"default": "name", "profiles": {"name": {"url": ..., "token": ...}}}, mode 0600."""

    def __init__(self, path: Path | str | None = None, env: Mapping[str, str] | None = None):
        env = os.environ if env is None else env
        if path:
            self.path = Path(path).expanduser()
        elif env.get("ROUTERCTL_CONFIG"):
            self.path = Path(env["ROUTERCTL_CONFIG"]).expanduser()
        else:
            base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
            self.path = Path(base) / "routerctl" / "config.json"

    def _load(self) -> dict[str, Any]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"profiles": {}}
        except OSError as e:
            raise ConfigError(f"cannot read {self.path}: {e.strerror}") from None
        try:
            data = json.loads(text)
        except ValueError as e:
            raise ConfigError(f"{self.path} is not valid JSON ({e})") from None
        if not isinstance(data, dict) or not isinstance(data.get("profiles", {}), dict):
            raise ConfigError(f'{self.path} has an unexpected layout (want {{"profiles": {{...}}}})')
        data.setdefault("profiles", {})
        return data

    def _write(self, data: dict[str, Any]) -> None:
        folder = self.path.parent
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".config-", suffix=".tmp")  # mkstemp creates 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=True)
                f.write("\n")
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def profiles(self) -> dict[str, dict[str, Any]]:
        return {k: v for k, v in self._load()["profiles"].items() if isinstance(v, dict)}

    def default_profile(self) -> str | None:
        name = self._load().get("default")
        return name if isinstance(name, str) else None

    def save_profile(self, name: str, *, url: str, token: str | None = None, token_file: str | None = None,
                     make_default: bool = False) -> None:
        check_profile_name(name)
        data = self._load()
        entry: dict[str, Any] = {"url": url}
        if token:
            entry["token"] = token
        if token_file:
            entry["token_file"] = token_file
        data["profiles"][name] = entry
        if make_default or not data.get("default"):
            data["default"] = name
        self._write(data)

    def remove_profile(self, name: str) -> bool:
        data = self._load()
        if data["profiles"].pop(name, None) is None:
            return False
        if data.get("default") == name:
            data.pop("default", None)
        self._write(data)
        return True

    def set_default(self, name: str) -> bool:
        """Make a saved profile the default one; False if there is no such profile."""
        data = self._load()
        if name not in data["profiles"]:
            return False
        data["default"] = name
        self._write(data)
        return True

    def insecure(self) -> bool:
        """True if the file holds a token and other users can read it."""
        try:
            mode = self.path.stat().st_mode
        except OSError:
            return False
        if os.name != "posix" or not (mode & 0o077):
            return False
        return any("token" in p for p in self.profiles().values())


def read_token_file(path: str) -> str:
    p = Path(path).expanduser()
    try:
        lines = p.read_text(encoding="utf-8").strip().splitlines()
    except OSError as e:
        raise ConfigError(f"cannot read the token file {p}: {e.strerror}") from None
    if not lines:
        raise ConfigError(f"the token file {p} is empty")
    return check_token(lines[0])


def _number(value: Any, what: str) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{what} must be a number of seconds, got {value!r}") from None
    if n <= 0:
        raise ConfigError(f"{what} must be greater than zero")
    return n


def _handle(value: Any) -> str | None:
    if not value:
        return None
    value = str(value).strip()
    if not re.fullmatch(r"rh_[A-Za-z0-9_-]+", value):
        raise ConfigError(f"not a chat handle: {value!r}", hint="mint one with: routerctl handle open")
    return value


def resolve(flags: Mapping[str, Any], env: Mapping[str, str], store: ConfigStore) -> Settings:
    """Combine flags, environment and the saved profile into Settings. `flags` holds only what the user gave."""
    asked = flags.get("profile") or env.get("ROUTERCTL_PROFILE")
    profiles = store.profiles()
    name = asked or store.default_profile() or "default"
    if asked and name not in profiles:
        raise ConfigError(f"no saved profile named {name!r} in {store.path}",
                          hint=f"create it with: routerctl login --name {name}")
    prof = profiles.get(name, {})

    url = normalize_url(flags.get("url") or env.get("ROUTERCTL_URL") or prof.get("url") or DEFAULT_URL)

    token: str | None = None
    source = "none"
    if flags.get("token_file"):
        token, source = read_token_file(flags["token_file"]), "--token-file"
    elif env.get("ROUTERCTL_TOKEN"):
        token, source = check_token(env["ROUTERCTL_TOKEN"]), "$ROUTERCTL_TOKEN"
    elif env.get("ROUTERCTL_TOKEN_FILE"):
        token, source = read_token_file(env["ROUTERCTL_TOKEN_FILE"]), "$ROUTERCTL_TOKEN_FILE"
    elif prof.get("token_file"):
        token, source = read_token_file(prof["token_file"]), f"profile {name} (token file)"
    elif prof.get("token"):
        token, source = check_token(str(prof["token"])), f"profile {name}"

    timeout = _number(flags.get("net_timeout") or env.get("ROUTERCTL_TIMEOUT") or prof.get("timeout")
                      or DEFAULT_TIMEOUT, "the network timeout")
    return Settings(
        url=url,
        token=token,
        token_source=source,
        profile=name,
        timeout=timeout,
        sandbox_server=(flags.get("sandbox_server") or env.get("ROUTERCTL_SANDBOX_SERVER")
                        or prof.get("sandbox_server") or DEFAULT_SANDBOX_SERVER),
        handle=_handle(flags.get("handle") or env.get("ROUTERCTL_HANDLE")),
        verbose=bool(flags.get("verbose")),
    )
