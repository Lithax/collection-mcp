"""Every command of the command line, by area. Each module owns a Registry; `ALL` is what the parser is built from."""
from __future__ import annotations

from ..registry import Command
from . import admin, connection, files, router, sandbox, web

# Help for the words that only group other commands, keyed by the words that reach them.
GROUP_HELP: dict[tuple[str, ...], str] = {
    ("handle",): "chat handles",
    ("sandbox",): "sandboxes: lifecycle, images and the handle's defaults",
    ("shell",): "the shell session of a sandbox",
    ("file",): "files inside a sandbox",
    ("admin",): "administer the router (needs a token issued with --use admin)",
    ("admin", "identity"): "identities",
    ("admin", "connection"): "connections of an identity",
    ("admin", "profile"): "router profiles",
    ("admin", "setting"): "token and sign-in lifetimes",
    ("admin", "token"): "tokens",
}

ALL: list[Command] = [
    *connection.COMMANDS.commands,
    *router.COMMANDS.commands,
    *sandbox.COMMANDS.commands,
    *files.COMMANDS.commands,
    *admin.COMMANDS.commands,
    *web.COMMANDS.commands,
]
