"""The local config file and its saved profiles. The router is only contacted to check a token before it is saved."""
from __future__ import annotations

import os
from typing import Any

from ..errors import UsageError
from ..settings import ConfigStore, check_profile_name, check_token, mask, normalize_url, read_token_file
from .context import Context
from .result import Controller, Result


class Config(Controller):
    def __init__(self, ctx: Context, store: ConfigStore):
        self.ctx = ctx
        self.store = store

    def show(self) -> Result:
        """Where the config file is, the profile in use and what it resolved to, and every saved profile.

        Tokens are masked: this is safe to paste into a bug report."""
        s = self.ctx.settings
        saved: dict[str, dict[str, Any]] = {}
        for name, entry in self.store.profiles().items():
            saved[name] = {k: (mask(str(v)) if k == "token" else v) for k, v in sorted(entry.items())}
        data = {
            "path": str(self.store.path), "exists": self.store.path.exists(), "default": self.store.default_profile(),
            "selected": s.profile, "url": s.url, "token": mask(s.token), "token_source": s.token_source,
            "timeout": s.timeout, "sandbox_server": s.sandbox_server, "handle": s.handle, "profiles": saved,
        }
        notes: tuple[str, ...] = ()
        if self.store.insecure():
            notes = (f"{self.store.path} holds a token and other users can read it: run chmod 600 on it.",)
        return Result.success("config", data, notes=notes)

    def login(self, name: str = "default", *, url: str | None = None, token: str | None = None,
              token_file: str | None = None, make_default: bool = False, verify: bool = True) -> Result:
        """Save a profile. The token arrives as an argument (a view reads it from a prompt or a pipe, never a flag).

        By default the router is asked first, and nothing is saved when it refuses the token or cannot be reached.
        With `token_file` only the path is saved, so the secret stays where it is."""
        check_profile_name(name)
        if token and token_file:
            raise UsageError("give a token or a token file, not both")
        if not (token or token_file):
            raise UsageError("there is no token to save", hint="pipe it in, or give --token-file PATH")
        target = normalize_url(url or self.ctx.settings.url)
        secret = check_token(token) if token else read_token_file(token_file or "")
        answered = ""
        if verify:
            with self.ctx.with_settings(url=target, token=secret, token_source="login") as probe:
                info = probe.router.connect()
            answered = str((info.get("server") or {}).get("name") or "the router")
        path = os.path.abspath(os.path.expanduser(token_file)) if token_file else None
        self.store.save_profile(name, url=target, token=None if path else secret, token_file=path,
                                make_default=make_default)
        message = f"saved profile {name} for {target}" + (f" ({answered} accepted the token)" if verify else "")
        notes = (f"saved in {self.store.path}",)
        if self.store.default_profile() == name:
            notes += (f"{name} is the default profile",)
        return Result.success("message", message=message, notes=notes)

    def logout(self, name: str | None = None) -> Result:
        """Forget a saved profile (the one in use when no name is given). The router is not contacted."""
        name = name or self.ctx.settings.profile
        if not self.store.remove_profile(name):
            raise UsageError(f"no saved profile named {name!r}", hint="the saved ones are listed by: routerctl config")
        return Result.success("message", message=f"removed profile {name} from {self.store.path}",
                              notes=("The token itself stays valid until it expires or is revoked on the router.",))

    def use(self, name: str) -> Result:
        """Make a saved profile the default."""
        if not self.store.set_default(name):
            raise UsageError(f"no saved profile named {name!r}", hint="the saved ones are listed by: routerctl config")
        return Result.info(f"{name} is now the default profile")
