"""Errors every layer can raise. A view turns one into a message and an exit code."""
from __future__ import annotations


class CtlError(Exception):
    """Base class. `hint` is an optional second line telling the user what to try next."""

    exit_code = 1

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


class UsageError(CtlError):
    """The command line (or the parameters a view passed) make no sense."""

    exit_code = 2


class ConfigError(CtlError):
    """Settings or the config file are unusable."""

    exit_code = 2


class AuthError(CtlError):
    """The router refused the token, or the token may not do this."""

    exit_code = 3


class TransportError(CtlError):
    """Could not reach the router, timed out, or got something that is not MCP."""

    exit_code = 4


class RemoteError(CtlError):
    """The router or an upstream tool reported an error."""

    exit_code = 1
