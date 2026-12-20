"""Tests for LogBuffer, secret-masked servers.json validation, and new /admin/logs + /admin/servers routes."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from starlette.applications import Starlette

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))

import calllog  # noqa: E402
import rauth  # noqa: E402
import router_auth  # noqa: E402


async def _req(app, method, path, body=None, headers=None, query=""):
    payload = json.dumps(body).encode() if body is not None else b""
    hdrs = [(b"content-type", b"application/json")]
    hdrs += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "path": path, "raw_path": path.encode(), "query_string": query.encode(), "headers": hdrs,
        "client": ("127.0.0.1", 5000), "server": ("127.0.0.1", 10443), "scheme": "http",
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": payload, "more_body": False}
        return {"type": "http.disconnect"}

    out: dict = {"status": None, "body": b""}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await app(scope, receive, send)
    return out["status"], json.loads(out["body"].decode() or "{}")


def test_log_buffer_scrubs_and_filters():
    buf = calllog.LogBuffer(maxlen=5)
    buf.append("connected to 'sandbox'", source="router")
    buf.append("Bearer supersecrettoken12345 failed", source="router")
    buf.append("sandbox.run_command ok", source="call", target="sandbox.run_command", result="ok", ms=25)
    res = buf.query(source="call")
    assert len(res["entries"]) == 1
    assert res["entries"][0]["target"] == "sandbox.run_command"
    errs = buf.query(level="error")
    assert len(errs["entries"]) == 1
    assert "supersecrettoken12345" not in errs["entries"][0]["message"]
    assert [e["source"] for e in buf.query(server="sandbox")["entries"]] == ["router", "call"]
    after = buf.query(after=res["seq"])
    assert after["entries"] == []


def test_admin_logs_and_server_routes_require_admin_and_work(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("owner", grants=["*"])
    read_tok, _ = store.issue("owner", "r", grants=["admin.read"], use="admin")
    write_tok, _ = store.issue("owner", "w", grants=["admin.*"], use="admin")
    mcp_tok, _ = store.issue("owner", "m", grants=["*"], use="mcp")

    buf = calllog.LogBuffer(maxlen=50)
    buf.append("started", source="router")
    servers: dict[str, dict] = {"demo": {"url": "http://127.0.0.1:9000/mcp"}}

    async def save_server(name, entry):
        if "url" not in entry:
            raise ValueError("missing url")
        servers[name] = entry
        return {"name": name, "config": entry, "masked_headers": [], "masked_env": []}

    async def delete_server(name):
        if name not in servers:
            raise KeyError(f"unknown server '{name}'")
        del servers[name]
        return {"deleted": name}

    async def server_action(name, action):
        if name not in servers:
            raise KeyError(f"unknown server '{name}'")
        return {"server": name, "action": action, "ok": True, "message": f"{action} {name}"}

    app = Starlette(routes=router_auth.make_admin_routes(
        store,
        auth_mode_fn=lambda: "required",
        load_config_fn=lambda: servers,
        logs_fn=lambda **kw: buf.query(**kw),
        server_config_fn=lambda n: {"name": n, "config": servers[n], "masked_headers": [], "masked_env": []},
        save_server_fn=save_server,
        delete_server_fn=delete_server,
        server_action_fn=server_action,
        server_log_fn=lambda n, lines: {"server": n, "exists": False, "lines": [], "truncated": False},
    ))

    # mcp token rejected on /admin/logs
    s, _ = asyncio.run(_req(app, "GET", "/admin/logs", headers={"Authorization": f"Bearer {mcp_tok}"}))
    assert s == 403

    # read token can read logs & config, cannot mutate servers
    s, data = asyncio.run(_req(app, "GET", "/admin/logs", headers={"Authorization": f"Bearer {read_tok}"}))
    assert s == 200 and len(data["entries"]) == 1
    s, _ = asyncio.run(_req(app, "PUT", "/admin/servers/new", {"config": {"url": "http://127.0.0.1:9100/mcp"}},
                                headers={"Authorization": f"Bearer {read_tok}"}))
    assert s == 403

    # write token can save, action, and delete
    s, data = asyncio.run(_req(app, "PUT", "/admin/servers/new", {"config": {"url": "http://127.0.0.1:9100/mcp"}},
                                   headers={"Authorization": f"Bearer {write_tok}"}))
    assert s == 200 and "new" in servers
    s, data = asyncio.run(_req(app, "POST", "/admin/servers/new/action", {"action": "probe"},
                                   headers={"Authorization": f"Bearer {write_tok}"}))
    assert s == 200 and data["ok"] is True
    s, _ = asyncio.run(_req(app, "DELETE", "/admin/servers/new", headers={"Authorization": f"Bearer {write_tok}"}))
    assert s == 200 and "new" not in servers
