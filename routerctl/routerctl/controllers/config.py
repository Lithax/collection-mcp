"""The local config file and its saved profiles. The router is only contacted to check a token before it is saved."""
from __future__ import annotations

import os
from typing import Any

from ..errors import AuthError, CtlError, UsageError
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
              token_file: str | None = None, make_default: bool = False, verify: bool = True,
              admin: bool = False) -> Result:
        """Save a profile. The token arrives as an argument (a view reads it from a prompt or a pipe, never a flag).

        By default the router is asked first, and nothing is saved when it refuses the token or cannot be reached.
        A token has one use and the router takes it on one door only: an `admin` token on the admin API, any other on
        the MCP endpoint. `admin=True` asks the admin API; without it, a token that only the admin API accepts is
        reported as an admin token (and not saved) rather than as a refused one.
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
                answered = self._accepted(probe, admin)
        path = os.path.abspath(os.path.expanduser(token_file)) if token_file else None
        self.store.save_profile(name, url=target, token=None if path else secret, token_file=path,
                                make_default=make_default)
        what = "an admin token" if admin else "the token"
        message = f"saved profile {name} for {target}" + (f" ({answered} accepted {what})" if verify else "")
        notes = (f"saved in {self.store.path}",)
        if self.store.default_profile() == name:
            notes += (f"{name} is the default profile",)
        if admin:
            notes += (f"it is for the admin commands, not for sandboxes or tools: routerctl --profile {name} admin tokens",)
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

    # -- helpers (underscore: not wrapped, only called from the methods above)
    @staticmethod
    def _accepted(probe: Context, admin: bool) -> str:
        """Ask the router to accept the token on the door it belongs to. Returns who answered.

        An admin token sent to the MCP endpoint is a plain 401, which looks exactly like an expired one. So when the MCP
        door says no, the admin door is tried before giving up: a token that opens it is said to be what it is."""
        if admin:
            try:
                probe.admin.servers()
            except AuthError as e:
                raise AuthError("the router does not accept this token as an admin token",
                                hint="it may be a normal (mcp) token, or expired, revoked or meant for another router: issue "
                                     "one on the router host with `python router.py auth token issue IDENTITY CONNECTION "
                                     "--use admin`") from e
            return "the router"
        try:
            info = probe.router.connect()
        except AuthError:
            if Config._opens_admin_door(probe):
                raise AuthError("this is an admin token: the router takes it for administration only, not on its MCP "
                                "endpoint",
                                hint="save it as a profile of its own: routerctl login --name admin --admin (then use it "
                                     "with --profile admin); keep a normal token in your other profile") from None
            raise
        return str((info.get("server") or {}).get("name") or "the router")

    @staticmethod
    def _opens_admin_door(probe: Context) -> bool:
        """True when the admin API accepts this token. Any failure is a no: this only decides which message to give."""
        try:
            probe.admin.servers()
        except CtlError:
            return False
        return True
