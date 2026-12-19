"""What a command is, to the command line: the words that select it, its arguments, and the function that runs it."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Callable

from ...controllers import Controllers, Result
from .terminal import Terminal

Handler = Callable[[Controllers, argparse.Namespace, Terminal], Result]
Configure = Callable[[argparse.ArgumentParser], None]


@dataclass(frozen=True)
class Command:
    path: tuple[str, ...]  # the words that select it: ("sandbox", "create")
    help: str  # one line for the list of commands
    run: Handler
    configure: Configure | None = None  # adds the command's own arguments to its parser
    layout: str | None = None  # a hint to the text renderer: "detail" shows one item in full
    description: str = ""  # longer text for --help
    epilog: str = ""  # examples for --help


class Registry:
    """A module's commands, collected as it is imported: `@COMMANDS.add("sandbox ls", "list the sandboxes")`."""

    def __init__(self) -> None:
        self.commands: list[Command] = []

    def add(self, path: str, help: str, *, configure: Configure | None = None, layout: str | None = None,
            description: str = "", epilog: str = "") -> Callable[[Handler], Handler]:
        def decorate(fn: Handler) -> Handler:
            self.commands.append(Command(tuple(path.split()), help, fn, configure, layout, description, epilog))
            return fn

        return decorate
