"""The router's own tools: chat handles, the list of servers, tool discovery and the stateless `call`.

`call(tool, arguments, server, handle)` is how every upstream tool (the sandbox's, for one) is reached: it works for
any connection whatever its profile lists natively, validates the arguments against the tool's schema, and
forwards the chat handle.
"""
from __future__ import annotations

import re
from typing import Any

from ..errors import RemoteError
from .mcp_http import McpHttpClient, ToolResult
from .types import ServerInfo, ToolInfo

_HANDLE = re.compile(r"rh_[A-Za-z0-9_-]+")


class RouterGateway:
    """One MCP session to the router. `handle`, when set, rides along on every `call`."""

    def __init__(self, client: McpHttpClient, *, handle: str | None = None):
        self.client = client
        self.handle = handle

    # -- the session -----------------------------------------------------------------------------
    def connect(self) -> dict[str, Any]:
        """Open the session (a cheap way to check the URL and the token) and say who answered."""
        self.client.connect()
        return {"server": self.client.server_info, "protocol": self.client.protocol,
                "session": bool(self.client.session_id)}

    def close(self) -> None:
        self.client.close()

    def tool(self, name: str, arguments: dict[str, Any] | None = None, *,
             read_timeout: float | None = None) -> ToolResult:
        """Call one of the router's own tools; a tool-level failure becomes a RemoteError."""
        res = self.client.call_tool(name, arguments or {}, read_timeout=read_timeout)
        if res.is_error:
            raise RemoteError(res.text.strip() or f"{name} failed")
        return res

    # -- handles, servers, discovery -------------------------------------------------------------
    def open_handle(self) -> str:
        """Mint a chat handle: calls that carry it keep their defaults and shell sessions apart from other chats."""
        res = self.tool("open")
        data = res.data()
        if isinstance(data, dict):
            data = data.get("handle", "")
        found = _HANDLE.search(str(data))
        if not found:
            raise RemoteError("the router did not return a chat handle", hint=f"it said: {res.text.strip()[:80]!r}")
        return found.group(0)

    def servers(self) -> list[ServerInfo]:
        data = self.tool("list_servers").data()
        if isinstance(data, dict):
            data = data.get("servers", [])
        if not isinstance(data, list):
            raise RemoteError("list_servers: the reply was not a list")
        return [ServerInfo.from_dict(d) for d in data]

    def server_tools(self, server: str) -> list[ToolInfo]:
        """The tools of one server: those in the connection's own list first, then those reachable through `call`."""
        data = self.tool("describe", {"server": server}).data()
        if not isinstance(data, dict):
            raise RemoteError(f"describe {server}: the reply was not an object")
        out: list[ToolInfo] = []
        for key, advertised in (("advertised", True), ("callable", False)):
            for item in data.get(key) or []:
                if isinstance(item, dict) and item.get("name"):
                    out.append(ToolInfo(str(item["name"]), str(item.get("description") or ""), advertised))
        return out

    def describe_tool(self, server: str, tool: str) -> Any:
        """One tool's schema, parsed when the router sends JSON and as text otherwise."""
        return self.tool("describe", {"server": server, "tool": tool}).data()

    def read_skill(self, name: str | None = None, file: str | None = None) -> str:
        args = {k: v for k, v in (("name", name), ("file", file)) if v}
        return self.tool("read_skill", args).text

    def restart_server(self, server: str) -> str:
        """Drop this connection's cached sessions to `server` (it reconnects on the next call)."""
        return self.tool("restart_server", {"server": server}).text.strip()

    # -- reaching an upstream tool ---------------------------------------------------------------
    def call(self, tool: str, arguments: dict[str, Any] | None = None, *, server: str | None = None,
             read_timeout: float | None = None) -> ToolResult:
        args: dict[str, Any] = {"tool": tool}
        if arguments:
            args["arguments"] = arguments
        if server:
            args["server"] = server
        if self.handle:
            args["handle"] = self.handle
        return self.tool("call", args, read_timeout=read_timeout)
