"""The router itself: who answered, the servers behind it, their tools and skills, chat handles, and raw calls."""
from __future__ import annotations

from typing import Any

from ..errors import AuthError, CtlError, UsageError
from ..settings import mask
from .context import Context
from .result import Controller, Result


class Router(Controller):
    def __init__(self, ctx: Context):
        self.ctx = ctx

    def status(self) -> Result:
        """Settings, whether the router answers, which servers this token sees, and whether it may administer.

        Never fails outright: when the router cannot be reached the Result is not ok but still carries what is known
        (the URL, the profile, where the token came from), which is what someone debugging a connection needs."""
        s = self.ctx.settings
        data: dict[str, Any] = {
            "url": s.url, "profile": s.profile, "token": mask(s.token), "token_source": s.token_source,
            "sandbox_server": s.sandbox_server, "handle": s.handle,
            "server": None, "protocol": None, "servers": None, "admin": None, "admin_only": False,
        }
        try:
            info = self.ctx.router.connect()
            data["server"], data["protocol"] = info["server"], info["protocol"]
            data["servers"] = self.ctx.router.servers()
        except CtlError as e:
            if isinstance(e, AuthError) and self._may_administer() is True:
                # An admin token is a plain 401 on the MCP door, which looks like an expired one. When the admin door
                # opens for it, say what it is instead of calling the router unreachable.
                data["admin"], data["admin_only"] = True, True
                return Result.success("status", data, notes=(
                    "this is an admin token: the router takes it for administration only, so sandboxes, files and "
                    "tools need a profile with a normal token",))
            return Result(ok=False, kind="status", data=data, message=str(e), hint=e.hint, exit_code=e.exit_code)
        data["admin"] = self._may_administer()
        return Result.success("status", data)

    def open_handle(self) -> Result:
        """A chat handle keeps this caller's defaults and shell sessions apart from other chats on the connection."""
        return Result.success("handle", self.ctx.router.open_handle())

    def servers(self) -> Result:
        """The servers this token may see (what the router lets this caller reach, not what servers.json holds)."""
        return Result.success("servers", self.ctx.router.servers())

    def tools(self, server: str) -> Result:
        if not server:
            raise UsageError("which server?", hint="list them with: routerctl servers")
        return Result.success("tools", self.ctx.router.server_tools(server))

    def tool(self, server: str, tool: str) -> Result:
        if not (server and tool):
            raise UsageError("name a server and a tool")
        return Result.success("tool", self.ctx.router.describe_tool(server, tool))

    def skills(self, name: str | None = None, file: str | None = None) -> Result:
        """Without a name: the skills the router serves. With one: that skill (or one of its files)."""
        if file and not name:
            raise UsageError("a file belongs to a skill: give the skill's name too")
        return Result.success("skills", self.ctx.router.read_skill(name, file))

    def restart(self, server: str) -> Result:
        if not server:
            raise UsageError("which server?")
        return Result.info(self.ctx.router.restart_server(server))

    def call(self, tool: str, arguments: dict[str, Any] | None = None, *, server: str | None = None) -> Result:
        """Any tool the router can reach, with arguments as a dict. The reply is the tool's own text.

        `timeout_seconds` among the arguments raises the router's call timeout, so the network wait follows it."""
        if not tool:
            raise UsageError("which tool?")
        if arguments is not None and not isinstance(arguments, dict):
            raise UsageError("the arguments must be a JSON object", hint='for example {"name": "work"}')
        wait = arguments.get("timeout_seconds") if arguments else None
        read_timeout = self.ctx.read_timeout(wait) if isinstance(wait, (int, float)) and not isinstance(wait, bool) else None
        res = self.ctx.router.call(tool, arguments, server=server, read_timeout=read_timeout)
        return Result.success("text", res.text)

    # -- helpers (underscore: not wrapped, only called from the methods above)
    def _may_administer(self) -> bool | None:
        """True or False when the router says so, None when the check itself failed (that is not an answer)."""
        try:
            self.ctx.admin.servers()
        except AuthError:
            return False
        except CtlError:
            return None
        return True
