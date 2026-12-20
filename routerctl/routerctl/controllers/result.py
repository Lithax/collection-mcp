"""What every controller returns, and the base class that guarantees it.

A view only ever sees a Result. `kind` says what `data` is, so a renderer (text, JSON, a web page, a TUI widget) can pick
a layout without guessing:

  kind            data
  --------------  -------------------------------------------------------------
  error           None (message, hint and exit_code say what happened)
  message         None (message holds the one line to show)
  status          dict: url, profile, token (masked), token_source, sandbox_server, handle, server, protocol,
                  servers (list[ServerInfo] or None), admin (True, False, or None if unknown). Not ok when the
                  router cannot be reached, but the data is still there for a view to show
  handle          str: a chat handle
  servers         list[ServerInfo]: what this token may reach
  configured      list[ConfiguredServer]: what servers.json holds (admin API)
  tools           list[ToolInfo]
  tool            the schema as the router sent it (parsed JSON or text)
  skills          str: the skill list or one skill's text
  sandboxes       list[Sandbox] (one element for show, create and start)
  backends        parsed JSON from sandbox_backends or image_list
  exec            ExecResult (exit_code is the command's own, see Result.exit_code)
  check           parsed JSON from check_command or shell_info
  text            str: file contents, a directory listing, a diff, a server's own words
  identities      list[Identity]
  tree            list[IdentityNode]: identities with their connections (stored and seen) and each one's tokens
  catalog         list[CatalogServer]: every configured server with the tools it offers (admin API)
  profiles        list[Profile]
  settings        list[Setting]: the router's lifetimes (token ceiling and default, sign-in), with what is in effect
  tokens          list[TokenRecord]
  token           IssuedToken (shown once; Result.notes say so)
  revocations     list[str]
  manifest        parsed JSON (a server without a manifest is a message and no data)
  key             str (PEM)
  config          dict: path, exists, default, selected, url, token (masked), token_source, timeout,
                  sandbox_server, handle, profiles (saved ones, tokens masked)

Exit codes: 0 fine; 1 the router or an upstream tool reported an error; 2 bad usage or settings; 3 the token was
refused or may not do this; 4 the router could not be reached. A command that ran in a sandbox exits with its own code
(so `routerctl exec -- make test` works in a shell script), which can overlap with these: use --json for the details.
"""
from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import Any, Callable

from ..errors import CtlError


@dataclass(frozen=True)
class Result:
    ok: bool
    kind: str = "message"
    data: Any = None
    message: str = ""
    hint: str = ""
    exit_code: int = 0
    notes: tuple[str, ...] = ()  # extra lines a view may show after the data (for example "token shown once")

    @classmethod
    def success(cls, kind: str = "message", data: Any = None, *, message: str = "", exit_code: int = 0,
                notes: tuple[str, ...] = ()) -> "Result":
        return cls(ok=True, kind=kind, data=data, message=message, exit_code=exit_code, notes=tuple(notes))

    @classmethod
    def info(cls, message: str) -> "Result":
        return cls.success("message", message=message)

    @classmethod
    def failure(cls, error: CtlError | str, *, exit_code: int | None = None) -> "Result":
        if isinstance(error, CtlError):
            return cls(ok=False, kind="error", message=str(error), hint=error.hint,
                       exit_code=error.exit_code if exit_code is None else exit_code)
        return cls(ok=False, kind="error", message=str(error), exit_code=1 if exit_code is None else exit_code)


def _guarded(fn: Callable[..., Result]) -> Callable[..., Result]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Result:
        try:
            return fn(*args, **kwargs)
        except CtlError as e:
            return Result.failure(e)

    return wrapper


class Controller:
    """Every public method of a subclass is wrapped so a CtlError comes back as a failed Result, never as an exception.

    Anything else (a bug) still raises: hiding it would make it harder to find. Names starting with an underscore are
    helpers and are left alone."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for name, value in list(vars(cls).items()):
            if not name.startswith("_") and callable(value) and not isinstance(value, (staticmethod, classmethod, type)):
                setattr(cls, name, _guarded(value))
