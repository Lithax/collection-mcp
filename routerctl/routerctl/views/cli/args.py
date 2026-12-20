"""Small helpers the command definitions share: argument types, and reading what a person typed or piped in."""
from __future__ import annotations

import argparse
import json
import re
import shlex
from pathlib import Path
from typing import Any

from ...errors import UsageError
from ...units import parse_duration
from .terminal import Terminal


# -- argparse types (a ValueError-like failure here becomes "argument --x: ..." in the usage error)
def duration(text: str) -> int:
    """'90', '15m', '2h', '30d', '1h30m' -> whole seconds."""
    try:
        return parse_duration(text)
    except UsageError as e:
        raise argparse.ArgumentTypeError(f"{e} ({e.hint})" if e.hint else str(e)) from None


def lifetime(text: str) -> int:
    """A duration as whole seconds, or 'none' / 'never' for 0: no time limit."""
    if text.strip().lower() in ("none", "never", "off"):
        return 0
    return duration(text)


def positive_int(text: str) -> int:
    try:
        number = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def positive_float(text: str) -> float:
    try:
        number = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if number <= 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return number


def add_sandbox(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--sandbox", metavar="NAME",
                        help="which sandbox (default: the chat handle's default, else the server's)")


# -- lists and switches: None keeps what the router has, [] clears it, a list replaces it
def split_list(values: list[str] | None) -> list[str]:
    """['a,b', 'c'] -> ['a', 'b', 'c']: a repeated option and a comma list both work."""
    return [item.strip() for value in values or [] for item in value.split(",") if item.strip()]


def list_choice(values: list[str] | None, clear: bool, option: str, clear_option: str) -> list[str] | None:
    if clear and values:
        raise UsageError(f"{option} and {clear_option} contradict each other")
    if clear:
        return []
    return split_list(values) if values else None


def switch(on: bool, off: bool, on_option: str, off_option: str) -> bool | None:
    """Two flags for one setting: True, False, or None when neither was given."""
    if on and off:
        raise UsageError(f"{on_option} and {off_option} contradict each other")
    return True if on else False if off else None


# -- commands and arguments typed on the command line
def shell_words(words: list[str], example: str = "routerctl exec -- COMMAND [ARGS...]") -> str:
    """One word is a shell command line as typed (pipes and && work); several words were split by the local shell, so
    each is quoted to reach the sandbox as it was."""
    words = words[1:] if words[:1] == ["--"] else list(words)
    if not words:
        raise UsageError("there is no command", hint=f"for example: {example}")
    return words[0] if len(words) == 1 else " ".join(shlex.quote(word) for word in words)


_PAIR = re.compile(r"([^=:\s][^=:]*)(:=|=)(.*)", re.S)


def read_local(path: str) -> str:
    try:
        return Path(path).expanduser().read_text(encoding="utf-8")
    except OSError as e:
        raise UsageError(f"cannot read {path}: {e.strerror}") from None
    except UnicodeDecodeError:
        raise UsageError(f"{path} is not UTF-8 text") from None


def load_object(text: str, where: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except ValueError as e:
        raise UsageError(f"{where} is not valid JSON ({e})") from None
    if not isinstance(value, dict):
        raise UsageError(f"{where} must be a JSON object", hint='for example {"name": "work"}')
    return value


def call_arguments(pairs: list[str] | None, args_json: str | None, args_file: str | None,
                   term: Terminal) -> dict[str, Any] | None:
    """The arguments of `routerctl call`: a whole object (--args, --args-file) and NAME=text / NAME:=JSON pairs on top."""
    out: dict[str, Any] = {}
    if args_file:
        text = term.read_text("the arguments") if args_file == "-" else read_local(args_file)
        out.update(load_object(text, f"the arguments in {args_file}"))
    if args_json:
        out.update(load_object(args_json, "--args"))
    for item in pairs or []:
        found = _PAIR.fullmatch(item)
        if not found:
            raise UsageError(f"not an argument: {item!r}", hint="write NAME=text, or NAME:=JSON for numbers, true/false and lists")
        name, sep, value = found.groups()
        if sep == "=":
            out[name] = value
            continue
        try:
            out[name] = json.loads(value)
        except ValueError:
            raise UsageError(f"{name}:= needs JSON, got {value!r}", hint=f'for text write {name}=... instead') from None
    return out or None


def content_from(text: str | None, local: str | None, term: Terminal) -> str:
    """What a write command sends: --text, a local file (--from PATH; '-' is standard input), or standard input."""
    if text is not None and local:
        raise UsageError("give --text or --from, not both")
    if text is not None:
        return text
    if local and local != "-":
        return read_local(local)
    return term.read_text("the file content")
