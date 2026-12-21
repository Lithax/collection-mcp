"""Administration through the router's admin API: identities, connections, router profiles, tokens, configured servers.

Every call here needs a token issued with `--use admin`; the router answers 403 to any other. Durations are whole
seconds (a view turns "30d" into 2592000 with units.parse_duration before it gets here).
"""
from __future__ import annotations

import dataclasses
from typing import Any

from ..errors import RemoteError, TransportError, UsageError
from ..models.admin import TOKEN_USES
from ..models.types import ConnectionNode, Identity, IdentityNode, Setting, TokenRecord
from ..units import parse_duration
from .context import Context
from .result import Controller, Result

_RESET_WORDS = ("default", "reset", "none")


def build_tree(identities: list[Identity], seen: dict[str, list[ConnectionNode]],
               tokens: list[TokenRecord]) -> list[IdentityNode]:
    """Merge the three views the admin API gives (stored identities, connections that signed in, tokens) into one tree.

    A connection appears if it is stored, was seen, or holds a token. Tokens active first, then the dead ones."""
    by_who: dict[tuple[str, str], list[TokenRecord]] = {}
    for t in tokens:
        by_who.setdefault((t.identity, t.connection), []).append(t)

    def build(name: str, conns: dict[str, ConnectionNode]) -> tuple[ConnectionNode, ...]:
        for (who, conn), _ in by_who.items():
            if who == name:
                conns.setdefault(conn, ConnectionNode(name=conn))
        out = []
        for cname, node in sorted(conns.items()):
            mine = sorted(by_who.get((name, cname), []), key=lambda t: (t.state() != "active", t.id))
            out.append(dataclasses.replace(node, tokens=tuple(mine)))
        return tuple(out)

    nodes: list[IdentityNode] = []
    for ident in sorted(identities, key=lambda i: i.name):
        conns = {c.name: ConnectionNode(name=c.name, stored=True, grants=c.grants, profile=c.profile,
                                        disabled=c.disabled, group=c.group, icon=c.icon) for c in ident.connections}
        for n in seen.get(ident.name, []):  # the same, plus when it was first and last seen
            prev = conns.get(n.name)
            if prev is not None and (n.group is None and prev.group is not None or n.icon is None and prev.icon is not None):
                n = dataclasses.replace(n, group=n.group if n.group is not None else prev.group,
                                        icon=n.icon if n.icon is not None else prev.icon)
            conns[n.name] = n
        nodes.append(IdentityNode(name=ident.name, grants=ident.grants, accounts=ident.accounts,
                                  disabled=ident.disabled, icon=ident.icon, connections=build(ident.name, conns)))
    known = {i.name for i in identities}
    for name in sorted({t.identity for t in tokens} - known):
        nodes.append(IdentityNode(name=name or "(none)", known=False, connections=build(name, {})))
    return nodes


def _need(value: str, what: str) -> None:
    if not (value or "").strip():
        raise UsageError(f"the {what} is empty")


def _setting_value(spec: Setting, raw: Any) -> int | None:
    """What a person typed for one setting, as the whole number the router wants.

    None or 'default' puts it back to its default; a bare number is in the setting's own unit (days or seconds); a
    duration such as 90d or 6h is converted (a setting in days takes whole days only)."""
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in _RESET_WORDS):
        return None
    if isinstance(raw, bool):
        raise UsageError(f"{spec.key}: not a number: {raw!r}")
    if isinstance(raw, int):
        return raw
    text = str(raw).strip().lower()
    if text.isdigit():
        return int(text)
    seconds = parse_duration(text)
    if spec.unit == "days":
        if seconds % 86400:
            raise UsageError(f"{spec.key} is in whole days", hint="write a number of days or something like 90d")
        return seconds // 86400
    return seconds


class Admin(Controller):
    def __init__(self, ctx: Context):
        self.ctx = ctx

    # -- the whole picture: identities -> connections -> tokens
    def tree(self) -> Result:
        """Every identity with its connections (stored ones and those that only signed in) and each one's tokens.

        A router that predates the connections route still gives the stored connections and the tokens; a note says
        what is missing."""
        identities = self.ctx.admin.identities()
        tokens = self.ctx.admin.tokens()
        notes: tuple[str, ...] = ()
        try:
            seen = self.ctx.admin.connections()
        except (TransportError, RemoteError):
            seen = {}
            notes = ("this router does not list the connections that signed in (update and restart it): only connections "
                     "with settings, and those that hold a token, are shown",)
        return Result.success("tree", build_tree(identities, seen, tokens), notes=notes)

    # -- what the router's servers offer, for pickers and for reading
    def catalog(self, *, load: bool = False, server: str | None = None) -> Result:
        """Every configured server with its tools. `load` makes the router read servers it has not read yet."""
        servers = self.ctx.admin.catalog(load=load)
        if server:
            servers = [s for s in servers if s.name == server]
            if not servers:
                raise UsageError(f"the router has no server {server!r}", hint="see: routerctl admin servers")
        return Result.success("catalog", servers)

    # -- identities and connections
    def identities(self) -> Result:
        return Result.success("identities", self.ctx.admin.identities())

    def set_identity(self, name: str, *, grants: list[str] | None = None, accounts: list[str] | None = None,
                     disabled: bool | None = None, icon: str | None = None) -> Result:
        """Create or update. What is left out (None) keeps its current value; an empty list or icon='' clears it."""
        _need(name, "identity name")
        ident = self.ctx.admin.set_identity(name, grants=grants, accounts=accounts, disabled=disabled, icon=icon)
        return Result.success("identities", [ident], message=f"saved identity {ident.name}")

    def remove_identity(self, name: str) -> Result:
        _need(name, "identity name")
        return Result.info(f"removed identity {self.ctx.admin.remove_identity(name)}")

    def set_connection(self, identity: str, name: str, *, grants: list[str] | None = None,
                       profile: str | None = None, disabled: bool | None = None,
                       group: str | None = None, icon: str | None = None) -> Result:
        """Create or update one connection of an identity (the identity must exist)."""
        _need(identity, "identity name")
        _need(name, "connection name")
        conn = self.ctx.admin.set_connection(identity, name, grants=grants, profile=profile, disabled=disabled,
                                             group=group, icon=icon)
        extras = [f"profile {conn.profile}"] if conn.profile else []
        if conn.disabled:
            extras.append("disabled")
        return Result.info(f"saved connection {identity}/{conn.name}" + (f" ({', '.join(extras)})" if extras else ""))

    # -- router profiles (what a connection sees; never a grant)
    def groups(self) -> Result:
        try:
            return Result.success("groups", self.ctx.admin.groups())
        except (TransportError, RemoteError):
            return Result.success("groups", {})

    def set_group(self, name: str, *, icon: str | None = None) -> Result:
        _need(name, "group name")
        item = self.ctx.admin.set_group(name.strip(), icon=icon)
        return Result.success("groups", {name.strip(): item}, message=f"saved group {name.strip()}")

    def profiles(self) -> Result:
        return Result.success("profiles", self.ctx.admin.profiles())

    def set_profile(self, name: str, *, expose: list[str] | None = None, exposable: list[str] | None = None,
                    alias: dict[str, str] | None = None, auto_expose: Any = None, alias_expose: Any = None,
                    icon: str | None = None) -> Result:
        _need(name, "profile name")
        prof = self.ctx.admin.set_profile(name, expose=expose, exposable=exposable, alias=alias,
                                          auto_expose=auto_expose, alias_expose=alias_expose, icon=icon)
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

    # -- settings (the lifetimes of tokens and of the router's own sign-in)
    def settings(self) -> Result:
        """The settings an admin token may change, with what is in effect."""
        return Result.success("settings", self.ctx.admin.settings())

    def set_settings(self, changes: dict[str, Any]) -> Result:
        """Change one or more settings in one call; all or nothing.

        A value is a whole number in the setting's unit, a duration such as 90d or 6h, or None / 'default' to go back
        to the default. The router checks the range and that default_ttl_days stays within max_ttl_days."""
        if not isinstance(changes, dict) or not changes:
            raise UsageError("name at least one setting to change", hint="for example max_ttl_days=90d")
        known = {s.key: s for s in self.ctx.admin.settings()}
        body: dict[str, int | None] = {}
        for key, raw in changes.items():
            spec = known.get(key)
            if spec is None:
                raise UsageError(f"the router has no editable setting {key!r}", hint="it has: " + ", ".join(known))
            body[key] = _setting_value(spec, raw)
        saved, restart = self.ctx.admin.set_settings(body)
        notes: tuple[str, ...] = ()
        if restart:
            many = len(restart) > 1
            notes = (f"{', '.join(restart)} {'are' if many else 'is'} read when the router starts: restart the router for "
                     f"{'them' if many else 'it'} to apply.",)
        return Result.success("settings", saved, message=f"saved {', '.join(body)}", notes=notes)

    # -- live logs
    def logs(self, after: int = 0, limit: int = 200, source: str | None = None, level: str | None = None,
             q: str | None = None, server: str | None = None) -> Result:
        return Result.success("logs", self.ctx.admin.logs(
            after=after, limit=limit, source=source, level=level, q=q, server=server))

    # -- servers and keys
    def servers(self) -> Result:
        """The servers as servers.json configures them (the router's `servers` shows what one caller may reach)."""
        return Result.success("configured", self.ctx.admin.servers())

    def server_config(self, server: str) -> Result:
        _need(server, "server name")
        return Result.success("server_config", self.ctx.admin.server_config(server))

    def set_server(self, server: str, config: dict[str, Any]) -> Result:
        _need(server, "server name")
        if not isinstance(config, dict):
            raise UsageError("server config must be an object")
        saved = self.ctx.admin.set_server(server, config)
        return Result.success("server_config", saved, message=f"saved server {saved.name}")

    def remove_server(self, server: str) -> Result:
        _need(server, "server name")
        deleted = self.ctx.admin.remove_server(server)
        return Result.success("deleted", {"deleted": deleted}, message=f"removed server {deleted}")

    def server_action(self, server: str, action: str) -> Result:
        _need(server, "server name")
        _need(action, "action")
        act = action.strip().lower()
        if act not in ("restart", "stop", "probe", "enable", "disable"):
            raise UsageError(f"unknown action {action!r}", hint="use: restart, stop, probe, enable, disable")
        out = self.ctx.admin.server_action(server, act)
        if not out.ok:
            return Result.success("server_action", out, message=out.error or out.message)
        return Result.success("server_action", out, message=out.message)

    def server_log(self, server: str, lines: int = 200) -> Result:
        _need(server, "server name")
        return Result.success("server_log", self.ctx.admin.server_log(server, lines=lines))

    def manifest(self, server: str) -> Result:
        """A server's manifest document. A server without one (stdio) is a normal answer, said in words."""
        _need(server, "server name")
        data = self.ctx.admin.manifest(server)
        if data is None:
            return Result.success("manifest", message=f"{server} has no manifest")
        return Result.success("manifest", data)

    def public_key(self) -> Result:
        return Result.success("key", self.ctx.admin.public_key())
