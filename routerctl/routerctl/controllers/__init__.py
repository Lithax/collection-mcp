"""Controllers: plain arguments in, a Result out. Nothing in here prints, reads the terminal, or knows which view called.

A view builds one `Controllers` per run and calls its controllers; the MCP session behind them opens only when a
controller first needs the router, so `config` and `--help` work with no router at all.
"""
from __future__ import annotations

from functools import cached_property
from typing import Callable

from ..models.mcp_http import Elicit
from ..settings import ConfigStore, Settings
from .admin import Admin
from .commands import Commands
from .config import Config
from .context import Context
from .files import Files
from .result import Controller, Result
from .router import Router
from .sandboxes import Sandboxes

__all__ = ["Admin", "Commands", "Config", "Context", "Controller", "Controllers", "Files", "Result", "Router",
           "Sandboxes"]


class Controllers:
    def __init__(self, settings: Settings, store: ConfigStore, *, elicit: Elicit | None = None,
                 debug: Callable[[str], None] | None = None):
        """`elicit` answers the router's requests for a human's approval (None: nobody can be asked, so the router
        refuses what needs approval). `debug` receives one trace line per request."""
        self.ctx = Context(settings, elicit=elicit, debug=debug)
        self.store = store

    @property
    def settings(self) -> Settings:
        return self.ctx.settings

    @cached_property
    def router(self) -> Router:
        return Router(self.ctx)

    @cached_property
    def admin(self) -> Admin:
        return Admin(self.ctx)

    @cached_property
    def sandboxes(self) -> Sandboxes:
        return Sandboxes(self.ctx)

    @cached_property
    def commands(self) -> Commands:
        return Commands(self.ctx)

    @cached_property
    def files(self) -> Files:
        return Files(self.ctx)

    @cached_property
    def config(self) -> Config:
        return Config(self.ctx, self.store)

    def close(self) -> None:
        self.ctx.close()

    def __enter__(self) -> "Controllers":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
