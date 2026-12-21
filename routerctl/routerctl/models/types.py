"""Plain data the models return. No network and no printing here: views and tests can build these by hand.

The sandbox server answers in text (JSON for the sandbox tools, a fixed layout for command output), the admin
API in JSON. This module turns both into small frozen dataclasses so the layers above never parse anything.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any

from ..errors import RemoteError


def to_jsonable(obj: Any) -> Any:
    """Dataclasses, tuples and the like as plain JSON types (for --json output and for web views)."""
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in obj]
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    return str(obj)


def loads_json(text: str, what: str) -> Any:
    """json.loads that reports a reply that is not JSON as a RemoteError naming what was being asked."""
    try:
        return json.loads(text)
    except ValueError:
        snippet = " ".join(text.split())[:120]
        raise RemoteError(f"{what}: the reply was not JSON", hint=f"it began with: {snippet!r}") from None


def _tuple(value: Any) -> tuple[Any, ...]:
    return tuple(value) if isinstance(value, (list, tuple)) else ()


# -- sandboxes ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Mount:
    name: str
    guest: str
    mode: str = "rw"

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Mount":
        return cls(name=str(d.get("name", "")), guest=str(d.get("guest", "")), mode=str(d.get("mode", "rw")))


@dataclass(frozen=True)
class Sandbox:
    name: str
    backend: str = ""
    image: str = ""
    state: str = ""
    runtime_state: str | None = None
    owner: str = ""
    cpus: float | None = None
    memory_mb: int | None = None
    disk_mb: int | None = None
    pids: int | None = None
    network: str = ""
    ports: tuple[Any, ...] = ()
    workdir: str = ""
    mounts: tuple[Mount, ...] = ()
    profile: str | None = None
    env_names: tuple[str, ...] = ()
    expires_in_seconds: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)  # whatever else the server sent (ip, usage, warning, ...)

    @classmethod
    def from_dict(cls, d: Any) -> "Sandbox":
        if not isinstance(d, dict) or not d.get("name"):
            raise RemoteError("the sandbox server returned a sandbox without a name")
        known = {f.name for f in fields(cls)} - {"extra"}
        kw = {k: v for k, v in d.items() if k in known}
        kw["name"] = str(d["name"])
        kw["mounts"] = tuple(Mount.from_dict(m) for m in d.get("mounts") or () if isinstance(m, dict))
        kw["ports"] = _tuple(d.get("ports"))
        kw["env_names"] = tuple(str(x) for x in _tuple(d.get("env_names")))
        for key in ("backend", "image", "state", "owner", "network", "workdir"):
            kw[key] = "" if kw.get(key) is None else str(kw[key])
        return cls(extra={k: v for k, v in d.items() if k not in known}, **kw)

    @property
    def status(self) -> str:
        """What the sandbox is doing now. `state` is what the registry says; after a restart of the server it can
        still say running while the runtime has stopped, so the runtime wins when it is known."""
        return self.runtime_state or self.state or "?"

    @property
    def running(self) -> bool:
        return self.status == "running"


# -- command output ----------------------------------------------------------------------------------------
STDOUT_MARK = "--- stdout ---"
STDERR_MARK = "--- stderr ---"
_DURATION = re.compile(r"  \((\d+(?:\.\d+)?)s\)$")
_EXIT = re.compile(r"exit code: (-?\d+)")
_SIGNAL = re.compile(r"terminated by signal (\d+)(?: \(([A-Za-z0-9?]+)\))?")
_NOTE = re.compile(r"\[(?:session: .*|output truncated at .*)\]")


@dataclass(frozen=True)
class ExecResult:
    """A finished command. `exit_code` is None when the process did not exit by itself (timeout, kill, signal)."""

    exit_code: int | None = 0
    stdout: str = ""
    stderr: str = ""
    duration: float | None = None
    timed_out: bool = False
    killed: bool = False
    signal_number: int | None = None
    signal_name: str | None = None
    notes: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def returncode(self) -> int:
        """The code a terminal program should exit with: the command's own, or the shell convention for the rest."""
        if self.timed_out:
            return 124
        if self.killed:
            return 137
        if self.signal_number is not None:
            return 128 + self.signal_number
        return self.exit_code if self.exit_code is not None else 0


def parse_exec(text: str) -> ExecResult:
    """Read the sandbox server's rendering of a command (see shellcore.format_result).

    Handles both layouts: the original (a status line, then labelled sections) and the lean one a handle can ask
    for (no status line when the command succeeded, no label when stdout is all there is)."""
    lines = text.split("\n")
    notes: list[str] = []
    while lines and lines[0].startswith("[session:") and lines[0].endswith("]"):
        notes.append(lines.pop(0))
    if lines and _NOTE.fullmatch(lines[-1]) and lines[-1].startswith("[output truncated"):
        notes.append(lines.pop())

    exit_code: int | None = 0
    duration: float | None = None
    timed_out = killed = False
    sig_no: int | None = None
    sig_name: str | None = None
    if lines:
        head = lines[0]
        m = _DURATION.search(head)
        bare = head[: m.start()] if m else head
        found = True
        if (e := _EXIT.fullmatch(bare)):
            exit_code = int(e.group(1))
        elif bare.startswith("TIMED OUT"):
            exit_code, timed_out = None, True
        elif bare.startswith("KILLED:"):
            exit_code, killed = None, True
        elif (s := _SIGNAL.fullmatch(bare)):
            exit_code, sig_no, sig_name = None, int(s.group(1)), (s.group(2) if s.group(2) != "?" else None)
        else:
            found = False
        if found:
            lines.pop(0)
            duration = float(m.group(1)) if m else None

    out: list[str] = []
    err: list[str] = []
    current = out
    for line in lines:
        if line == STDOUT_MARK:
            current = out
        elif line == STDERR_MARK:
            current = err
        else:
            current.append(line)
    if out == ["(no output)"] and not err:
        out = []
    return ExecResult(exit_code=exit_code, stdout="\n".join(out), stderr="\n".join(err), duration=duration,
                      timed_out=timed_out, killed=killed, signal_number=sig_no, signal_name=sig_name,
                      notes=tuple(notes))


# -- the router's servers ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class ServerInfo:
    name: str
    transport: str = ""
    description: str = ""
    disabled: bool = False
    connected: bool | None = None
    sessions: str = ""
    advertised: tuple[str, ...] = ()
    callable_count: int | None = None
    managed: str = ""

    @classmethod
    def from_dict(cls, d: Any) -> "ServerInfo":
        if not isinstance(d, dict) or not d.get("name"):
            raise RemoteError("the router returned a server without a name")
        count = d.get("callable_count")
        return cls(name=str(d["name"]), transport=str(d.get("transport") or ""),
                   description=str(d.get("description") or ""), disabled=bool(d.get("disabled")),
                   connected=d.get("connected") if isinstance(d.get("connected"), bool) else None,
                   sessions=str(d.get("sessions") or ""), advertised=tuple(str(x) for x in _tuple(d.get("advertised"))),
                   callable_count=count if isinstance(count, int) else None, managed=str(d.get("managed") or ""))


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str = ""
    advertised: bool = False  # in the connection's own tool list, as opposed to reachable only through `call`


# -- identities, tokens (the admin API) --------------------------------------------------------------------
@dataclass(frozen=True)
class Connection:
    """`grants` is None when the connection does not narrow what its identity may do, and an empty tuple when it was set
    to allow nothing: the router tells the two apart, so this does too."""

    name: str
    grants: tuple[str, ...] | None = None
    profile: str | None = None
    disabled: bool = False
    group: str | None = None
    icon: str | None = None

    @classmethod
    def from_dict(cls, name: str, d: dict[str, Any]) -> "Connection":
        profile = d.get("profile")
        grants = d.get("grants")
        group = d.get("group")
        icon = d.get("icon")
        return cls(name=name, grants=tuple(str(g) for g in grants) if isinstance(grants, list) else None,
                   profile=str(profile) if profile else None, disabled=bool(d.get("disabled")),
                   group=str(group) if isinstance(group, str) and group else None,
                   icon=str(icon) if isinstance(icon, str) and icon else None)


@dataclass(frozen=True)
class Identity:
    name: str
    grants: tuple[str, ...] = ()
    accounts: tuple[str, ...] = ()
    disabled: bool = False
    icon: str | None = None
    connections: tuple[Connection, ...] = ()

    @classmethod
    def from_dict(cls, name: str, d: dict[str, Any]) -> "Identity":
        conns = d.get("connections") if isinstance(d.get("connections"), dict) else {}
        icon = d.get("icon")
        return cls(name=name, grants=tuple(str(g) for g in _tuple(d.get("grants"))),
                   accounts=tuple(str(a) for a in _tuple(d.get("accounts"))), disabled=bool(d.get("disabled")),
                   icon=str(icon) if isinstance(icon, str) and icon else None,
                   connections=tuple(Connection.from_dict(k, v) for k, v in sorted(conns.items())
                                     if isinstance(v, dict)))


@dataclass(frozen=True)
class TokenRecord:
    id: str
    identity: str = ""
    connection: str = ""
    use: str = "mcp"
    created: int | None = None
    expires: int | None = None
    last_used: int | None = None
    revoked: bool = False
    grants: tuple[str, ...] | None = None  # None = everything the identity may do
    label: str = ""

    @classmethod
    def from_dict(cls, d: Any) -> "TokenRecord":
        if not isinstance(d, dict) or not d.get("id"):
            raise RemoteError("the router returned a token record without an id")
        grants = d.get("grants")
        return cls(id=str(d["id"]), identity=str(d.get("identity") or ""), connection=str(d.get("connection") or ""),
                   use=str(d.get("use") or "mcp"),
                   created=int(d["created"]) if isinstance(d.get("created"), (int, float)) and d["created"] else None,
                   expires=int(d["expires"]) if isinstance(d.get("expires"), (int, float)) else None,
                   last_used=int(d["last_used"]) if isinstance(d.get("last_used"), (int, float)) and d["last_used"] else None,
                   revoked=bool(d.get("revoked")),
                   grants=tuple(str(g) for g in grants) if isinstance(grants, list) and grants else None,
                   label=str(d.get("label") or ""))

    def state(self, now: float | None = None) -> str:
        if self.revoked:
            return "revoked"
        if self.expires is not None and self.expires <= (time.time() if now is None else now):
            return "expired"
        return "active"


@dataclass(frozen=True)
class IssuedToken:
    """A new token. It is shown once; `token` stays out of repr() so it cannot end up in a log by accident."""

    token: str = field(repr=False)
    record: TokenRecord = field(default_factory=lambda: TokenRecord(id=""))


# -- configured servers and router profiles (the admin API) ------------------------------------------------
@dataclass(frozen=True)
class ConfiguredServer:
    """A server as servers.json describes it (admin API), plus runtime health/session details when the router sends them."""

    name: str
    transport: str = ""
    description: str = ""
    disabled: bool = False
    notices: bool = False
    skills: bool = False
    connected: bool | None = None
    session_count: int = 0
    sessions: tuple[dict[str, Any], ...] = ()
    sessions_mode: str = ""
    catalog_loaded: bool = False
    tool_count: int | None = None
    managed: bool = False
    managed_status: str | None = None
    autostart: bool = False
    endpoint: str = ""
    allow_tools: tuple[str, ...] | None = None
    deny_tools: tuple[str, ...] = ()
    last_error: str | None = None
    last_error_at: int | None = None
    last_ok_at: int | None = None
    last_latency_ms: int | None = None

    @classmethod
    def from_dict(cls, name: str, d: Any) -> "ConfiguredServer":
        d = d if isinstance(d, dict) else {}
        def opt_int(key: str) -> int | None:
            v = d.get(key)
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        raw_sessions = d.get("sessions")
        sessions = tuple(s for s in raw_sessions if isinstance(s, dict)) if isinstance(raw_sessions, list) else ()
        allow = d.get("allow_tools")
        return cls(
            name=name,
            transport=str(d.get("transport") or ""),
            description=str(d.get("description") or ""),
            disabled=bool(d.get("disabled")),
            notices=bool(d.get("notices")),
            skills=bool(d.get("skills")),
            connected=bool(d["connected"]) if isinstance(d.get("connected"), bool) else None,
            session_count=int(d["session_count"]) if isinstance(d.get("session_count"), int) else len(sessions),
            sessions=sessions,
            sessions_mode=str(d.get("sessions_mode") or ""),
            catalog_loaded=bool(d.get("catalog_loaded")),
            tool_count=opt_int("tool_count"),
            managed=bool(d.get("managed")),
            managed_status=str(d["managed_status"]) if d.get("managed_status") else None,
            autostart=bool(d.get("autostart")),
            endpoint=str(d.get("endpoint") or ""),
            allow_tools=tuple(str(x) for x in allow) if isinstance(allow, list) else None,
            deny_tools=tuple(str(x) for x in _tuple(d.get("deny_tools"))),
            last_error=str(d["last_error"]) if d.get("last_error") else None,
            last_error_at=opt_int("last_error_at"),
            last_ok_at=opt_int("last_ok_at"),
            last_latency_ms=opt_int("last_latency_ms"),
        )


@dataclass(frozen=True)
class Profile:
    """A router tool-visibility profile: a convenience for what a connection sees, never a grant."""

    name: str
    expose: tuple[str, ...] = ()
    exposable: tuple[str, ...] = ()
    alias: dict[str, str] = field(default_factory=dict)
    auto_expose: Any = None
    alias_expose: Any = None
    icon: str | None = None

    @classmethod
    def from_dict(cls, name: str, d: Any) -> "Profile":
        d = d if isinstance(d, dict) else {}
        alias = d.get("alias")
        icon = d.get("icon")
        return cls(name=name, expose=tuple(str(x) for x in _tuple(d.get("expose"))),
                   exposable=tuple(str(x) for x in _tuple(d.get("exposable"))),
                   alias={str(k): str(v) for k, v in alias.items()} if isinstance(alias, dict) else {},
                   auto_expose=d.get("auto_expose"), alias_expose=d.get("alias_expose"),
                   icon=str(icon) if isinstance(icon, str) and icon else None)


@dataclass(frozen=True)
class Setting:
    """One router setting the admin API lets an admin token change (token and sign-in lifetimes).

    `value` is what is in effect (None: the library's own default applies); `explicit` says it was set, not inherited.
    `restart` means the router reads it once at start-up.
    """

    key: str
    value: int | None = None
    default: int | None = None
    explicit: bool = False
    unit: str = ""
    minimum: int | None = None
    maximum: int | None = None
    restart: bool = False
    about: str = ""

    @classmethod
    def from_dict(cls, d: Any) -> "Setting":
        if not isinstance(d, dict) or not d.get("key"):
            raise RemoteError("the router returned a setting without a key")

        def number(name: str) -> int | None:
            v = d.get(name)
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

        return cls(key=str(d["key"]), value=number("value"), default=number("default"), explicit=bool(d.get("explicit")),
                   unit=str(d.get("unit") or ""), minimum=number("minimum"), maximum=number("maximum"),
                   restart=bool(d.get("restart")), about=str(d.get("about") or ""))


# -- connections that signed in, the tree, and the tool catalog (the admin API) ----------------------------------
@dataclass(frozen=True)
class ConnectionNode:
    """One connection of an identity as the admin API reports it.

    A connection is not something an admin has to create: the worker, the bridge and the router's own sign-in invent
    names such as `claude`. `stored` says auth.json has settings for it (a profile, grants, disabled); one that is
    only seen has the identity's grants and no profile. `first_seen` / `last_seen` are epoch seconds. `tokens` is filled
    in by the tree (every token issued for this identity and connection)."""

    name: str
    stored: bool = False
    grants: tuple[str, ...] | None = None  # narrows the identity's grants; None = no narrowing, () = allows nothing
    profile: str | None = None
    disabled: bool = False
    group: str | None = None
    icon: str | None = None
    first_seen: int | None = None
    last_seen: int | None = None
    tokens: tuple[TokenRecord, ...] = ()

    @classmethod
    def from_dict(cls, name: str, d: Any) -> "ConnectionNode":
        d = d if isinstance(d, dict) else {}

        def epoch(key: str) -> int | None:
            v = d.get(key)
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v else None

        grants = d.get("grants")
        profile = d.get("profile")
        group = d.get("group")
        icon = d.get("icon")
        return cls(name=name, stored=bool(d.get("stored")),
                   grants=tuple(str(g) for g in grants) if isinstance(grants, list) else None,
                   profile=str(profile) if profile else None, disabled=bool(d.get("disabled")),
                   group=str(group) if isinstance(group, str) and group else None,
                   icon=str(icon) if isinstance(icon, str) and icon else None,
                   first_seen=epoch("first_seen"), last_seen=epoch("last_seen"))


@dataclass(frozen=True)
class IdentityNode:
    """An identity with its connections and, under each, its tokens: the whole Identities -> Connections -> Tokens tree.

    `known` is False for tokens whose identity the router no longer has (a removed identity): they are listed so they
    can be revoked, under a node that has no grants and no accounts."""

    name: str
    grants: tuple[str, ...] = ()
    accounts: tuple[str, ...] = ()
    disabled: bool = False
    icon: str | None = None
    known: bool = True
    connections: tuple[ConnectionNode, ...] = ()


@dataclass(frozen=True)
class CatalogTool:
    name: str
    description: str = ""


@dataclass(frozen=True)
class CatalogServer:
    """A configured server and the tools it offers, as the admin API's catalog lists them (no grants apply: an admin
    token sees everything). `loaded` is False for a server the router has not read yet; ask with load=True to read it."""

    name: str
    description: str = ""
    disabled: bool = False
    loaded: bool = False
    tools: tuple[CatalogTool, ...] = ()
    error: str | None = None

    @classmethod
    def from_dict(cls, name: str, d: Any) -> "CatalogServer":
        d = d if isinstance(d, dict) else {}
        tools = tuple(CatalogTool(name=str(t["name"]), description=str(t.get("description") or ""))
                      for t in d.get("tools") or () if isinstance(t, dict) and t.get("name"))
        err = d.get("error")
        return cls(name=name, description=str(d.get("description") or ""), disabled=bool(d.get("disabled")),
                   loaded=bool(d.get("loaded")), tools=tools, error=str(err) if err else None)


# -- live logs, server config editing, and server actions (the admin API) ----------------------------------

@dataclass(frozen=True)
class LogEntry:
    seq: int = 0
    ts: str = ""
    level: str = "info"
    source: str = "router"
    message: str = ""
    target: str | None = None
    chat: str | None = None
    args: str | None = None
    result: str | None = None
    ms: int | None = None

    @classmethod
    def from_dict(cls, d: Any) -> "LogEntry":
        d = d if isinstance(d, dict) else {}
        ms = d.get("ms")
        return cls(
            seq=int(d["seq"]) if isinstance(d.get("seq"), int) else 0,
            ts=str(d.get("ts") or ""),
            level=str(d.get("level") or "info"),
            source=str(d.get("source") or "router"),
            message=str(d.get("message") or ""),
            target=str(d["target"]) if d.get("target") is not None else None,
            chat=str(d["chat"]) if d.get("chat") is not None else None,
            args=str(d["args"]) if d.get("args") is not None else None,
            result=str(d["result"]) if d.get("result") is not None else None,
            ms=int(ms) if isinstance(ms, (int, float)) and not isinstance(ms, bool) else None,
        )


@dataclass(frozen=True)
class LogPage:
    entries: tuple[LogEntry, ...] = ()
    seq: int = 0
    total: int = 0

    @classmethod
    def from_dict(cls, d: Any) -> "LogPage":
        d = d if isinstance(d, dict) else {}
        raw = d.get("entries")
        entries = tuple(LogEntry.from_dict(x) for x in raw if isinstance(x, dict)) if isinstance(raw, list) else ()
        return cls(
            entries=entries,
            seq=int(d["seq"]) if isinstance(d.get("seq"), int) else 0,
            total=int(d["total"]) if isinstance(d.get("total"), int) else len(entries),
        )


@dataclass(frozen=True)
class ServerConfig:
    name: str
    config: dict[str, Any] = field(default_factory=dict)
    masked_headers: tuple[str, ...] = ()
    masked_env: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, name: str, d: Any) -> "ServerConfig":
        d = d if isinstance(d, dict) else {}
        cfg = d.get("config")
        return cls(
            name=str(d.get("name") or name),
            config=dict(cfg) if isinstance(cfg, dict) else {},
            masked_headers=tuple(str(x) for x in _tuple(d.get("masked_headers"))),
            masked_env=tuple(str(x) for x in _tuple(d.get("masked_env"))),
        )


@dataclass(frozen=True)
class ServerLog:
    server: str
    exists: bool = False
    lines: tuple[str, ...] = ()
    truncated: bool = False
    error: str | None = None

    @classmethod
    def from_dict(cls, server: str, d: Any) -> "ServerLog":
        d = d if isinstance(d, dict) else {}
        err = d.get("error")
        return cls(
            server=str(d.get("server") or server),
            exists=bool(d.get("exists")),
            lines=tuple(str(x) for x in _tuple(d.get("lines"))),
            truncated=bool(d.get("truncated")),
            error=str(err) if err else None,
        )


@dataclass(frozen=True)
class ServerActionResult:
    server: str
    action: str
    ok: bool = True
    message: str = ""
    tool_count: int | None = None
    latency_ms: int | None = None
    error: str | None = None

    @classmethod
    def from_dict(cls, server: str, action: str, d: Any) -> "ServerActionResult":
        d = d if isinstance(d, dict) else {}
        tc = d.get("tool_count")
        lm = d.get("latency_ms")
        err = d.get("error")
        return cls(
            server=str(d.get("server") or server),
            action=str(d.get("action") or action),
            ok=bool(d.get("ok", True)),
            message=str(d.get("message") or ""),
            tool_count=int(tc) if isinstance(tc, (int, float)) and not isinstance(tc, bool) else None,
            latency_ms=int(lm) if isinstance(lm, (int, float)) and not isinstance(lm, bool) else None,
            error=str(err) if err else None,
        )
