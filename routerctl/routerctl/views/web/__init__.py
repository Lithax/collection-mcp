"""The web view: a local page for everything the command line does."""
from __future__ import annotations

from .server import DEFAULT_PORT, make_server, serve

__all__ = ["DEFAULT_PORT", "make_server", "serve"]
