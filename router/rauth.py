"""
Identities, ACL tokens, grants, chat handles and identity assertions for the router.

Model
  identity     who owns things (you). Carries the grants; can have sign-in accounts ("github:123").
  connection   one app of that identity (claude-work, chatgpt, a CI job). May only NARROW the grants.
  token        a signed, expiring credential for one connection. May only narrow further.
  profile      named tool-list preferences (what is advertised / exposable / aliased). Never a permission.
  handle       names one chat. Minted by the router, bound to identity + connection.

Grants are "server.tool" globs; a leading "-" denies; deny wins; nothing matching = denied. A bare "sandbox"
means "sandbox.*" and "*" means everything.

The store (auth.json, the signing key) lives in ROUTER_AUTH_DIR, default ~/.config/mcp-router. Keep it OUT of any
folder a sandbox can mount: whoever reads the key can mint tokens.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

ISSUER = "mcp-router"
TOKEN_PREFIX = "mcpr_"
HANDLE_PREFIX = "rh_"
USES = ("mcp", "events", "notice", "admin")  # what a token is good for; one use per token
DEFAULT_TTL = 30 * 86400  # only the fallback: what a new token gets is the `default_ttl_days` setting (AuthStore.default_ttl)
_UNSET: Any = object()  # "no ttl given", as opposed to an explicit None
DEFAULT_SETTINGS: dict[str, Any] = {
    "max_ttl_days": 365,
    "default_ttl_days": 30,  # what `token issue` gives when no expiry is asked for
    "lease_ttl_seconds": 900,
    "expose_hint_after": 3,  # proxied calls to one tool before the once-only hint; 0 = no hint
    "webhooks": [],
}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_HANDLE = re.compile(r"rh_([0-9a-f]{10})-([0-9a-f]{12})")
_ICON_PRESET = re.compile(r"preset:[a-z0-9][a-z0-9_-]{0,31}")
_ICON_DATA_URL = re.compile(r"data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+")
_ICON_DATA_URL_MAX = 65536
_GROUP_MAX = 40


@dataclass(frozen=True)
class SettingSpec:
    """One setting the admin API and `auth settings` may change.

    Only lifetimes are listed on purpose: `oauth` (client secrets), `webhooks` (signing secrets) and `base_url` are edited
    in auth.json on the router host, never through an API a token can reach. `default` None means "the library's own"
    (the setting is then simply not passed on).
    """

    key: str
    unit: str
    minimum: int
    maximum: int
    default: int | None
    restart: bool  # True: read once at start-up, so a change needs a router restart
    about: str


EDITABLE: tuple[SettingSpec, ...] = (
    SettingSpec("max_ttl_days", "days", 1, 3650, 365, False,
                "the longest expiry `token issue` accepts (tokens that already exist keep theirs)"),
    SettingSpec("default_ttl_days", "days", 1, 3650, 30, False,
                "the expiry a new token gets when none is asked for (never above max_ttl_days)"),
    SettingSpec("oauth_access_ttl_seconds", "seconds", 60, 366 * 86400, None, True,
                "how long the access token of the router's own sign-in works (library default: 1 hour when the sign-in "
                "provider issues refresh tokens, 1 year when it does not; it can only be shortened below that for a "
                "provider without refresh tokens, such as a GitHub OAuth App)"),
    SettingSpec("oauth_grant_days", "days", 1, 3650, None, True,
                "how long an app stays signed in through refresh when the provider gives no end date of its own "
                "(library default: 365)"),
    SettingSpec("oauth_registration_days", "days", 1, 3650, None, True,
                "how long an app's dynamic client registration is kept before it has to register again "
                "(library default: never)"),
)
EDITABLE_KEYS = tuple(s.key for s in EDITABLE)


def looks_like_handle(value: object) -> bool:
    """True when `value` has the shape of a chat handle. It does not prove the handle is valid or owned: see owns()."""
    return isinstance(value, str) and _HANDLE.fullmatch(value) is not None


class AuthError(ValueError):
    """A request to the auth store that can't be done (bad name, unknown identity, ...)."""


def default_dir() -> Path:
    if os.environ.get("ROUTER_AUTH_DIR"):
        return Path(os.environ["ROUTER_AUTH_DIR"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "mcp-router"


def check_name(name: str, what: str = "name") -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise AuthError(f"invalid {what} {name!r}: use letters, digits, . _ - (at most 64)")
    return name


def check_icon(value: Any) -> str | None:
    """Validate an optional icon descriptor: preset:<id>, glyph:<text>, or a small raster data URL.
    Returns None when empty/None (clearing the override so the client uses its default matcher)."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise AuthError("icon must be a string or null")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise AuthError("icon must not contain control characters")
    if value.startswith("preset:"):
        if not _ICON_PRESET.fullmatch(value):
            raise AuthError(f"invalid preset icon {value!r}")
        return value
    if value.startswith("glyph:"):
        glyph = value[6:]
        if not glyph.strip() or len(glyph) > 8 or len(glyph.encode("utf-8")) > 24:
            raise AuthError("glyph icon must be 1 to 4 visible characters (or one emoji)")
        if "<" in glyph or ">" in glyph:
            raise AuthError("glyph icon must not contain angle brackets")
        return f"glyph:{glyph.strip()}"
    if value.startswith("data:"):
        if len(value) > _ICON_DATA_URL_MAX:
            raise AuthError(f"icon image is too large (max {_ICON_DATA_URL_MAX // 1024} KB encoded)")
        if not _ICON_DATA_URL.fullmatch(value):
            raise AuthError("icon image must be a base64 PNG, JPEG, WebP, or GIF data URL (SVG is not allowed)")
        return value
    raise AuthError("invalid icon: use preset:<id>, glyph:<text>, or a small PNG/JPEG/WebP/GIF data URL")


def check_group(value: Any, *, allow_none_marker: bool = True) -> str | None:
    """Validate an optional connection group name. None/empty clears back to auto-grouping; 'none' forces ungrouped."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise AuthError("group must be a string or null")
    text = value.strip()
    if not text:
        return None
    if len(text) > _GROUP_MAX:
        raise AuthError(f"group name must be at most {_GROUP_MAX} characters")
    if "/" in text or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise AuthError("group name must not contain slashes or control characters")
    if not allow_none_marker and text.lower() == "none":
        raise AuthError("group name 'none' is reserved for ungrouped connections")
    return text


# --------------------------------------------------------------------------
# Grants
# --------------------------------------------------------------------------
def split_grant(pattern: str) -> tuple[bool, str, str]:
    """'-sandbox.delete_*' -> (True, 'sandbox', 'delete_*'). A pattern without a dot means all its tools."""
    deny = pattern.startswith("-")
    body = pattern[1:] if deny else pattern
    server, dot, tool = body.partition(".")
    return deny, server, tool if dot else "*"


def check_grants(patterns: Any) -> list[str]:
    if not isinstance(patterns, (list, tuple)):
        raise AuthError("grants must be a list of patterns")
    for p in patterns:
        if not isinstance(p, str):
            raise AuthError(f"invalid grant {p!r}")
        _, server, tool = split_grant(p)
        if not server or not tool:
            raise AuthError(f"invalid grant {p!r}: write server.tool, e.g. 'sandbox.*' or '-github.delete_*'")
    return list(patterns)


def match_any(patterns: Any, server: str, tool: str) -> bool:
    """Does any (non-deny) 'server.tool' glob match?"""
    for p in patterns:
        deny, s, t = split_grant(p)
        if not deny and fnmatch.fnmatchcase(server, s) and fnmatch.fnmatchcase(tool, t):
            return True
    return False


def layer_allows(layer: Any, server: str, tool: str) -> bool:
    for p in layer:
        deny, s, t = split_grant(p)
        if deny and fnmatch.fnmatchcase(server, s) and fnmatch.fnmatchcase(tool, t):
            return False
    return match_any(layer, server, tool)


def layer_sees(layer: Any, server: str) -> bool:
    """Could this layer allow any tool of `server`?"""
    parts = [split_grant(p) for p in layer]
    if any(d and t == "*" and fnmatch.fnmatchcase(server, s) for d, s, t in parts):
        return False
    return any(not d and fnmatch.fnmatchcase(server, s) for d, s, t in parts)


@dataclass(frozen=True)
class Principal:
    identity: str
    connection: str
    layers: tuple[tuple[str, ...], ...]  # every layer must allow (identity, connection, token)
    profile: str | None = None
    token_id: str | None = None
    anonymous: bool = False

    @property
    def key(self) -> str:
        return f"{self.identity}/{self.connection}"

    def allows(self, server: str, tool: str) -> bool:
        return all(layer_allows(layer, server, tool) for layer in self.layers)

    def sees(self, server: str) -> bool:
        return all(layer_sees(layer, server) for layer in self.layers)


# The caller when auth is off (and the local user on stdio): everything allowed, as before auth existed.
ANONYMOUS = Principal("local", "local", (("*",),), anonymous=True)


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------
def _write_private(path: Path, data: bytes) -> None:
    """Atomic write, readable by the owner only."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def _create_once(path: Path, make: Callable[[], bytes]) -> bytes:
    """Read a secret file, creating it on first use (safe when two processes race)."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, make())
    finally:
        os.close(fd)
    try:
        os.link(tmp, path)  # fails if somebody else was first
    except FileExistsError:
        pass
    finally:
        os.unlink(tmp)
    return path.read_bytes()


class AuthStore:
    """auth.json + the signing key in one private folder. Re-read when the file changes."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else default_dir()
        self._cache: tuple[tuple[int, int, int], dict[str, Any]] | None = None
        self._used: dict[str, float] = {}
        self._seen: dict[str, float] = {}

    # -- reading and writing ------------------------------------------------
    @property
    def path(self) -> Path:
        return self.root / "auth.json"

    def data(self) -> dict[str, Any]:
        """The current content. A broken file raises: better to refuse everyone than to guess."""
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return {"identities": {}, "profiles": {}, "tokens": {}, "settings": {}, "groups": {}}
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        if self._cache is None or self._cache[0] != stamp:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for key in ("identities", "profiles", "tokens", "settings", "groups"):
                raw.setdefault(key, {})
            self._cache = (stamp, raw)
        return self._cache[1]

    def setting(self, key: str) -> Any:
        return self.data()["settings"].get(key, DEFAULT_SETTINGS.get(key))

    def default_ttl(self) -> int:
        """Seconds a new token lives when none is asked for (never more than the longest allowed)."""
        longest = int(self.setting("max_ttl_days")) * 86400
        return min(int(self.setting("default_ttl_days")) * 86400, longest)

    def settings_view(self) -> list[dict[str, Any]]:
        """The editable settings with their effective value, for the admin API and `auth settings`."""
        stored = self.data()["settings"]
        return [
            {
                "key": s.key,
                "value": stored.get(s.key, s.default),
                "default": s.default,
                "explicit": s.key in stored,
                "unit": s.unit,
                "minimum": s.minimum,
                "maximum": s.maximum,
                "restart": s.restart,
                "about": s.about,
            }
            for s in EDITABLE
        ]

    def set_settings(self, changes: dict[str, Any]) -> list[str]:
        """Change editable settings; None puts a setting back to its default. All or nothing.

        Returns the keys that changed AND are only read at start-up (so the router must be restarted for them).
        """
        if not isinstance(changes, dict) or not changes:
            raise AuthError("give at least one setting to change")
        specs = {s.key: s for s in EDITABLE}
        for key, value in changes.items():
            spec = specs.get(key)
            if spec is None:
                raise AuthError(f"unknown setting '{key}'; the editable ones are: {', '.join(EDITABLE_KEYS)}")
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                raise AuthError(f"{key} must be a whole number of {spec.unit}")
            if not spec.minimum <= value <= spec.maximum:
                raise AuthError(f"{key} must be between {spec.minimum} and {spec.maximum} {spec.unit}")

        def change(d: dict[str, Any]) -> list[str]:
            stored = d["settings"]
            moved: list[str] = []
            for key, value in changes.items():
                if value is None:
                    if stored.pop(key, None) is not None and specs[key].restart:
                        moved.append(key)
                elif stored.get(key) != value:
                    stored[key] = value
                    if specs[key].restart:
                        moved.append(key)
            longest = int(stored.get("max_ttl_days", DEFAULT_SETTINGS["max_ttl_days"]))
            normal = int(stored.get("default_ttl_days", DEFAULT_SETTINGS["default_ttl_days"]))
            if normal > longest:
                raise AuthError(
                    f"default_ttl_days ({normal}) cannot be above max_ttl_days ({longest}): change both in one call"
                )
            return moved

        return self.update(change)

    @contextlib.contextmanager
    def _locked(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.root / ".lock", "w") as fh:
            if fcntl is not None:
                fcntl.flock(fh, fcntl.LOCK_EX)
            yield

    def update(self, change: Callable[[dict[str, Any]], Any]) -> Any:
        """Read, change, write, under a lock."""
        with self._locked():
            data = json.loads(json.dumps(self.data()))
            out = change(data)
            _write_private(self.path, json.dumps(data, indent=2, sort_keys=True).encode())
            self._cache = None
            return out

    # -- keys and signatures ------------------------------------------------
    def private_key(self) -> bytes:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        def make() -> bytes:
            return Ed25519PrivateKey.generate().private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )

        return _create_once(self.root / "signing.key", make)

    def public_key(self) -> str:
        from cryptography.hazmat.primitives import serialization

        key = serialization.load_pem_private_key(self.private_key(), password=None)
        return (
            key.public_key()
            .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
            .decode()
        )

    def sign(self, claims: dict[str, Any]) -> str:
        import jwt

        return jwt.encode({"iss": ISSUER, **claims}, self.private_key(), algorithm="EdDSA")

    def verify(self, token: str, audience: str) -> dict[str, Any] | None:
        import jwt

        try:
            return jwt.decode(
                token,
                self.public_key(),
                algorithms=["EdDSA"],
                audience=audience,
                issuer=ISSUER,
                options={"require": ["exp", "jti", "sub"]},
            )
        except jwt.InvalidTokenError:
            return None

    # -- identities, connections, profiles ----------------------------------
    def set_identity(
        self,
        name: str,
        grants: list[str] | None = None,
        accounts: list[str] | None = None,
        disabled: bool | None = None,
        icon: Any = _UNSET,
    ) -> dict[str, Any]:
        check_name(name, "identity")
        if grants is not None:
            check_grants(grants)
        norm_icon = _UNSET if icon is _UNSET else check_icon(icon)

        def change(d: dict[str, Any]) -> dict[str, Any]:
            item = d["identities"].setdefault(name, {"grants": [], "accounts": [], "connections": {}, "disabled": False})
            if grants is not None:
                item["grants"] = list(grants)
            if accounts is not None:
                for other, o in d["identities"].items():
                    taken = set(accounts) & set(o.get("accounts", []))
                    if other != name and taken:
                        raise AuthError(f"account {sorted(taken)[0]} already belongs to identity '{other}'")
                item["accounts"] = list(accounts)
            if disabled is not None:
                item["disabled"] = bool(disabled)
            if norm_icon is not _UNSET:
                if norm_icon is None:
                    item.pop("icon", None)
                else:
                    item["icon"] = norm_icon
            return item

        return self.update(change)

    def remove_identity(self, name: str) -> None:
        def change(d: dict[str, Any]) -> None:
            if d["identities"].pop(name, None) is None:
                raise AuthError(f"unknown identity '{name}'")
            for jti in [j for j, t in d["tokens"].items() if t["identity"] == name]:
                d["tokens"][jti]["revoked"] = d["tokens"][jti].get("revoked") or int(time.time())

        self.update(change)

    def set_connection(
        self,
        identity: str,
        name: str,
        grants: list[str] | None = None,
        profile: str | None = None,
        disabled: bool | None = None,
        group: Any = _UNSET,
        icon: Any = _UNSET,
    ) -> dict[str, Any]:
        """Create or change a connection. profile="" removes the profile, grants=[] allows nothing."""
        check_name(name, "connection")
        if grants is not None:
            check_grants(grants)
        norm_group = _UNSET if group is _UNSET else check_group(group)
        norm_icon = _UNSET if icon is _UNSET else check_icon(icon)

        def change(d: dict[str, Any]) -> dict[str, Any]:
            owner = d["identities"].get(identity)
            if owner is None:
                raise AuthError(f"unknown identity '{identity}'")
            item = owner.setdefault("connections", {}).setdefault(name, {})
            if grants is not None:
                item["grants"] = list(grants)
            if profile is not None:
                if profile and profile not in d["profiles"]:
                    raise AuthError(f"unknown profile '{profile}'")
                item["profile"] = profile or None
            if disabled is not None:
                item["disabled"] = bool(disabled)
            if norm_group is not _UNSET:
                if norm_group is None:
                    item.pop("group", None)
                else:
                    item["group"] = norm_group
            if norm_icon is not _UNSET:
                if norm_icon is None:
                    item.pop("icon", None)
                else:
                    item["icon"] = norm_icon
            return item

        return self.update(change)

    def set_profile(
        self,
        name: str,
        expose: list[str] | None = None,
        exposable: list[str] | None = None,
        alias: dict[str, str] | None = None,
        auto_expose: bool | None = None,
        alias_expose: bool | None = None,
        icon: Any = _UNSET,
    ) -> dict[str, Any]:
        check_name(name, "profile")
        norm_icon = _UNSET if icon is _UNSET else check_icon(icon)
        for patterns in (expose, exposable):
            if patterns is not None:
                check_grants(patterns)
        for short, target in (alias or {}).items():
            check_name(short, "alias")
            if "." in short or "." not in target or "*" in target:
                raise AuthError(f"alias {short}={target}: the target is one tool, written server.tool")

        def change(d: dict[str, Any]) -> dict[str, Any]:
            item = d["profiles"].setdefault(name, {})
            for key, value in (("expose", expose), ("exposable", exposable), ("alias", alias)):
                if value is not None:
                    item[key] = value
            if auto_expose is not None:
                item["auto_expose"] = bool(auto_expose)
            if alias_expose is not None:
                item["alias_expose"] = bool(alias_expose)
            if norm_icon is not _UNSET:
                if norm_icon is None:
                    item.pop("icon", None)
                else:
                    item["icon"] = norm_icon
            return item

        return self.update(change)

    def groups(self) -> dict[str, dict[str, Any]]:
        return dict(sorted((self.data().get("groups") or {}).items()))

    def set_group(self, name: str, icon: Any = _UNSET) -> dict[str, Any]:
        group = check_group(name, allow_none_marker=False)
        if group is None:
            raise AuthError("group name must not be empty")
        norm_icon = _UNSET if icon is _UNSET else check_icon(icon)

        def change(d: dict[str, Any]) -> dict[str, Any]:
            groups = d.setdefault("groups", {})
            item = dict(groups.get(group) or {})
            if norm_icon is not _UNSET:
                if norm_icon is None:
                    item.pop("icon", None)
                else:
                    item["icon"] = norm_icon
            if item:
                groups[group] = item
            else:
                groups.pop(group, None)
            return item

        return self.update(change)

    def profile(self, name: str | None) -> dict[str, Any]:
        return self.data()["profiles"].get(name, {}) if name else {}

    # -- tokens -------------------------------------------------------------
    def issue(
        self,
        identity: str,
        connection: str,
        ttl: Any = _UNSET,
        grants: list[str] | None = None,
        use: str = "mcp",
        label: str = "",
    ) -> tuple[str, dict[str, Any]]:
        """A new token. It is returned once and never stored; its record is.

        Leaving `ttl` out gives the `default_ttl_days` setting. Every token expires: an explicit None is refused.
        """
        check_name(connection, "connection")
        if use not in USES:
            raise AuthError(f"use must be one of {', '.join(USES)}")
        if grants is not None:
            check_grants(grants)
        longest = int(self.setting("max_ttl_days")) * 86400
        if ttl is _UNSET:
            ttl = self.default_ttl()
        if not isinstance(ttl, int) or ttl <= 0 or ttl > longest:
            raise AuthError(f"a token needs an expiry between 1 second and {longest // 86400} days")
        now = int(time.time())
        jti = uuid.uuid4().hex[:16]
        record = {
            "identity": identity,
            "connection": connection,
            "grants": list(grants) if grants is not None else None,
            "use": use,
            "label": label,
            "created": now,
            "expires": now + ttl,
            "revoked": None,
        }

        def change(d: dict[str, Any]) -> None:
            owner = d["identities"].get(identity)
            if owner is None:
                raise AuthError(f"unknown identity '{identity}'")
            owner.setdefault("connections", {}).setdefault(connection, {})
            d["tokens"][jti] = record

        self.update(change)
        token = self.sign(
            {"aud": ISSUER, "typ": "acl", "use": use, "sub": identity, "con": connection, "jti": jti, "iat": now,
             "exp": now + ttl}
        )
        return TOKEN_PREFIX + token, {"id": jti, **record}

    def revoke(self, jti: str) -> None:
        def change(d: dict[str, Any]) -> None:
            item = d["tokens"].get(jti)
            if item is None:
                raise AuthError(f"unknown token id '{jti}'")
            item["revoked"] = item.get("revoked") or int(time.time())

        self.update(change)

    def revocations(self) -> list[str]:
        """Ids of revoked tokens that have not expired yet (what an edge needs to know)."""
        now = time.time()
        return sorted(j for j, t in self.data()["tokens"].items() if t.get("revoked") and t["expires"] > now)

    def tokens(self) -> list[dict[str, Any]]:
        used = self._read_usage()
        return [{"id": j, **t, "last_used": used.get(j)} for j, t in sorted(self.data()["tokens"].items())]

    def _read_usage(self) -> dict[str, int]:
        try:
            return json.loads((self.root / "usage.json").read_text())
        except (OSError, ValueError):
            return {}

    def _touch(self, jti: str) -> None:
        """Remember when a token was last used, written at most once a minute per token."""
        now = time.time()
        if now - self._used.get(jti, 0) < 60:
            return
        self._used[jti] = now
        try:
            with self._locked():
                usage = self._read_usage()
                usage[jti] = int(now)
                _write_private(self.root / "usage.json", json.dumps(usage).encode())
        except OSError:
            pass  # bookkeeping must never fail a request

    # -- connections that were seen ------------------------------------------
    # A connection is not a record somebody has to create: any name of a known identity is accepted (the worker, the
    # bridge and the OAuth sign-in all invent one, e.g. owner/claude). auth.json only lists the ones given settings, so
    # the admin could not see the rest. The store therefore remembers each one it authenticates, like token last use.
    def _read_seen(self) -> dict[str, dict[str, int]]:
        try:
            raw = json.loads((self.root / "seen.json").read_text())
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}

    def _note_seen(self, identity: str, connection: str) -> None:
        """Remember that this connection signed in, written at most once a minute per connection."""
        key = f"{identity}/{connection}"
        now = time.time()
        if now - self._seen.get(key, 0) < 60:
            return
        self._seen[key] = now
        try:
            with self._locked():
                seen = self._read_seen()
                entry = seen.get(key) or {"first": int(now)}
                entry["last"] = int(now)
                seen[key] = entry
                _write_private(self.root / "seen.json", json.dumps(seen).encode())
        except OSError:
            pass  # bookkeeping must never fail a request

    def connections(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Every connection of every identity, those with settings and those only seen, for the admin API.

        `stored` says whether auth.json has an entry; a connection that is not stored simply has the identity's
        grants and no profile. `first_seen` / `last_seen` are epoch seconds or None.
        """
        seen = self._read_seen()
        out: dict[str, dict[str, dict[str, Any]]] = {}
        for ident, item in self.data()["identities"].items():
            conns: dict[str, dict[str, Any]] = {}
            for name, c in (item.get("connections") or {}).items():
                conns[name] = {
                    "stored": True,
                    "grants": c.get("grants"),
                    "profile": c.get("profile"),
                    "disabled": bool(c.get("disabled")),
                    "group": c.get("group"),
                    "icon": c.get("icon"),
                }
            for key in seen:
                who, _, name = key.partition("/")
                if who == ident and name:
                    conns.setdefault(
                        name,
                        {"stored": False, "grants": None, "profile": None, "disabled": False, "group": None, "icon": None},
                    )
            for name, c in conns.items():
                s = seen.get(f"{ident}/{name}") or {}
                c["first_seen"], c["last_seen"] = s.get("first"), s.get("last")
            out[ident] = dict(sorted(conns.items()))
        return out

    # -- who is this --------------------------------------------------------
    def principal(
        self, identity: str, connection: str, token_grants: list[str] | None = None, token_id: str | None = None
    ) -> Principal | None:
        """The caller as the store sees it NOW (so changed grants and disabling apply at once)."""
        data = self.data()
        owner = data["identities"].get(identity)
        if owner is None or owner.get("disabled"):
            return None
        conn = owner.get("connections", {}).get(connection, {})
        if conn.get("disabled"):
            return None
        layers = [tuple(owner.get("grants", []))]
        if conn.get("grants") is not None:
            layers.append(tuple(conn["grants"]))
        if token_grants is not None:
            layers.append(tuple(token_grants))
        self._note_seen(identity, connection)
        return Principal(identity, connection, tuple(layers), profile=conn.get("profile"), token_id=token_id)

    def authenticate(self, token: str, use: str = "mcp") -> Principal | None:
        if not token or not token.startswith(TOKEN_PREFIX):
            return None
        claims = self.verify(token[len(TOKEN_PREFIX):], ISSUER)
        if claims is None or claims.get("typ") != "acl":
            return None
        record = self.data()["tokens"].get(claims["jti"])
        if not record or record.get("revoked") or record["expires"] <= time.time() or record["use"] != use:
            return None
        who = self.principal(record["identity"], record["connection"], record.get("grants"), claims["jti"])
        if who is not None:
            self._touch(claims["jti"])
        return who

    def identity_of_account(self, account: str) -> str | None:
        """'github:123' -> the identity that may sign in with it, or None (then it may not sign in)."""
        for name, item in self.data()["identities"].items():
            if account in item.get("accounts", []) and not item.get("disabled"):
                return name
        return None

    # -- identity assertion for upstream servers ----------------------------
    def assertion(self, who: Principal, audience: str, handle: str | None = None, ttl: int = 60) -> str:
        """A short-lived signed statement of who is calling, bound to one upstream server."""
        now = int(time.time())
        claims = {"aud": audience, "typ": "identity", "sub": who.identity, "con": who.connection,
                  "jti": uuid.uuid4().hex, "iat": now, "exp": now + ttl}
        if handle:
            claims["handle"] = handle
        if who.profile:
            claims["profile"] = who.profile
        return self.sign(claims)


# --------------------------------------------------------------------------
# Chat handles
# --------------------------------------------------------------------------
class Handles:
    """Names for chats: random part + MAC over (identity, connection), so the router can check ownership
    without storing anything and handles survive a restart."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._key: bytes | None = None

    def _secret(self) -> bytes:
        if self._key is None:
            try:
                self._key = _create_once(self.root / "handle.key", lambda: secrets.token_bytes(32))
            except OSError as e:
                print(f"[router] can't keep the handle key ({e}); handles end with this process", file=sys.stderr)
                self._key = secrets.token_bytes(32)
        return self._key

    def _mac(self, who: Principal, rand: str) -> str:
        return hmac.new(self._secret(), f"{who.key}/{rand}".encode(), hashlib.sha256).hexdigest()[:12]

    def mint(self, who: Principal) -> str:
        rand = secrets.token_hex(5)
        return f"{HANDLE_PREFIX}{rand}-{self._mac(who, rand)}"

    def owns(self, who: Principal, handle: str) -> bool:
        m = _HANDLE.fullmatch(handle or "")
        return bool(m) and hmac.compare_digest(m.group(2), self._mac(who, m.group(1)))
