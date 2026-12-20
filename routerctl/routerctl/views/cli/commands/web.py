"""`routerctl web`: serve the web view."""
from __future__ import annotations

import argparse
import os

from ....controllers import Controllers, Result
from ....errors import UsageError
from ...web import DEFAULT_PORT, serve
from ..registry import Registry
from ..terminal import Terminal

COMMANDS = Registry()


def _web_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--port", type=int, default=DEFAULT_PORT, metavar="N",
                   help=f"the port to listen on (default: {DEFAULT_PORT}; 0 picks a free one)")
    p.add_argument("--host", default="127.0.0.1", metavar="ADDRESS", help="the address to listen on (default: 127.0.0.1)")
    p.add_argument("--allow-remote", action="store_true",
                   help="listen on an address other than loopback (the page can run commands: put authentication in front)")
    p.add_argument("--no-open", action="store_true", help="do not open a browser")


@COMMANDS.add(
    "web", "serve a web page for everything this command line does", configure=_web_args,
    description="Start a small local server and open its page in a browser (on WSL: the browser on Windows). The page is\n"
                "a view on the same controllers as this command line: connection and profiles, the router's servers and\n"
                "tools, sandboxes, a terminal, files, and administration. The token stays in this process; the browser only\n"
                "talks to localhost. The address printed carries a random key for this run. Leave this command running\n"
                "while you use the page; stop it with Ctrl-C. If no browser can be opened from here, paste the address into\n"
                "one. Options given before `web` (--profile, --url, --token-file, ...) apply to every request.",
    epilog="examples:\n  routerctl web\n  routerctl --profile admin web --port 9000 --no-open")
def web(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    if not 0 <= a.port <= 65535:
        raise UsageError("the port must be between 0 and 65535")
    flags = {"profile": a.profile, "url": a.url, "token_file": a.token_file, "net_timeout": a.net_timeout,
             "sandbox_server": a.sandbox_server, "handle": a.handle, "verbose": a.verbose}
    serve(ctl.store, os.environ, flags, host=a.host, port=a.port, allow_remote=a.allow_remote,
          open_browser=not a.no_open, say=term.note, log=term.note if a.verbose else None)
    return Result.info("web view stopped")
