"""Turn a Result into what the terminal shows: text for people, JSON for programs.

Text: the answer goes to standard output, so `$(routerctl ...)` and pipes receive data and nothing else. Everything
about the run (the controller's message when there is data too, notes, errors) goes to standard error.
JSON (--json): exactly one JSON document on standard output, errors included, and nothing else on either stream.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from ...controllers import Result
from ...models.types import ExecResult, Sandbox, to_jsonable
from ...units import format_duration
from .tables import clip, joined, pairs, table, when
from .terminal import Terminal

# A renderer gets the data, the terminal and the command's layout hint ("detail": show one item in full, not as a row).
Renderer = Callable[[Any, Terminal, str | None], None]


def payload(result: Result) -> dict[str, Any]:
    """The JSON form of a Result: the same fields a web view or a test would look at."""
    out: dict[str, Any] = {"ok": result.ok, "kind": result.kind, "exit_code": result.exit_code}
    if result.message:
        out["message"] = result.message
    if result.hint:
        out["hint"] = result.hint
    out["data"] = to_jsonable(result.data)
    if result.notes:
        out["notes"] = list(result.notes)
    return out


def render(result: Result, term: Terminal, *, as_json: bool = False, layout: str | None = None) -> None:
    if as_json:
        term.say(json.dumps(payload(result), indent=2, ensure_ascii=False))
        return
    if result.data is None:
        if result.ok and result.message:
            term.say(result.message)
    else:
        if result.ok and result.message:
            term.note(result.message)
        _RENDERERS.get(result.kind, _as_json)(result.data, term, layout)
    if not result.ok:
        term.note(f"error: {result.message}")
        if result.hint:
            term.note(f"hint: {result.hint}")
    for line in result.notes:
        term.note(line)


# -- generic -----------------------------------------------------------------------------------------------
def _text(data: str, term: Terminal, layout: str | None) -> None:
    if data:
        term.say(data)


def _as_json(data: Any, term: Terminal, layout: str | None) -> None:
    term.say(data if isinstance(data, str) else json.dumps(to_jsonable(data), indent=2, ensure_ascii=False))


def _lines(data: list[str], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("none")
    for line in data:
        term.say(line)


def _onoff(value: Any) -> str | None:
    return None if value is None else ("on" if value else "off")


# -- connection --------------------------------------------------------------------------------------------
def _token_text(data: dict[str, Any]) -> str:
    """'mcpr_... (60 chars) from $ROUTERCTL_TOKEN', or just '(none)' when no token is configured."""
    return data["token"] if data["token_source"] == "none" else f"{data['token']} from {data['token_source']}"


def _status(data: dict[str, Any], term: Terminal, layout: str | None) -> None:
    server = data.get("server") or {}
    answered = " ".join(str(x) for x in (server.get("name"), server.get("version")) if x) or None
    if answered and data.get("protocol"):
        answered += f" (MCP {data['protocol']})"
    if data.get("admin_only"):
        answered = "the admin API only (this is an admin token: no sandboxes or tools)"
    admin = {True: "yes", False: "no (this token cannot administer)", None: "unknown"}[data.get("admin")]
    rows = [("router", data["url"]), ("answered by", answered), ("profile", data["profile"]),
            ("token", _token_text(data)), ("handle", data["handle"]),
            ("sandbox server", data["sandbox_server"]), ("may administer", admin)]
    for line in pairs(rows):
        term.say(line)
    if data.get("servers"):
        term.say()
        _servers(data["servers"], term, layout)


def _config(data: dict[str, Any], term: Terminal, layout: str | None) -> None:
    path = data["path"] + ("" if data["exists"] else " (not created yet)")
    rows = [("config file", path), ("default profile", data["default"]), ("profile in use", data["selected"]),
            ("url", data["url"]), ("token", _token_text(data)),
            ("network timeout", f"{data['timeout']:g}s"), ("sandbox server", data["sandbox_server"]),
            ("handle", data["handle"])]
    for line in pairs(rows):
        term.say(line)
    saved = data.get("profiles") or {}
    if not saved:
        term.say()
        term.say("no saved profiles: create one with `routerctl login`")
        return
    term.say()
    term.say("saved profiles (* is the default):")
    body = []
    for name, entry in sorted(saved.items()):
        secret = f"file {entry['token_file']}" if entry.get("token_file") else entry.get("token")
        body.append(("*" if name == data["default"] else "", name, entry.get("url"), secret))
    for line in table(("", "PROFILE", "URL", "TOKEN"), body):
        term.say(line)


def _handle(data: str, term: Terminal, layout: str | None) -> None:
    term.say(data)
    if term.stdout_is_tty:
        term.note(f"use it with --handle, or: export ROUTERCTL_HANDLE={data}")


# -- the router --------------------------------------------------------------------------------------------
def _state(server: Any) -> str:
    if server.disabled:
        return "disabled"
    return {True: "connected", False: "idle", None: "-"}[server.connected]


def _servers(data: list[Any], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("the router shows this token no servers")
        return
    rows = [(s.name, s.transport, _state(s), len(s.advertised), s.callable_count, clip(s.description, 60))
            for s in data]
    for line in table(("SERVER", "TRANSPORT", "STATE", "LISTED", "CALLABLE", "DESCRIPTION"), rows):
        term.say(line)


def _configured(data: list[Any], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("no servers are configured")
        return
    rows = []
    for s in data:
        flags = [name for name, on in (("disabled", s.disabled), ("notices", s.notices), ("skills", s.skills)) if on]
        rows.append((s.name, s.transport, joined(flags), clip(s.description, 60)))
    for line in table(("SERVER", "TRANSPORT", "FLAGS", "DESCRIPTION"), rows):
        term.say(line)


def _tools(data: list[Any], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("this server has no tools you may use")
        return
    rows = [(t.name, "listed" if t.advertised else "call", clip(t.description, 80)) for t in data]
    for line in table(("TOOL", "VIA", "DESCRIPTION"), rows):
        term.say(line)


# -- sandboxes ---------------------------------------------------------------------------------------------
def _number(value: float | int | None) -> str | None:
    return None if value is None else f"{value:g}"


def _left(seconds: int | None) -> str | None:
    return None if seconds is None else format_duration(seconds)


def _sandbox_detail(box: Sandbox) -> list[str]:
    state = box.status
    if box.state and box.state != state:
        state += f" (the registry says {box.state})"
    limits = [text for text in (
        f"{box.cpus:g} cpus" if box.cpus is not None else "",
        f"{box.memory_mb} MB memory" if box.memory_mb is not None else "",
        f"{box.disk_mb} MB disk" if box.disk_mb is not None else "",
        f"{box.pids} pids" if box.pids is not None else "") if text]
    rows: list[tuple[str, Any]] = [
        ("name", box.name), ("state", state), ("backend", box.backend), ("image", box.image), ("owner", box.owner),
        ("network", box.network), ("ports", joined(box.ports)), ("workdir", box.workdir), ("limits", joined(limits)),
        ("preset", box.profile), ("env", joined(box.env_names)), ("expires in", _left(box.expires_in_seconds))]
    for key, value in box.extra.items():
        rows.append((key, value if isinstance(value, str) else json.dumps(value)))
    lines = pairs(rows)
    if box.mounts:
        lines.append("mounts:")
        lines.extend(f"  {m.name}: {m.guest} ({m.mode})" for m in box.mounts)
    return lines


def _sandboxes(data: list[Sandbox], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("no sandboxes")
        return
    if layout == "detail":
        for i, box in enumerate(data):
            if i:
                term.say()
            for line in _sandbox_detail(box):
                term.say(line)
        return
    rows = [(b.name, b.status, b.backend, b.network, _number(b.cpus),
             None if b.memory_mb is None else f"{b.memory_mb} MB", _left(b.expires_in_seconds), b.image) for b in data]
    for line in table(("NAME", "STATE", "BACKEND", "NETWORK", "CPUS", "MEMORY", "EXPIRES", "IMAGE"), rows):
        term.say(line)


def _exec(res: ExecResult, term: Terminal, layout: str | None) -> None:
    """The command's own output on the matching streams, so `routerctl exec ... > out 2> err` behaves as expected."""
    if res.stdout:
        term.say(res.stdout)
    if res.stderr:
        term.note(res.stderr)
    for line in res.notes:
        term.note(line)
    if res.timed_out:
        term.note("routerctl: the command timed out")
    elif res.killed:
        term.note("routerctl: the command was killed")
    elif res.signal_number is not None:
        name = f" ({res.signal_name})" if res.signal_name else ""
        term.note(f"routerctl: the command was terminated by signal {res.signal_number}{name}")


# -- administration ----------------------------------------------------------------------------------------
def _identities(data: list[Any], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("no identities")
        return
    for i, ident in enumerate(data):
        if i:
            term.say()
        term.say(ident.name + ("  (disabled)" if ident.disabled else ""))
        for line in pairs([("grants", joined(ident.grants)), ("accounts", joined(ident.accounts))], "  "):
            term.say(line)
        if ident.connections:
            term.say("  connections:")
            for conn in ident.connections:
                bits = [f"tool profile {conn.profile}" if conn.profile else "",
                        f"grants {joined(conn.grants)}" if conn.grants else "", "disabled" if conn.disabled else ""]
                extra = "; ".join(b for b in bits if b)
                term.say(f"    {conn.name}" + (f"  ({extra})" if extra else ""))


def _profiles(data: list[Any], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("no router profiles")
        return
    for i, prof in enumerate(data):
        if i:
            term.say()
        term.say(prof.name)
        aliases = joined(f"{short} = {target}" for short, target in sorted(prof.alias.items()))
        rows = [("expose", joined(prof.expose)), ("exposable", joined(prof.exposable)), ("alias", aliases),
                ("auto_expose", _onoff(prof.auto_expose)), ("alias_expose", _onoff(prof.alias_expose))]
        for line in pairs(rows, "  "):
            term.say(line)


def _setting_text(value: int | None, unit: str) -> str:
    if value is None:
        return "library default"
    return f"{value}d" if unit == "days" else format_duration(value)


def _settings(data: list[Any], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("the router has no editable settings")
        return
    rows = [(s.key, _setting_text(s.value, s.unit), "set" if s.explicit else "default",
             f"{_setting_text(s.minimum, s.unit)} to {_setting_text(s.maximum, s.unit)}",
             "needs a router restart" if s.restart else None) for s in data]
    for line in table(("SETTING", "VALUE", "STATE", "RANGE", "NOTE"), rows):
        term.say(line)
    for s in data:
        term.note(f"{s.key}: {s.about}")


def _tokens(data: list[Any], term: Terminal, layout: str | None) -> None:
    if not data:
        term.note("no tokens")
        return
    rows = [(t.id, f"{t.identity}/{t.connection}", t.use, t.state(), when(t.expires),
             when(t.last_used, never="never"), clip(t.label, 30)) for t in data]
    for line in table(("ID", "WHO", "USE", "STATE", "EXPIRES", "LAST USED", "LABEL"), rows):
        term.say(line)


def _token(data: Any, term: Terminal, layout: str | None) -> None:
    """The token alone on standard output (so it can be captured); what it is for goes to standard error."""
    term.say(data.token)
    rec = data.record
    label = f", label {rec.label!r}" if rec.label else ""
    term.note(f"for {rec.identity}/{rec.connection}, use {rec.use}, expires {when(rec.expires)}{label}")


def _key(data: str, term: Terminal, layout: str | None) -> None:
    term.say(data.strip())


_RENDERERS: dict[str, Renderer] = {
    "status": _status, "config": _config, "handle": _handle,
    "servers": _servers, "configured": _configured, "tools": _tools, "tool": _as_json, "skills": _text,
    "sandboxes": _sandboxes, "backends": _as_json, "exec": _exec, "check": _as_json, "text": _text,
    "identities": _identities, "profiles": _profiles, "settings": _settings, "tokens": _tokens, "token": _token,
    "revocations": _lines, "manifest": _as_json, "key": _key,
}
