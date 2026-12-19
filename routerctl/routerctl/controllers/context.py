"""The connection a command runs on: settings plus lazily built gateways, shared by every controller of one run.

Nothing is opened until a controller asks for it, so `routerctl config` never touches the network. The view supplies
the two things only it can: `elicit` (ask a human to approve a risky command; None means "cannot ask", and the router then
refuses what needs approval) and `debug` (where trace lines go).
"""
from __future__ import annotations

from dataclasses import replace
from functools import cached_property
from typing import Any, Callable

from ..models.admin import AdminGateway
from ..models.mcp_http import Elicit, McpHttpClient
from ..models.router import RouterGateway
from ..models.sandbox import SandboxGateway
from ..settings import Settings


class Context:
    # The network read must outlast a command's own timeout, or the CLI would give up while the command still runs.
    READ_SLACK = 15.0

    def __init__(self, settings: Settings, *, elicit: Elicit | None = None, debug: Callable[[str], None] | None = None):
        self.settings = settings
        self._elicit = elicit
        self._debug = debug

    def with_settings(self, **changes: Any) -> "Context":
        """A new Context for other settings (for example to try new credentials) that shares this one's callbacks."""
        return Context(replace(self.settings, **changes), elicit=self._elicit, debug=self._debug)

    def read_timeout(self, seconds: float | None) -> float | None:
        """How long to wait for data when a call may legitimately run `seconds`; None keeps the normal timeout."""
        return max(self.settings.timeout, seconds + self.READ_SLACK) if seconds else None

    @cached_property
    def client(self) -> McpHttpClient:
        s = self.settings
        return McpHttpClient(s.url, s.token, timeout=s.timeout, elicit=self._elicit, debug=self._debug)

    @cached_property
    def router(self) -> RouterGateway:
        return RouterGateway(self.client, handle=self.settings.handle)

    @cached_property
    def sandbox(self) -> SandboxGateway:
        return SandboxGateway(self.router, self.settings.sandbox_server)

    @cached_property
    def admin(self) -> AdminGateway:
        s = self.settings
        return AdminGateway(s.base_url, s.token, timeout=s.timeout, debug=self._debug)

    def close(self) -> None:
        """End the MCP session if one was opened."""
        if "client" in self.__dict__:
            self.client.close()

    def __enter__(self) -> "Context":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
