"""What the browser may ask for, and how an answer becomes JSON.

The web view is one RPC endpoint over the controllers. `ALLOWED` lists every controller method a page may call (the same
set the command line reaches) and nothing else: no private helper, no attribute, no other object. A request names the
operation as "area.method" and passes its arguments as a JSON object; a name the method does not take is refused here, so
a typo is a clear error instead of a silent no-op.
"""
from __future__ import annotations

import inspect
from typing import Any

from ...controllers import Controllers, Result
from ...errors import UsageError
from ...models.types import to_jsonable

ALLOWED: dict[str, frozenset[str]] = {
    "config": frozenset({"show", "login", "logout", "use"}),
    "router": frozenset({"status", "servers", "tools", "tool", "skills", "restart", "call"}),
    "sandboxes": frozenset({"list", "show", "create", "start", "stop", "destroy", "extend", "update", "backends",
                            "images", "pull_image", "remove_image", "set_defaults", "show_defaults"}),
    "commands": frozenset({"run", "check", "shell_info", "reset_session"}),
    "files": frozenset({"read", "write", "append", "edit", "ls", "tree", "find", "grep", "stat", "mkdir", "move",
                        "copy", "delete", "transfer"}),
    "admin": frozenset({"identities", "set_identity", "remove_identity", "set_connection", "profiles", "set_profile",
                        "tokens", "issue_token", "revoke_token", "revocations", "settings", "set_settings", "servers",
                        "server_config", "set_server", "remove_server", "server_action", "server_log", "logs",
                        "manifest", "public_key", "tree", "catalog", "groups", "set_group"}),
}

# Operations the server answers itself because they need state it keeps (the chat handle of each profile).
SERVER_OPS = frozenset({"router.open_handle", "web.forget_handle"})


def is_known(op: str) -> bool:
    area, _, method = op.partition(".")
    return method in ALLOWED.get(area, frozenset()) or op in SERVER_OPS


def run_operation(ctl: Controllers, op: str, args: Any) -> Result:
    """Call one allowed controller method with the arguments the page sent."""
    if not isinstance(op, str):
        raise UsageError("the operation must be a string such as sandboxes.list")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise UsageError("the arguments must be a JSON object")
    area, _, method = op.partition(".")
    if method not in ALLOWED.get(area, frozenset()):
        raise UsageError(f"unknown operation {op!r}")
    fn = getattr(getattr(ctl, area), method)
    accepted = inspect.signature(fn).parameters
    unknown = sorted(set(args) - set(accepted))
    if unknown:
        raise UsageError(f"{op} does not take: {', '.join(unknown)}", hint="takes: " + ", ".join(accepted))
    try:
        inspect.signature(fn).bind(**args)
    except TypeError as e:  # a required argument is missing
        raise UsageError(f"{op}: {e}", hint="takes: " + ", ".join(accepted)) from None
    return fn(**args)


def result_json(result: Result) -> dict[str, Any]:
    """A Result as the page sees it. Tokens carry their state (active, expired, revoked), which the dataclass computes."""
    data: Any
    if result.kind == "tokens":
        data = [{**to_jsonable(r), "state": r.state()} for r in result.data]
    elif result.kind == "tree":
        data = [{**to_jsonable(i), "connections": [
            {**to_jsonable(c), "tokens": [{**to_jsonable(t), "state": t.state()} for t in c.tokens]}
            for c in i.connections]} for i in result.data]
    elif result.kind == "token" and result.data is not None:
        data = {"token": result.data.token, "record": {**to_jsonable(result.data.record),
                                                       "state": result.data.record.state()}}
    else:
        data = to_jsonable(result.data)
    return {"ok": result.ok, "kind": result.kind, "data": data, "message": result.message, "hint": result.hint,
            "exit_code": result.exit_code, "notes": list(result.notes)}
