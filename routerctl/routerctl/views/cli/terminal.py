"""The terminal as a view sees it: three streams and the few things a command needs from them."""
from __future__ import annotations

import getpass
from dataclasses import dataclass
from typing import TextIO

from ...errors import UsageError


@dataclass
class Terminal:
    stdin: TextIO
    stdout: TextIO
    stderr: TextIO

    @property
    def interactive(self) -> bool:
        """True when a person is typing at standard input, so prompting makes sense."""
        isatty = getattr(self.stdin, "isatty", None)
        return bool(isatty and isatty())

    @property
    def stdout_is_tty(self) -> bool:
        """True when standard output is a screen, so a hint for a person is welcome (a pipe or `$(...)` is not)."""
        isatty = getattr(self.stdout, "isatty", None)
        return bool(isatty and isatty())

    def say(self, text: str = "") -> None:
        """A line on standard output: what a script would capture."""
        self.stdout.write(text if text.endswith("\n") else text + "\n")

    def note(self, text: str = "") -> None:
        """A line on standard error: status, notes, warnings and errors."""
        self.stderr.write(text if text.endswith("\n") else text + "\n")

    def read_text(self, what: str) -> str:
        """Everything on standard input. Refuses to wait on a keyboard, which would look like a hang."""
        if self.interactive:
            raise UsageError(f"{what} is expected on standard input, but standard input is a terminal",
                             hint="pipe it in, or use the option that takes it directly")
        return self.stdin.read()

    def confirm(self, question: str) -> bool:
        """Ask yes or no on standard error and read the answer from standard input. Only y or yes counts as yes."""
        self.stderr.write(f"{question} [y/N] ")
        self.stderr.flush()
        return self.stdin.readline().strip().lower() in ("y", "yes")

    def read_secret(self, prompt: str) -> str:
        """One line, hidden while typing when a person is at the keyboard; the first line when piped."""
        line = getpass.getpass(prompt, stream=self.stderr) if self.interactive else self.stdin.readline()
        line = line.strip()
        if not line:
            raise UsageError("no token was given", hint="paste it when asked, pipe it in, or use --token-file PATH")
        return line
