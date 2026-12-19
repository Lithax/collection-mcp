"""What the view tests share: a command line run in memory, and a fake router for it to talk to.

Every test gets an environment of its own (the URL, the token and the config file are injected), so nothing is ever read
from or written to the real home directory, and nothing can reach a real router.
"""
from __future__ import annotations

import io
import json
import shutil
import socket
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from routerctl.views.cli.app import main
from routerctl.views.cli.terminal import Terminal
from tests.fakes import FakeRouter


class Stream(io.StringIO):
    """A text stream that can pretend to be a terminal."""

    def __init__(self, text: str = "", tty: bool = False):
        super().__init__(text)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def terminal(stdin: str = "", tty: bool = False) -> Terminal:
    return Terminal(Stream(stdin, tty), Stream(), Stream())


@dataclass
class Outcome:
    """One finished command line: its exit code and everything it wrote."""

    code: int
    out: str
    err: str

    def json(self) -> Any:
        return json.loads(self.out)


def closed_port() -> int:
    """A local port nothing listens on."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CliCase(unittest.TestCase):
    """Runs command lines with an environment of its own. The default URL has nothing behind it."""

    TOKEN = "mcpr_user"

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="routerctl-test-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.config = self.folder / "config.json"
        self.url = f"http://127.0.0.1:{closed_port()}/mcp"

    def env(self, **changes: str | None) -> dict[str, str]:
        """The environment a command line sees; a change of None removes the variable."""
        env = {"ROUTERCTL_URL": self.url, "ROUTERCTL_TOKEN": self.TOKEN, "ROUTERCTL_CONFIG": str(self.config),
               "ROUTERCTL_TIMEOUT": "5"}
        for key, value in changes.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env

    def run_cli(self, *argv: str, stdin: str = "", tty: bool = False, **env: str | None) -> Outcome:
        term = terminal(stdin, tty)
        code = main(list(argv), term=term, env=self.env(**env))
        return Outcome(code, term.stdout.getvalue(), term.stderr.getvalue())


class RouterCase(CliCase):
    """A command line against a fake router that is new for every test. `self.fake` shows what it received."""

    ADMIN = "mcpr_admin"

    def setUp(self) -> None:
        super().setUp()
        self.fake = FakeRouter()
        self.url = self.fake.start()
        self.addCleanup(self.fake.stop)

    def run_admin(self, *argv: str, **kw: Any) -> Outcome:
        """The same, with the token the fake accepts on /admin (it refuses that one on /mcp, like a real use=admin token)."""
        return self.run_cli(*argv, ROUTERCTL_TOKEN=self.ADMIN, **kw)
