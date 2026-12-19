"""Administration through the router's admin API: identities, connections, router profiles, tokens, configured servers.

Every call here needs a token issued with `--use admin`; the router answers 403 to any other. Durations are whole
seconds (a view turns "30d" into 2592000 with units.parse_duration before it gets here).
"""
from __future__ import annotations

from typing import Any

from ..errors import UsageError
from ..models.admin import TOKEN_USES
from .context import Context
from .result import Controller, Result


def _need(value: str, what: str) -> None:
    if not (value or "").strip():
        raise UsageError(f"the {what} is empty")


class Admin(Controller):
    def __init__(self, ctx: Context):
        self.ctx = ctx

    # -- identities and connections
    def identities(self) -> Result:
        return Result.success("identities", self.ctx.admin.identities())

    def set_identity(self, name: str, *, grants: list[str] | None = None, accounts: list[str] | None = None,
                     disabled: bool | None = None) -> Result:
        """Create or update. What is left out (None) keeps its current value; an empty list clears it."""
        _need(name, "identity name")
        ident = self.ctx.admin.set_identity(name, grants=grants, accounts=accounts, disabled=disabled)
        return Result.success("identities", [ident], message=f"saved identity {ident.name}")

    def remove_identity(self, name: str) -> Result:
        _need(name, "identity name")
        return Result.info(f"removed identity {self.ctx.admin.remove_identity(name)}")

    def set_connection(self, identity: str, name: str, *, grants: list[str] | None = None,
                       profile: str | None = None, disabled: bool | None = None) -> Result:
        """Create or update one connection of an identity (the identity must exist)."""
        _need(identity, "identity name")
        _need(name, "connection name")
        conn = self.ctx.admin.set_connection(identity, name, grants=grants, profile=profile, disabled=disabled)
        extras = [f"profile {conn.profile}"] if conn.profile else []
        if conn.disabled:
            extras.append("disabled")
        return Result.info(f"saved connection {identity}/{conn.name}" + (f" ({', '.join(extras)})" if extras else ""))

    # -- router profiles (what a connection sees; never a grant)
    def profiles(self) -> Result:
        return Result.success("profiles", self.ctx.admin.profiles())

    def set_profile(self, name: str, *, expose: list[str] | None = None, exposable: list[str] | None = None,
                    alias: dict[str, str] | None = None, auto_expose: Any = None, alias_expose: Any = None) -> Result:
        _need(name, "profile name")
        prof = self.ctx.admin.set_profile(name, expose=expose, exposable=exposable, alias=alias,
                                          auto_expose=auto_expose, alias_expose=alias_expose)
        return Result.success("profiles", [prof], message=f"saved profile {prof.name}")

    # -- tokens
    def tokens(self, *, identity: str | None = None, active_only: bool = False) -> Result:
        records = self.ctx.admin.tokens()
        if identity:
            records = [r for r in records if r.identity == identity]
        if active_only:
            records = [r for r in records if r.state() == "active"]
        return Result.success("tokens", records)

    def issue_token(self, identity: str, connection: str, *, ttl_seconds: int | None = None,
                    grants: list[str] | None = None, use: str = "mcp", label: str = "") -> Result:
        """Mint a token. It comes back once (the router keeps only a record): the view must show it and not store it."""
        _need(identity, "identity name")
        _need(connection, "connection name")
        if use not in TOKEN_USES:
            raise UsageError(f"unknown token use {use!r}", hint="one of: " + ", ".join(TOKEN_USES))
        if ttl_seconds is not None and ttl_seconds < 1:
            raise UsageError("the lifetime must be at least one second")
        issued = self.ctx.admin.issue_token(identity, connection, ttl_seconds=ttl_seconds, grants=grants, use=use,
                                            label=label)
        notes = ["This is the only time the token is shown; the router keeps just its record."]
        if use == "admin":
            notes.append("An admin token can change identities and issue further tokens: keep it out of chats and logs.")
        return Result.success("token", issued, message=f"issued token {issued.record.id}", notes=tuple(notes))

    def revoke_token(self, token_id: str) -> Result:
        _need(token_id, "token id")
        return Result.info(f"revoked token {self.ctx.admin.revoke_token(token_id)}")

    def revocations(self) -> Result:
        return Result.success("revocations", self.ctx.admin.revocations())

    # -- servers and keys
    def servers(self) -> Result:
        """The servers as servers.json configures them (the router's `servers` shows what one caller may reach)."""
        return Result.success("configured", self.ctx.admin.servers())

    def manifest(self, server: str) -> Result:
        """A server's manifest document. A server without one (stdio) is a normal answer, said in words."""
        _need(server, "server name")
        data = self.ctx.admin.manifest(server)
        if data is None:
            return Result.success("manifest", message=f"{server} has no manifest")
        return Result.success("manifest", data)

    def public_key(self) -> Result:
        return Result.success("key", self.ctx.admin.public_key())
