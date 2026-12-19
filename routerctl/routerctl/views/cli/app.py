"""The command line: builds the parser from the command definitions, runs one command and shows its Result.

`main` takes its terminal, environment and config store as arguments, so a test can run the whole program in memory;
`run` is the entry point that supplies the real ones and tidies up Ctrl-C and a closed pipe.
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Mapping, NoReturn, Sequence

from ... import __version__
from ...controllers import Controllers, Result
from ...errors import CtlError, UsageError
from ...models.mcp_http import Elicit
from ...settings import DEFAULT_TIMEOUT, DEFAULT_URL, ConfigStore, resolve
from .args import positive_float
from .commands import ALL, GROUP_HELP
from .registry import Command
from .render import render
from .terminal import Terminal

PROG = "routerctl"

DESCRIPTION = "A command line for the MCP router and the sandbox server behind it."

EPILOG = """\
getting started:
  routerctl login                       save the router's URL and a token you were given
  routerctl status                      check that it works and see what the token may do
  routerctl sandbox ls                  list the sandboxes
  routerctl exec --sandbox work -- ls   run a command in one

Settings come from the options above, then the environment, then the saved profile:
  ROUTERCTL_URL  ROUTERCTL_TOKEN  ROUTERCTL_TOKEN_FILE  ROUTERCTL_PROFILE  ROUTERCTL_HANDLE
  ROUTERCTL_SANDBOX_SERVER  ROUTERCTL_TIMEOUT  ROUTERCTL_CONFIG
A token is never an option, so it cannot end up in shell history or in `ps`.

Output is text for people (the answer on standard output, everything else on standard error), or one JSON document
with --json. Exit codes: 0 fine, 1 the router or a tool reported an error, 2 bad usage or settings, 3 the token was
refused or may not do this, 4 the router could not be reached. `exec` exits with the command's own code.
"""

_GLOBALS_NOTE = "options every command takes (--json, --profile, --url, --handle, ...) are listed by: routerctl --help"


class ParseError(Exception):
    """The command line made no sense; `parser` is the (sub)parser that noticed, so its usage can be shown."""

    def __init__(self, parser: argparse.ArgumentParser, message: str):
        super().__init__(message)
        self.parser = parser


class ParserExit(Exception):
    """argparse wanted to leave the program (after --help)."""

    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


class _Formatter(argparse.RawDescriptionHelpFormatter):
    """Keeps the line breaks of the descriptions and examples the commands write."""


def _parser_class(term: Terminal) -> type[argparse.ArgumentParser]:
    class Parser(argparse.ArgumentParser):
        """argparse for a program that is tested in memory: it neither exits nor touches sys.stdout, so --help and
        usage errors come back to `main` as values."""

        def error(self, message: str) -> NoReturn:
            raise ParseError(self, message)

        def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
            if message:
                term.note(message)
            raise ParserExit(status)

        def print_help(self, file: Any = None) -> None:
            (file or term.stdout).write(self.format_help())

    return Parser


# -- the options every command takes -----------------------------------------------------------------------
def _add_globals(parser: argparse.ArgumentParser, *, top: bool) -> None:
    """On the top parser these carry the real defaults and the help. On a command's own parser they are accepted too
    (`routerctl sandbox ls --json`) but SUPPRESSed: their absence must not overwrite a value given before the command."""
    def default(value: Any) -> Any:
        return value if top else argparse.SUPPRESS

    def text(value: str) -> str:
        return value if top else argparse.SUPPRESS

    box = parser.add_argument_group("options for every command") if top else parser
    box.add_argument("--profile", metavar="NAME", default=default(None),
                     help=text("the saved profile to use (default: the default profile)"))
    box.add_argument("--url", metavar="URL", default=default(None), help=text(f"the router (default: {DEFAULT_URL})"))
    box.add_argument("--token-file", metavar="PATH", default=default(None),
                     help=text("read the token from the first line of this file"))
    box.add_argument("--handle", metavar="HANDLE", default=default(None),
                     help=text("a chat handle, so defaults and shell sessions stay yours (see: routerctl handle open)"))
    box.add_argument("--sandbox-server", metavar="NAME", default=default(None),
                     help=text("the router's name for the sandbox server (default: sandbox)"))
    box.add_argument("--net-timeout", metavar="SECONDS", type=positive_float, default=default(None),
                     help=text(f"how long to wait for data from the router (default: {DEFAULT_TIMEOUT:g})"))
    box.add_argument("--config", dest="config_file", metavar="PATH", default=default(None),
                     help=text("the config file with the saved profiles (default: ~/.config/routerctl/config.json)"))
    box.add_argument("--json", action="store_true", default=default(False),
                     help=text("print one JSON document instead of text, errors included"))
    box.add_argument("-v", "--verbose", action="store_true", default=default(False),
                     help=text("trace each request on standard error"))


# -- the parser, built from the command definitions --------------------------------------------------------
@dataclass
class _Node:
    help: str = ""
    command: Command | None = None
    children: dict[str, "_Node"] = field(default_factory=dict)


def _tree(commands: Sequence[Command], group_help: Mapping[tuple[str, ...], str]) -> _Node:
    """The commands as a tree of words: a node is either a command or a group of further words, never both."""
    root = _Node()
    for cmd in commands:
        node = root
        for depth, word in enumerate(cmd.path, 1):
            if word not in node.children:
                node.children[word] = _Node(help=group_help.get(cmd.path[:depth], ""))
            node = node.children[word]
            if node.command and depth < len(cmd.path):
                raise ValueError(f"{' '.join(cmd.path[:depth])} is a command and also a group of commands")
        if node.children:
            raise ValueError(f"{' '.join(cmd.path)} is a command and also a group of commands")
        if node.command:
            raise ValueError(f"{' '.join(cmd.path)} is defined twice")
        node.command = cmd
    return root


def _populate(parser: argparse.ArgumentParser, node: _Node, parser_class: type[argparse.ArgumentParser]) -> None:
    sub = parser.add_subparsers(title="commands", metavar="COMMAND", parser_class=parser_class)
    for word, child in node.children.items():
        cmd = child.command
        if cmd:
            epilog = f"{cmd.epilog}\n\n{_GLOBALS_NOTE}" if cmd.epilog else _GLOBALS_NOTE
            p = sub.add_parser(word, help=cmd.help, description=cmd.description or cmd.help, epilog=epilog,
                               formatter_class=_Formatter, allow_abbrev=False)
            _add_globals(p, top=False)
            if cmd.configure:
                cmd.configure(p)
            p.set_defaults(_command=cmd)
        else:
            p = sub.add_parser(word, help=child.help, description=child.help, formatter_class=_Formatter,
                               allow_abbrev=False)
            _add_globals(p, top=False)
            p.set_defaults(_group=p)
            _populate(p, child, parser_class)


def build_parser(term: Terminal, commands: Sequence[Command] | None = None) -> argparse.ArgumentParser:
    """The whole command line. A group of words (`sandbox`, `admin token`) is a parser that only lists its commands."""
    parser_class = _parser_class(term)
    parser = parser_class(prog=PROG, description=DESCRIPTION, epilog=EPILOG, formatter_class=_Formatter,
                          allow_abbrev=False)
    parser.add_argument("--version", action="store_true", dest="show_version", help="print the version and exit")
    _add_globals(parser, top=True)
    parser.set_defaults(_group=parser)
    _populate(parser, _tree(ALL if commands is None else commands, GROUP_HELP), parser_class)
    # Last, because the sub-parsers derive their program names ("routerctl sandbox ls") from the usage at the time they
    # are added: a custom usage set earlier would end up in the middle of every one of them.
    parser.usage = f"{PROG} [options] COMMAND [arguments]"
    return parser


# -- talking to a person -----------------------------------------------------------------------------------
def _printable(text: str) -> str:
    """The text with control characters (escape sequences included) made harmless: a prompt must show what it says,
    and the command it asks about came from somewhere else."""
    return "".join("?" if (ord(c) < 32 and c not in "\n\t") or 0x7F <= ord(c) <= 0x9F else c for c in text)


def _elicitor(term: Terminal) -> Elicit | None:
    """Answers the router's requests for a human's approval at the keyboard. None where nobody can be asked (input is
    piped), and the router then refuses what needs approval and says so. There is deliberately no option that approves
    on its own: the point of the question is that a person answers it."""
    if not term.interactive:
        return None

    def elicit(message: str, schema: dict) -> dict:
        properties = (schema or {}).get("properties") or {}
        term.note()
        term.note(_printable(message))
        if any(not isinstance(p, dict) or p.get("type") != "boolean" for p in properties.values()):
            term.note("routerctl can only answer yes or no questions, so this request is declined.")
            return {"action": "decline"}
        if not term.confirm("Approve?"):
            return {"action": "decline"}
        return {"action": "accept", "content": {name: True for name in properties}}

    return elicit


# -- running ---------------------------------------------------------------------------------------------
def _flags(a: argparse.Namespace) -> dict[str, Any]:
    """What the person gave on the command line, in the names `settings.resolve` knows."""
    return {"profile": a.profile, "url": a.url, "token_file": a.token_file, "net_timeout": a.net_timeout,
            "sandbox_server": a.sandbox_server, "handle": a.handle, "verbose": a.verbose}


def _wants_json(words: Sequence[str]) -> bool:
    """True when --json was typed before any `--` (what follows it belongs to a command in a sandbox)."""
    return "--json" in _own_words(words)


def _own_words(words: Sequence[str]) -> Sequence[str]:
    """The words that are ours: those before any `--`, after which everything belongs to a command in a sandbox."""
    return words[: words.index("--")] if "--" in words else words


def _token_option(words: Sequence[str]) -> bool:
    """True when someone typed --token or --token=...: there is no such option, on purpose."""
    return any(word == "--token" or word.startswith("--token=") for word in _own_words(words))


def _usage_error(error: ParseError, words: Sequence[str], term: Terminal) -> int:
    message = str(error)
    hint = f"see: {error.parser.prog} --help"
    if _wants_json(words):
        render(Result.failure(UsageError(message, hint=hint)), term, as_json=True)
    else:
        term.note(error.parser.format_usage().rstrip())
        term.note(f"{error.parser.prog}: error: {message}")
        term.note(f"hint: {hint}")
    return UsageError.exit_code


def _refuse_token_option(words: Sequence[str], term: Terminal) -> int:
    """Said before parsing, so the secret the person just typed is not repeated in an argparse error message."""
    error = UsageError("a token is never an option: it would end up in your shell history and in `ps`",
                       hint="save it once with `routerctl login`, or use --token-file PATH or $ROUTERCTL_TOKEN")
    render(Result.failure(error), term, as_json=_wants_json(words))
    return error.exit_code


def _execute(cmd: Command, a: argparse.Namespace, term: Terminal, env: Mapping[str, str],
             store: ConfigStore | None) -> int:
    try:
        store = store or ConfigStore(a.config_file, env)
        settings = resolve(_flags(a), env, store)
    except CtlError as e:
        render(Result.failure(e), term, as_json=a.json)
        return e.exit_code
    debug = (lambda line: term.note(f"{PROG}: {line}")) if a.verbose else None
    with Controllers(settings, store, elicit=_elicitor(term), debug=debug) as ctl:
        try:
            result = cmd.run(ctl, a, term)
        except CtlError as e:  # a usage mistake the command itself noticed (the controllers already return theirs)
            result = Result.failure(e)
    render(result, term, as_json=a.json, layout=cmd.layout)
    return result.exit_code


def main(argv: Sequence[str] | None = None, *, term: Terminal | None = None, env: Mapping[str, str] | None = None,
         store: ConfigStore | None = None) -> int:
    """Run one command line and return the exit code. `store` replaces the config file (a test's), `env` the environment."""
    term = term or Terminal(sys.stdin, sys.stdout, sys.stderr)
    env = os.environ if env is None else env
    words = list(sys.argv[1:] if argv is None else argv)
    if _token_option(words):
        return _refuse_token_option(words, term)
    parser = build_parser(term)
    try:
        a = parser.parse_args(words)
    except ParserExit as e:
        return e.status
    except ParseError as e:
        return _usage_error(e, words, term)
    if a.show_version:
        term.say(f"{PROG} {__version__}")
        return 0
    cmd: Command | None = getattr(a, "_command", None)
    if cmd is None:  # only words that group other commands were given (or nothing at all): show what they offer
        a._group.print_help()
        return 0
    return _execute(cmd, a, term, env, store)


def run(argv: Sequence[str] | None = None) -> int:
    """The program: the real streams, and a quiet end for Ctrl-C and for a reader that closed the pipe."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(errors="replace")  # text from a sandbox must never crash a terminal that cannot show it
    term = Terminal(sys.stdin, sys.stdout, sys.stderr)
    try:
        code = main(argv, term=term)
        sys.stdout.flush()
        return code
    except KeyboardInterrupt:
        term.note("interrupted")
        return 130
    except BrokenPipeError:  # `routerctl ... | head`: not an error, but flushing again at exit would complain
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return 141
