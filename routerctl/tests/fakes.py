"""A fake router for tests: MCP over streamable HTTP plus the admin REST API, all in memory, on 127.0.0.1.

It is deliberately small but speaks the real wire formats the models depend on:
  * POST /mcp with JSON-RPC (initialize, notifications, tools/call), a session id, Bearer auth, JSON or SSE replies;
  * a real elicitation round trip (the server asks mid-call, the client answers in a second POST);
  * the router's own tools (open, list_servers, describe, call, read_skill, restart_server) and a pretend sandbox
    server behind `call`, answering in the same text layouts as the real one;
  * /admin/* with the same status codes, wrappers and error bodies as router_auth.make_admin_routes.
Nothing here ever talks to a real router.
"""
from __future__ import annotations

import json
import queue
import socketserver
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PROTOCOL = "2025-06-18"
PEM = "-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA\n-----END PUBLIC KEY-----\n"
MAX_TTL = 365 * 86400
# What the router lets an admin token change (router/rauth.py EDITABLE): key, unit, minimum, maximum, default, restart, about.
SETTING_SPECS: list[tuple[str, str, int, int, int | None, bool, str]] = [
    ("max_ttl_days", "days", 1, 3650, 365, False, "the longest expiry a token may have"),
    ("default_ttl_days", "days", 1, 3650, 30, False, "the expiry a new token gets when none is asked for"),
    ("oauth_access_ttl_seconds", "seconds", 60, 366 * 86400, None, True, "how long a sign-in access token works"),
    ("oauth_grant_days", "days", 1, 3650, None, True, "how long an app stays signed in through refresh"),
    ("oauth_registration_days", "days", 1, 3650, None, True, "how long a client registration is kept"),
]


def _sandbox(name: str, state: str = "running", **extra: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"name": name, "backend": "docker", "image": "python:3.12-slim", "state": state,
                         "owner": "local", "cpus": 1.0, "memory_mb": 1024, "disk_mb": 2000, "pids": 512,
                         "network": "none", "ports": [], "workdir": "/workspace",
                         "mounts": [{"name": "proj", "guest": "/workspace/proj", "mode": "rw"}], "profile": None,
                         "env_names": [], "expires_in_seconds": None, "runtime_state": state}
    d.update(extra)
    return d


class _Out:
    """Writes one reply either as plain JSON or as an SSE stream (opened on demand, e.g. for an elicitation)."""

    def __init__(self, handler: BaseHTTPRequestHandler, force_sse: bool):
        self.h, self.force, self.streaming = handler, force_sse, False

    def open_stream(self) -> None:
        if not self.streaming:
            self.h.send_response(200)
            self.h.send_header("Content-Type", "text/event-stream")
            self.h.send_header("Cache-Control", "no-cache")
            self.h.end_headers()
            self.streaming = True

    def comment(self, text: str) -> None:
        self.h.wfile.write(f": {text}\n\n".encode())
        self.h.wfile.flush()

    def event(self, obj: dict[str, Any]) -> None:
        self.h.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
        self.h.wfile.flush()

    def final(self, obj: dict[str, Any]) -> None:
        if self.streaming or self.force:
            self.open_stream()
            self.comment("keepalive")
            self.event({"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}})
            self.event(obj)
        else:
            body = json.dumps(obj).encode()
            self.h.send_response(200)
            self.h.send_header("Content-Type", "application/json")
            self.h.send_header("Content-Length", str(len(body)))
            self.h.end_headers()
            self.h.wfile.write(body)


class FakeRouter:
    def __init__(self, *, token: str = "mcpr_user", admin_token: str = "mcpr_admin", sse: bool = False):
        self.token, self.admin_token, self.sse = token, admin_token, sse
        self.requests: list[tuple[str, str]] = []  # (HTTP method, path) in arrival order
        self.calls: list[dict[str, Any]] = []  # every tools/call: {"tool", "arguments"}
        self.inner: list[dict[str, Any]] = []  # every tool reached through `call`: {"tool", "arguments", "handle", "server"}
        self.handles: set[str] = set()
        self.sessions: set[str] = set()
        self.sandboxes: dict[str, dict[str, Any]] = {"work": _sandbox("work"), "old": _sandbox("old", "stopped")}
        self.files: dict[tuple[str, str], str] = {}
        self.dirs: set[tuple[str, str]] = set()  # directories made by mkdir (others exist because a file is below them)
        self.read_budget: int | None = None  # a test sets it to make read_file truncate, as the real server does
        self.images: list[dict[str, Any]] = [{"ref": "python:3.12-slim", "size_mb": 130}]
        self.defaults: dict[str, dict[str, Any]] = {}  # chat handle -> what set_defaults stored
        self.shell_resets: list[dict[str, Any]] = []
        self.identities: dict[str, Any] = {"alice": {"grants": ["*"], "accounts": ["github:alice"], "disabled": False,
                                                     "connections": {"claude": {"profile": None,
                                                                                "disabled": False}}}}
        self.profiles: dict[str, Any] = {"lean": {"expose": ["call"], "exposable": ["sandbox.*"], "alias": {}}}
        self.groups: dict[str, dict[str, Any]] = {}
        self.token_records: dict[str, dict[str, Any]] = {}
        # connections that only signed in (identity -> name -> {first, last}); GET /admin/connections merges them in
        self.seen: dict[str, dict[str, dict[str, int]]] = {
            "alice": {"chatgpt": {"first": 1_900_000_000, "last": 1_900_003_600}}}
        self.connections_route = True  # False: a router that predates GET /admin/connections (plain 404)
        self.catalog: dict[str, dict[str, Any]] = {  # `unread` tools show up once a request says load=1
            "sandbox": {"description": "Sandboxes", "disabled": False, "loaded": True, "error": None, "unread": [],
                        "tools": [{"name": "sandbox_list", "description": "List sandboxes."},
                                  {"name": "run_command", "description": "Run a shell command."}]},
            "files": {"description": "", "disabled": True, "loaded": False, "error": None, "unread": [], "tools": []},
            "demo": {"description": "Demo", "disabled": False, "loaded": False, "error": None, "tools": [],
                     "unread": [{"name": "add", "description": "Add numbers."}]},
        }
        self.catalog_queries: list[str] = []  # the query string of every GET /admin/catalog
        self.settings_set: dict[str, int] = {}  # what PUT /admin/settings stored (the rest is the default)
        self.server_configs: dict[str, dict[str, Any]] = {
            "sandbox": {
                "url": "http://127.0.0.1:9001/mcp",
                "description": "Sandboxes",
                "sessions": "shared",
                "skills": True,
                "headers": {"Authorization": "Bearer secret-token"},
            },
            "broken": {
                "path": "/home/user/mcp/broken",
                "entry": "server.py",
                "url": "http://127.0.0.1:9010/mcp",
                "description": "Managed demo server with a startup issue",
                "deny_tools": ["delete_*"],
            },
            "files": {
                "command": "npx",
                "args": ["-y", "@example/files"],
                "disabled": True,
            },
        }
        self.server_runtime: dict[str, dict[str, Any]] = {
            "sandbox": {
                "connected": True,
                "session_count": 1,
                "sessions": [{"identity": "owner", "connection": "claude", "chat_scoped": False, "idle_seconds": 12, "active": 0}],
                "catalog_loaded": True,
                "tool_count": 18,
                "last_ok_at": int(time.time()) - 45,
                "last_latency_ms": 42,
            },
            "broken": {
                "connected": False,
                "session_count": 0,
                "sessions": [],
                "catalog_loaded": False,
                "tool_count": None,
                "managed_status": "not started: exited with code 1 before listening",
                "last_error": "ConnectionRefusedError: port 9010 refused connection",
                "last_error_at": int(time.time()) - 120,
            },
        }
        self.log_entries: list[dict[str, Any]] = [
            {"seq": 1, "ts": "2026-12-20T12:00:00Z", "source": "router", "level": "info", "message": "connected to 'sandbox'"},
            {"seq": 2, "ts": "2026-12-20T12:00:04Z", "source": "call", "level": "info", "target": "sandbox.sandbox_list", "chat": "owner/claude", "args": "-", "result": "ok", "ms": 42, "message": "2026-12-20T12:00:04Z | owner/claude | sandbox.sandbox_list | - | ok | 42ms"},
            {"seq": 3, "ts": "2026-12-20T12:00:09Z", "source": "call", "level": "warn", "target": "sandbox.run_command", "chat": "owner/claude", "args": "command=\"ls /nope\"", "result": "exit 2", "ms": 19, "message": "2026-12-20T12:00:09Z | owner/claude | sandbox.run_command | command=\"ls /nope\" | exit 2 | 19ms"},
            {"seq": 4, "ts": "2026-12-20T12:00:15Z", "source": "router", "level": "error", "message": "'broken' not started: exited with code 1 before listening (see broken.log)"},
        ]
        self.slow_seconds = 0.0  # a `slow` tool call sleeps this long
        self._pending: dict[int, queue.Queue] = {}
        self._elicit_id = 1000
        self._server: ThreadingHTTPServer | None = None

    # -- lifecycle -------------------------------------------------------------------------------
    def start(self) -> str:
        """Start listening; returns the MCP endpoint URL (http://127.0.0.1:PORT/mcp)."""
        fake = self

        class Handler(BaseHTTPRequestHandler):  # HTTP/1.0: one request per connection, body ends when we close
            def log_message(self, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                fake._route(self, "POST")

            def do_GET(self) -> None:
                fake._route(self, "GET")

            def do_PUT(self) -> None:
                fake._route(self, "PUT")

            def do_DELETE(self) -> None:
                fake._route(self, "DELETE")

        class _Server(ThreadingHTTPServer):
            daemon_threads = True

            def server_bind(self) -> None:  # HTTPServer.server_bind calls socket.getfqdn(), slow without a resolver
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

            def handle_error(self, request: Any, client_address: Any) -> None:  # a client that timed out on purpose
                pass

        self._server = _Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_address[1]}/mcp"

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # -- HTTP plumbing ---------------------------------------------------------------------------
    @staticmethod
    def _bearer(h: BaseHTTPRequestHandler) -> str | None:
        value = h.headers.get("Authorization", "")
        return value[7:] if value.startswith("Bearer ") else None

    @staticmethod
    def _json(h: BaseHTTPRequestHandler, status: int, obj: Any, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(obj).encode()
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            h.send_header(k, v)
        h.end_headers()
        h.wfile.write(body)

    @staticmethod
    def _plain(h: BaseHTTPRequestHandler, status: int, text: str, ctype: str = "text/plain") -> None:
        body = text.encode()
        h.send_response(status)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    @staticmethod
    def _empty(h: BaseHTTPRequestHandler, status: int) -> None:
        h.send_response(status)
        h.send_header("Content-Length", "0")
        h.end_headers()

    def _route(self, h: BaseHTTPRequestHandler, method: str) -> None:
        path = h.path.split("?")[0]
        h.query = h.path.partition("?")[2]  # the handlers that care (the catalog) read it from here
        raw = h.rfile.read(int(h.headers.get("Content-Length") or 0)) if method in ("POST", "PUT") else b""
        self.requests.append((method, path))
        if path == "/mcp":
            if method == "POST":
                return self._mcp(h, raw)
            if method == "DELETE":
                self.sessions.discard(h.headers.get("Mcp-Session-Id", ""))
                return self._empty(h, 200)
            return self._plain(h, 405, "Method Not Allowed")
        if path.startswith("/redirect"):
            h.send_response(302)
            h.send_header("Location", "http://example.invalid/steal")
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        if path.startswith("/admin") or path == "/.well-known/router-public-key":
            return self._admin(h, method, path, raw)
        self._plain(h, 404, "Not Found")

    # -- MCP -------------------------------------------------------------------------------------
    def _mcp(self, h: BaseHTTPRequestHandler, raw: bytes) -> None:
        if self._bearer(h) != self.token:
            return self._json(h, 401, {"error": "unauthorized"})
        msg = json.loads(raw)
        method, mid = msg.get("method"), msg.get("id")
        if method is None and mid is not None:  # the client answers our elicitation
            waiting = self._pending.get(mid)
            if waiting is not None:
                waiting.put(msg.get("result") or {})
            return self._empty(h, 202)
        if mid is None:  # a notification
            return self._empty(h, 202)
        if method == "initialize":
            sid = uuid.uuid4().hex
            self.sessions.add(sid)
            result = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "fake-router", "version": "3.0"}}
            return self._json(h, 200, {"jsonrpc": "2.0", "id": mid, "result": result}, {"Mcp-Session-Id": sid})
        if h.headers.get("Mcp-Session-Id") not in self.sessions:
            return self._json(h, 404, {"error": "unknown session"})
        out = _Out(h, self.sse)
        if method != "tools/call":
            return out.final({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no {method}"}})
        params = msg.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        self.calls.append({"tool": name, "arguments": args})
        result = self._router_tool(name, args, out)
        out.final({"jsonrpc": "2.0", "id": mid, "result": result})

    def _elicit(self, out: _Out, message: str) -> dict[str, Any]:
        self._elicit_id += 1
        rid = self._elicit_id
        self._pending[rid] = queue.Queue()
        out.open_stream()
        out.event({"jsonrpc": "2.0", "id": rid, "method": "elicitation/create",
                   "params": {"message": message, "requestedSchema": {"type": "object", "properties": {}}}})
        try:
            return self._pending[rid].get(timeout=5)
        except queue.Empty:
            return {"action": "cancel"}
        finally:
            self._pending.pop(rid, None)

    @staticmethod
    def _text(s: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": s}]}

    @staticmethod
    def _error(s: str) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": s}], "isError": True}

    @staticmethod
    def _value(v: Any) -> dict[str, Any]:
        """What FastMCP sends for a returned dict (as it is) or list/str (wrapped as {"result": ...})."""
        structured = v if isinstance(v, dict) else {"result": v}
        return {"content": [{"type": "text", "text": v if isinstance(v, str) else json.dumps(v)}],
                "structuredContent": structured}

    def _router_tool(self, name: str, args: dict[str, Any], out: _Out) -> dict[str, Any]:
        if name == "open":
            handle = "rh_" + uuid.uuid4().hex[:20]
            self.handles.add(handle)
            return self._value({"handle": handle, "connection": "alice/claude", "note": "Pass handle in calls."})
        if name == "list_servers":
            return self._value([
                {"name": "sandbox", "description": "Disposable Linux sandboxes", "transport": "http", "disabled": False,
                 "connected": True, "sessions": "1", "advertised": ["run_command"], "callable_count": 31},
                {"name": "github", "description": "GitHub", "transport": "http", "disabled": True, "connected": False,
                 "sessions": "0", "advertised": [], "callable_count": 0}])
        if name == "describe":
            if args.get("server") not in ("sandbox", "github"):
                return self._error(f"unknown server '{args.get('server')}'")
            if args.get("tool"):
                schema: dict[str, Any] = {"type": "object"}
                if args["tool"] == "run_command":  # one tool that needs something, so the page can start the arguments from it
                    schema = {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}
                return self._value({"name": args["tool"], "description": "a tool", "inputSchema": schema})
            return self._value({"server": args["server"],
                                "advertised": [{"name": "run_command", "description": "Run a command"}],
                                "callable": [{"name": "sandbox_list", "description": "List sandboxes"}]})
        if name == "read_skill":
            return self._text("# Skill\nbody" if args.get("name") else "router\nsandbox\nsandbox-collab")
        if name == "restart_server":
            return self._text(f"restarted {args.get('server')}")
        if name == "slow":
            time.sleep(self.slow_seconds)
            return self._text("finally")
        if name == "call":
            return self._call(args, out)
        return self._error(f"unknown or denied tool '{name}'")

    def _call(self, args: dict[str, Any], out: _Out) -> dict[str, Any]:
        handle, server = args.get("handle"), args.get("server")
        if handle is not None and handle not in self.handles:
            return self._error("unknown chat handle")
        if server not in (None, "sandbox"):
            return self._error(f"unknown or denied tool '{args.get('tool')}'")
        self.inner.append({"tool": args.get("tool"), "arguments": args.get("arguments") or {}, "handle": handle,
                           "server": server})
        if args.get("tool") in ("set_defaults", "show_defaults"):
            return self._defaults(str(args.get("tool")), handle, args.get("arguments") or {})
        return self._sandbox_tool(str(args.get("tool")), args.get("arguments") or {}, out)

    def _defaults(self, tool: str, handle: str | None, a: dict[str, Any]) -> dict[str, Any]:
        """Like the real server: defaults belong to a chat handle and nothing is stored without one."""
        if handle is None:
            return self._error("set_defaults needs a chat handle: call open() first")
        stored = self.defaults.setdefault(handle, {})
        if tool == "set_defaults":
            for key in ("input", "output"):
                if a.get(key):
                    stored.setdefault(key, {}).update(a[key])
            return self._text("ok " + json.dumps(stored))
        return self._text(json.dumps(stored) if stored else "no defaults set")

    # -- the pretend sandbox server --------------------------------------------------------------
    def _sandbox_tool(self, tool: str, a: dict[str, Any], out: _Out) -> dict[str, Any]:
        text = self._text
        box = a.get("sandbox") or "work"
        if tool == "sandbox_list":
            return text(json.dumps(list(self.sandboxes.values()), indent=2))
        if tool in ("sandbox_info", "sandbox_start", "sandbox_stop", "sandbox_destroy", "sandbox_extend"):
            name = a.get("name") or "work"
            if name not in self.sandboxes:
                return self._error(f"no sandbox named '{name}'")
            if tool == "sandbox_info":
                return text(json.dumps(self.sandboxes[name]))
            if tool == "sandbox_start":
                self.sandboxes[name].update(state="running", runtime_state="running")
                return text(json.dumps(self.sandboxes[name]))
            if tool == "sandbox_stop":
                self.sandboxes[name].update(state="stopped", runtime_state="stopped")
                return text(f"stopped {name}")
            if tool == "sandbox_extend":
                return text(f"{name} extended by {a.get('seconds')}s")
            del self.sandboxes[name]
            return text(f"destroyed {name}")
        if tool == "sandbox_update":
            name = a.get("name") or "work"
            if name not in self.sandboxes:
                return self._error(f"no sandbox named '{name}'")
            changes = {k: a[k] for k in ("cpus", "memory_mb", "pids", "ttl_seconds") if a.get(k) is not None}
            if not changes:
                return self._error("nothing to change: give cpus, memory_mb, pids or ttl_seconds")
            if changes.get("memory_mb", 64) > 4096:
                return self._error("memory_mb must be between 64 and 4096")
            box = self.sandboxes[name]
            if box.get("backend") == "lxc" and any(k in changes for k in ("cpus", "memory_mb", "pids")):
                return self._error("lxc cannot change cpus, memory or pids after a sandbox is created; "
                                   "destroy it and create a new one")
            running = box.get("runtime_state") == "running"
            applied: dict[str, str] = {}
            for key in ("cpus", "memory_mb", "pids"):
                if key in changes:
                    applied[key] = "unchanged" if box.get(key) == changes[key] else ("live" if running else "saved")
                    box[key] = changes[key]
            if "ttl_seconds" in changes:
                box["expires_in_seconds"] = changes["ttl_seconds"] or None
                applied["ttl_seconds"] = "applied"
            reply = {**box, "applied": applied}
            if "saved" in applied.values():
                reply["note"] = "saved: the new limits take effect the next time this sandbox starts"
            return text(json.dumps(reply))
        if tool == "sandbox_create":
            name = a.get("name") or "sbx-1"
            if name in self.sandboxes:
                return self._error(f"sandbox '{name}' already exists")
            if a.get("network") == "outbound":  # network needs a human's approval
                answer = self._elicit(out, "Allow outbound network for this sandbox?")
                if answer.get("action") != "accept":
                    return self._error("denied: the human declined outbound network")
            extra = {k: a[k] for k in ("cpus", "memory_mb", "disk_mb", "pids", "workdir", "profile", "ports")
                     if a.get(k) is not None}
            if a.get("ttl_seconds") is not None:
                extra["expires_in_seconds"] = a["ttl_seconds"]
            if a.get("env"):
                extra["env_names"] = sorted(a["env"])
            if a.get("start") is False:
                extra.update(state="stopped", runtime_state="stopped")
            self.sandboxes[name] = _sandbox(name, network=a.get("network") or "none",
                                            image=a.get("image") or "python:3.12-slim", **extra)
            return text(json.dumps(self.sandboxes[name]))
        if tool == "sandbox_backends":
            return text(json.dumps({
                "backends": [{"backend": "docker", "enabled": True, "available": True, "detail": "docker 27",
                              "networks": ["none", "outbound"], "ports_on": ["outbound"], "caveats": []},
                             {"backend": "qemu", "enabled": False}],
                "defaults": {"backend": "docker", "network": "none", "cpus": 1.0, "memory_mb": 1024, "disk_mb": 2000,
                             "ttl_seconds": None, "workdir": "/workspace"},
                "ceilings": {"max_sandboxes": 5, "max_cpus": 2.0, "max_memory_mb": 4096, "max_disk_mb": 8000,
                             "max_pids": 1024, "max_ttl_seconds": 86400, "network_access": True,
                             "published_ports": True, "host_port_range": [20000, 20100]},
                "profiles": ["small", "build"],
                "requestable_folder_mappings": {"proj": {"guest": "/workspace/proj", "mode": "rw"},
                                                "docs": {"guest": "/workspace/docs", "mode": "ro"}}}))
        if tool == "image_list":
            return text(json.dumps(self.images))
        if tool == "image_pull":
            if not a.get("image"):
                return self._error("say which image")
            if not any(i["ref"] == a["image"] for i in self.images):
                self.images.append({"ref": a["image"], "size_mb": 42})
            return text(f"pulled {a['image']}")
        if tool == "image_remove":
            if any(b["image"] == a.get("image") for b in self.sandboxes.values()):
                return self._error("image is in use by a sandbox")
            self.images = [i for i in self.images if i["ref"] != a.get("image")]
            return text(f"removed {a.get('image')}")
        if tool == "check_command":
            cmd = str(a.get("command", ""))
            action = "block" if cmd.startswith("rm -rf /") else "confirm" if cmd.rstrip().endswith("&") else "allow"
            return text(json.dumps({
                "action": action, "level": {"allow": "safe", "confirm": "risky", "block": "critical"}[action],
                "reasons": [] if action == "allow" else ["pretend rule"],
                "findings": [] if action == "allow" else [{"level": "risky", "rule": "fake", "category": "general",
                                                           "message": "the fake does not like this"}],
                "mode_violations": [], "notes": [], "would": {"allow": "run", "confirm": "ask a human first",
                                                              "block": "refuse"}[action],
                "parsed_commands": cmd.split()[:1]}))
        if tool == "shell_info":
            return text(json.dumps({"target": box, "mode": "normal", "roots": ["/workspace"],
                                    "default_cwd": "/workspace", "network": False,
                                    "limits": {"timeout_seconds": 60, "max_timeout_seconds": 900},
                                    "sessions": {"enabled": True, "max": 3, "open": [
                                        {"name": "default", "cwd": "/workspace", "env_changed": [], "env_unset": [],
                                         "commands": 2}]}}))
        if tool == "reset_shell_session":
            self.shell_resets.append({"sandbox": box, "session": a.get("session")})
            return text(f"reset 1 session(s) in {box}")
        if tool == "run_command":
            if box not in self.sandboxes:
                return self._error(f"no sandbox named '{box}'")
            cmd = str(a.get("command", ""))
            if cmd.rstrip().endswith("&"):  # a background job needs approval
                if self._elicit(out, f"Run in the background? {cmd}").get("action") != "accept":
                    return self._error("blocked: needs human approval, which was declined")
            if cmd.startswith("rm -rf /"):
                return self._error("blocked: catastrophic delete")
            if cmd == "false":
                return text("exit code: 1  (0.01s)\n--- stdout ---\n(no output)")
            if cmd == "fail":
                return text("exit code: 2  (0.02s)\n--- stdout ---\nout line\n--- stderr ---\nerr line")
            if cmd == "sleep":
                return text("TIMED OUT after 1s; the command was killed")
            return text(f"exit code: 0  (0.01s)\n--- stdout ---\nran: {cmd}")
        if tool in ("write_file", "append_file", "read_file", "list_directory", "delete_path", "file_info", "create_directory",
                    "move_path", "copy_path", "search_files", "grep", "transfer_files", "edit_file", "directory_tree"):
            return self._file_tool(tool, a, box)
        return self._error(f"unknown or denied tool '{tool}'")

    # -- files: a small file system that answers in the real server's text formats ---------------------
    MTIME = "2026-12-20 10:00:00Z"

    @staticmethod
    def _abs(path: Any) -> str:
        """A path as the server resolves it: relative paths start at /workspace; . and .. are folded."""
        raw = str(path or ".")
        parts: list[str] = []
        for seg in (raw if raw.startswith("/") else "/workspace/" + raw).split("/"):
            if seg in ("", "."):
                continue
            if seg == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(seg)
        return "/" + "/".join(parts)

    @staticmethod
    def _size(n: int) -> str:
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return "%d B" % n if unit == "B" else "%.1f %s" % (n, unit)
            n //= 1024
        return "%d B" % n

    def _file_key(self, box: str, path: Any) -> tuple[str, str] | None:
        want = self._abs(path)
        return next((k for k in self.files if k[0] == box and self._abs(k[1]) == want), None)

    def _below(self, box: str, path: Any) -> list[tuple[str, str]]:
        prefix = self._abs(path).rstrip("/") + "/"
        return [k for k in self.files if k[0] == box and self._abs(k[1]).startswith(prefix)]

    def _is_dir(self, box: str, path: Any) -> bool:
        want = self._abs(path)
        return want == "/workspace" or (box, want) in self.dirs or bool(self._below(box, path)) or any(
            b == box and d.startswith(want.rstrip("/") + "/") for b, d in self.dirs)

    def _file_tool(self, tool: str, a: dict[str, Any], box: str) -> dict[str, Any]:
        import fnmatch
        import hashlib
        import re
        text, err = self._text, self._error
        path = a.get("path")
        if tool == "write_file":
            if self._is_dir(box, path):
                return err(f"{path} is a directory")
            key = self._file_key(box, path)
            if key is not None and not a.get("overwrite"):
                return err(f"{path} exists; pass overwrite=true")
            key = key or (box, str(path))
            self.files[key] = str(a.get("content", ""))
            return text(f"wrote {len(self.files[key])} bytes to {path}")
        if tool == "append_file":
            key = self._file_key(box, path) or (box, str(path))
            self.files[key] = self.files.get(key, "") + str(a.get("content", ""))
            return text(f"appended to {path}")
        if tool == "read_file":
            key = self._file_key(box, path)
            if key is None:
                return err(f"{path} is a directory" if self._is_dir(box, path) else f"no such file: {path}")
            first = max(int(a.get("start_line") or 1), 1)
            limit = a.get("max_lines")
            kept: list[str] = []
            used, more = 0, None
            for line in self.files[key].splitlines(keepends=True)[first - 1:]:
                if limit is not None and len(kept) >= int(limit):
                    more = "line limit"
                    break
                if self.read_budget is not None and used + len(line) > self.read_budget:
                    more = f"{self.read_budget}-byte limit"
                    break
                kept.append(line)
                used += len(line)
            body = "".join(kept)
            if more:
                body += f"\n\n[truncated at {more}; continue with start_line={first + len(kept)}]"
            return text(body)
        if tool == "list_directory":
            if not self._is_dir(box, path or "."):
                return err("not a directory")
            base = self._abs(path or ".")
            prefix = base.rstrip("/") + "/"
            rows: dict[str, tuple[str, int | None]] = {}
            for key in self._below(box, base):
                head, _, rest = self._abs(key[1])[len(prefix):].partition("/")
                if rest:
                    rows.setdefault(head, ("dir", None))
                else:
                    rows[head] = ("file", len(self.files[key].encode()))
            for b, d in self.dirs:
                if b == box and d.startswith(prefix) and d[len(prefix):]:
                    rows.setdefault(d[len(prefix):].split("/")[0], ("dir", None))
            ordered = sorted(rows.items(), key=lambda kv: (kv[1][0] != "dir", kv[0].lower()))
            lines = [f"{base}  ({len(ordered)} entries)"]
            for name, (kind, size) in ordered:
                line = f"[DIR]  {name}/" if kind == "dir" else f"[FILE] {name}"
                if a.get("details"):
                    line += ("  " + self._size(size)) if size is not None else ""
                    line += "  " + self.MTIME
                lines.append(line)
            return text("\n".join(lines))
        if tool == "edit_file":
            import difflib
            key = self._file_key(box, path)
            if key is None:
                return err(f"{path} is a directory" if self._is_dir(box, path) else f"no such file: {path}")
            before = after = self.files[key]
            for i, ed in enumerate(a.get("edits") or [], 1):
                old, new = str(ed.get("old_text", "")), str(ed.get("new_text", ""))
                if not old:
                    return err(f"edit {i}: old_text must not be empty")
                n = after.count(old)
                if n == 0:
                    return err(f"edit {i}: old_text not found")
                if n > 1 and not ed.get("replace_all"):
                    return err(f"edit {i}: old_text matches {n} places; add context or set replace_all")
                after = after.replace(old, new) if ed.get("replace_all") else after.replace(old, new, 1)
            if after == before:
                return text("no changes (replacement text equals original)")
            diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), "before", "after", n=2))
            if a.get("dry_run"):
                return text("[dry run - nothing written]\n" + diff)
            self.files[key] = after
            return text(diff)
        if tool == "directory_tree":
            if not self._is_dir(box, path or "."):
                return err("not a directory")
            base = self._abs(path or ".")
            depth = max(1, min(int(a.get("max_depth") or 3), 10))
            lines = [base.rstrip("/") + "/"]

            def children(folder: str) -> list[tuple[str, bool]]:
                prefix = folder.rstrip("/") + "/"
                found: dict[str, bool] = {}
                for key in self._below(box, folder):
                    head, _, rest = self._abs(key[1])[len(prefix):].partition("/")
                    found[head] = found.get(head, False) or bool(rest)
                for b, d in self.dirs:
                    if b == box and d.startswith(prefix) and d[len(prefix):]:
                        found[d[len(prefix):].split("/")[0]] = True
                return sorted(found.items(), key=lambda kv: (not kv[1], kv[0].lower()))

            def walk(folder: str, lead: str, level: int) -> None:
                rows = children(folder)
                for i, (name, is_dir) in enumerate(rows):
                    last = i == len(rows) - 1
                    lines.append(f"{lead}{'`-- ' if last else '|-- '}{name}{'/' if is_dir else ''}")
                    if is_dir and level < depth:
                        walk(folder.rstrip("/") + "/" + name, lead + ("    " if last else "|   "), level + 1)

            walk(base, "", 1)
            return text("\n".join(lines))
        if tool == "file_info":
            key = self._file_key(box, path)
            if key is None and not self._is_dir(box, path):
                return err(f"no such path: {path}")
            info: dict[str, Any] = {"path": self._abs(path), "type": "file" if key else "directory",
                                    "size": len(self.files[key].encode()) if key else 4096, "modified": self.MTIME,
                                    "mode": "0o644" if key else "0o755"}
            if a.get("include_hash") and key:
                info["sha256"] = hashlib.sha256(self.files[key].encode()).hexdigest()
            return text(json.dumps(info, indent=2))
        if tool == "create_directory":
            if self._file_key(box, path) is not None:
                return err(f"{path} is a file")
            self.dirs.add((box, self._abs(path)))
            return text(f"created {path}")
        if tool in ("move_path", "copy_path"):
            src, dst, moving = a.get("source"), a.get("destination"), tool == "move_path"
            skey = self._file_key(box, src)
            if skey is not None:
                pairs = [(skey, (box, str(dst)))]
            elif self._is_dir(box, src):
                sbase, dbase = self._abs(src).rstrip("/"), self._abs(dst).rstrip("/")
                self.dirs.add((box, dbase))  # the destination folder exists even if it ends up empty
                if moving:
                    self.dirs.discard((box, sbase))
                pairs = [(k, (box, dbase + self._abs(k[1])[len(sbase):])) for k in self._below(box, src)]
                for b, d in list(self.dirs):
                    if b == box and (d == sbase or d.startswith(sbase + "/")):
                        self.dirs.add((box, dbase + d[len(sbase):]))
                        if moving:
                            self.dirs.discard((b, d))
            else:
                return err(f"no such path: {src}")
            for _, new in pairs:
                if self._file_key(box, new[1]) is not None and not a.get("overwrite"):
                    return err(f"{new[1]} exists; pass overwrite=true")
            for old, new in pairs:
                content = self.files[old]
                if (clash := self._file_key(box, new[1])) is not None:
                    del self.files[clash]
                if moving and old in self.files:
                    del self.files[old]
                self.files[new] = content
            return text(f"{'moved' if moving else 'copied'} {src} to {dst}")
        if tool == "delete_path":
            key = self._file_key(box, path)
            if key is not None:
                del self.files[key]
                return text(f"deleted {path}")
            if not self._is_dir(box, path):
                return err(f"no such path: {path}")
            base = self._abs(path)
            if base == "/workspace":
                return err("refusing to delete the root folder")
            full = bool(self._below(box, path)) or any(b == box and d.startswith(base + "/") for b, d in self.dirs)
            if full and not a.get("recursive"):
                return err(f"{path} is not empty; pass recursive=true")
            for k in self._below(box, path):
                del self.files[k]
            self.dirs = {(b, d) for b, d in self.dirs if not (b == box and (d == base or d.startswith(base + "/")))}
            return text(f"deleted {path}")
        if tool in ("search_files", "grep"):
            prefix = self._abs(a.get("path") or ".").rstrip("/") + "/"
            inside = sorted((self._abs(k[1]), v) for k, v in self.files.items()
                            if k[0] == box and self._abs(k[1]).startswith(prefix))
            cap = int(a["max_results"] if tool == "search_files" and a.get("max_results") else a.get("max_matches") or 0) or None
            if tool == "search_files":
                hits = [full for full, _ in inside if fnmatch.fnmatch(full.rsplit("/", 1)[-1], str(a.get("pattern")))]
            else:
                try:
                    rx = re.compile(str(a.get("pattern")) if a.get("regex") else re.escape(str(a.get("pattern"))),
                                    0 if a.get("case_sensitive") else re.IGNORECASE)
                except re.error as exc:
                    return err(f"bad regular expression: {exc}")
                glob = a.get("file_glob")
                hits = [f"{full}:{n}: {line}" for full, content in inside
                        if not glob or fnmatch.fnmatch(full.rsplit("/", 1)[-1], str(glob))
                        for n, line in enumerate(content.splitlines(), 1) if rx.search(line)]
            body = "\n".join(hits[:cap]) or "no matches"
            if cap and len(hits) > cap:
                body += f"\n[truncated at {cap} results]"
            return text(body)
        # transfer_files
        src_box, dst_box = a.get("source_sandbox") or "work", a.get("destination_sandbox") or "work"
        for name in (src_box, dst_box):
            if name == "host":
                return err("host transfers are not enabled on this server")
            if name not in self.sandboxes:
                return err(f"no sandbox named '{name}'")
        skey = self._file_key(src_box, a.get("source_path"))
        if skey is None:
            return err(f"no such file: {a.get('source_path')}")
        if (clash := self._file_key(dst_box, a.get("destination_path"))) is not None:
            if not a.get("overwrite"):
                return err(f"{a.get('destination_path')} exists; pass overwrite=true")
            del self.files[clash]
        self.files[(dst_box, str(a.get("destination_path")))] = self.files[skey]
        return text(f"transferred {a.get('source_path')} ({src_box}) to {a.get('destination_path')} ({dst_box})")

    # -- admin REST ------------------------------------------------------------------------------
    def _admin(self, h: BaseHTTPRequestHandler, method: str, path: str, raw: bytes) -> None:
        if method == "GET" and path in ("/admin/public-key", "/.well-known/router-public-key"):
            return self._plain(h, 200, PEM, "application/x-pem-file")
        tok = self._bearer(h)
        if not tok:
            return self._json(h, 401, {"error": "unauthorized"})
        if tok != self.admin_token:
            return self._json(h, 403, {"error": "forbidden: requires admin token"})
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            return self._json(h, 400, {"error": "bad JSON"})
        parts = path.strip("/").split("/")  # ["admin", "identities", name, ...]
        kind = parts[1] if len(parts) > 1 else ""
        status, payload = 404, None
        if kind == "identities":
            status, payload = self._admin_identities(method, parts, body)
        elif kind == "profiles":
            status, payload = self._admin_profiles(method, parts, body)
        elif kind == "tokens":
            status, payload = self._admin_tokens(method, parts, body)
        elif kind == "settings":
            status, payload = self._admin_settings(method, parts, body)
        elif kind == "revocations" and method == "GET":
            status, payload = 200, {"revoked": sorted(j for j, t in self.token_records.items() if t.get("revoked"))}
        elif kind == "connections" and method == "GET" and len(parts) == 2 and self.connections_route:
            status, payload = 200, {"connections": self._connections_view()}
        elif kind == "groups":
            status, payload = self._admin_groups(method, parts, body)
        elif kind == "catalog" and method == "GET" and len(parts) == 2:
            self.catalog_queries.append(getattr(h, "query", ""))
            status, payload = 200, {"servers": self._catalog_view("load=1" in getattr(h, "query", ""))}
        elif kind == "logs" and method == "GET" and len(parts) == 2:
            qs = urllib.parse.parse_qs(getattr(h, "query", ""))
            after = int((qs.get("after") or ["0"])[0] or 0)
            src = (qs.get("source") or [""])[0]
            lvl = (qs.get("level") or [""])[0]
            srv = (qs.get("server") or [""])[0].lower()
            q = (qs.get("q") or [""])[0].lower()
            rows = []
            for item in self.log_entries:
                if item["seq"] <= after:
                    continue
                if src and src != "all" and item["source"] != src:
                    continue
                if lvl and lvl != "all" and item["level"] != lvl:
                    continue
                if srv and not (str(item.get("target") or "").lower().startswith(srv + ".") or f"'{srv}'" in item["message"].lower()):
                    continue
                if q and q not in " ".join(str(v) for v in item.values()).lower():
                    continue
                rows.append(item)
            latest = self.log_entries[-1]["seq"] if self.log_entries else 0
            status, payload = 200, {"entries": rows, "seq": latest, "total": len(self.log_entries)}
        elif kind == "servers":
            if method == "GET" and len(parts) == 2:
                out = {}
                for name, cfg in sorted(self.server_configs.items()):
                    rt = self.server_runtime.get(name, {})
                    managed = "path" in cfg
                    out[name] = {
                        "transport": str(cfg.get("transport") or "http") if "url" in cfg else "stdio",
                        "description": cfg.get("description", ""),
                        "disabled": bool(cfg.get("disabled")),
                        "notices": bool(cfg.get("notices")),
                        "skills": bool(cfg.get("skills")),
                        "connected": bool(rt.get("connected", False)),
                        "session_count": int(rt.get("session_count", 0)),
                        "sessions": list(rt.get("sessions", [])),
                        "sessions_mode": str(cfg.get("sessions") or "auto") if "url" in cfg else "stdio",
                        "catalog_loaded": bool(rt.get("catalog_loaded", False)),
                        "tool_count": rt.get("tool_count"),
                        "managed": managed,
                        "managed_status": rt.get("managed_status"),
                        "autostart": bool(cfg.get("autostart")),
                        "endpoint": cfg.get("url") or cfg.get("path") or cfg.get("command") or "",
                        "allow_tools": cfg.get("allow_tools"),
                        "deny_tools": cfg.get("deny_tools", []),
                        "last_error": rt.get("last_error"),
                        "last_error_at": rt.get("last_error_at"),
                        "last_ok_at": rt.get("last_ok_at"),
                        "last_latency_ms": rt.get("last_latency_ms"),
                    }
                status, payload = 200, {"servers": out}
            elif method == "GET" and len(parts) == 4 and parts[3] == "manifest":
                if parts[2] == "sandbox":
                    status, payload = 200, {"server": "sandbox", "manifest": {"name": "sandbox"}}
                elif parts[2] == "files":
                    status, payload = 200, {"server": "files", "manifest": None, "note": "stdio server has no manifest URL"}
                else:
                    status, payload = 404, {"error": f"unknown server '{parts[2]}'"}
            elif method == "GET" and len(parts) == 4 and parts[3] == "config":
                cfg = self.server_configs.get(parts[2])
                if cfg is None:
                    status, payload = 404, {"error": f"unknown server '{parts[2]}'"}
                else:
                    masked = dict(cfg)
                    masked_headers = []
                    if isinstance(cfg.get("headers"), dict):
                        masked["headers"] = {}
                        for hk, hv in cfg["headers"].items():
                            if "auth" in hk.lower() or "token" in hk.lower():
                                masked["headers"][hk] = "••••••"
                                masked_headers.append(hk)
                            else:
                                masked["headers"][hk] = hv
                    status, payload = 200, {"name": parts[2], "config": masked, "masked_headers": masked_headers, "masked_env": []}
            elif method == "PUT" and len(parts) == 3:
                entry = body.get("config") if isinstance(body.get("config"), dict) else body
                if not isinstance(entry, dict) or not (entry.get("url") or entry.get("command") or entry.get("path")):
                    status, payload = 400, {"error": "configure either a URL, command, or path"}
                else:
                    self.server_configs[parts[2]] = dict(entry)
                    status, payload = 200, {"name": parts[2], "config": dict(entry), "masked_headers": [], "masked_env": []}
            elif method == "DELETE" and len(parts) == 3:
                if self.server_configs.pop(parts[2], None) is None:
                    status, payload = 404, {"error": f"unknown server '{parts[2]}'"}
                else:
                    self.server_runtime.pop(parts[2], None)
                    status, payload = 200, {"deleted": parts[2]}
            elif method == "POST" and len(parts) == 4 and parts[3] == "action":
                cfg = self.server_configs.get(parts[2])
                act = str(body.get("action") or "")
                if cfg is None:
                    status, payload = 404, {"error": f"unknown server '{parts[2]}'"}
                elif act == "probe":
                    if parts[2] == "broken":
                        status, payload = 200, {"server": parts[2], "action": act, "ok": False, "message": "'broken' failed to respond", "error": "ConnectionRefusedError: port 9010", "latency_ms": 15}
                    else:
                        status, payload = 200, {"server": parts[2], "action": act, "ok": True, "message": f"'{parts[2]}' responded with 18 tool(s) in 33ms", "tool_count": 18, "latency_ms": 33}
                elif act == "disable":
                    cfg["disabled"] = True
                    status, payload = 200, {"server": parts[2], "action": act, "ok": True, "message": f"Disabled '{parts[2]}'"}
                elif act == "enable":
                    cfg.pop("disabled", None)
                    status, payload = 200, {"server": parts[2], "action": act, "ok": True, "message": f"Enabled '{parts[2]}'"}
                elif act in ("restart", "stop"):
                    status, payload = 200, {"server": parts[2], "action": act, "ok": True, "message": f"{act.title()}ed '{parts[2]}'"}
                else:
                    status, payload = 400, {"error": f"unknown action '{act}'"}
            elif method == "GET" and len(parts) == 4 and parts[3] == "log":
                if parts[2] not in self.server_configs:
                    status, payload = 404, {"error": f"unknown server '{parts[2]}'"}
                elif parts[2] == "broken":
                    status, payload = 200, {"server": "broken", "exists": True, "lines": ["starting server.py", "Traceback: ModuleNotFoundError: No module named 'missing_dep'"], "truncated": False}
                else:
                    status, payload = 200, {"server": parts[2], "exists": False, "lines": [], "truncated": False}
        if payload is None:
            return self._plain(h, 404, "Not Found")  # no such route: Starlette's own plain-text 404
        self._json(h, status, payload)

    def _connections_view(self) -> dict[str, Any]:
        """Like AuthStore.connections(): stored connections plus the ones only seen, with first/last seen."""
        out: dict[str, Any] = {}
        for ident, item in sorted(self.identities.items()):
            conns: dict[str, Any] = {}
            for name, c in item.get("connections", {}).items():
                conns[name] = {"stored": True, "grants": c.get("grants"), "profile": c.get("profile"),
                               "disabled": bool(c.get("disabled")), "group": c.get("group"), "icon": c.get("icon")}
            for name in self.seen.get(ident, {}):
                conns.setdefault(name, {"stored": False, "grants": None, "profile": None, "disabled": False,
                                        "group": None, "icon": None})
            for name, c in conns.items():
                s = self.seen.get(ident, {}).get(name, {})
                c["first_seen"], c["last_seen"] = s.get("first"), s.get("last")
            out[ident] = dict(sorted(conns.items()))
        return out

    def _catalog_view(self, load: bool) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, item in sorted(self.catalog.items()):
            if load and not item["disabled"] and not item["loaded"]:
                item["loaded"], item["tools"] = True, list(item["unread"])
            out[name] = {k: v for k, v in item.items() if k != "unread"}
        return out

    def _admin_identities(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, Any]:
        if len(parts) == 2 and method == "GET":
            return 200, {"identities": self.identities}
        if len(parts) == 3 and method == "PUT":
            name = parts[2]
            if not name.replace("-", "").replace("_", "").isalnum():
                return 400, {"error": f"bad identity name {name!r}"}
            item = self.identities.setdefault(name, {"grants": [], "accounts": [], "disabled": False, "connections": {}})
            for key in ("grants", "accounts", "disabled"):
                if body.get(key) is not None:
                    item[key] = body[key]
            if "icon" in body:
                if body["icon"]:
                    item["icon"] = body["icon"]
                else:
                    item.pop("icon", None)
            return 200, {"identity": name, **item}
        if len(parts) == 3 and method == "DELETE":
            if self.identities.pop(parts[2], None) is None:
                return 404, {"error": f"unknown identity '{parts[2]}'"}
            return 200, {"deleted": parts[2]}
        if len(parts) == 5 and parts[3] == "connections" and method == "PUT":
            ident = self.identities.get(parts[2])
            if ident is None:
                return 400, {"error": f"unknown identity '{parts[2]}'"}
            if body.get("profile") and body["profile"] not in self.profiles:
                return 400, {"error": f"unknown profile '{body['profile']}'"}
            conn = ident["connections"].setdefault(parts[4], {"profile": None, "disabled": False})  # no grants key: no narrowing
            for key in ("grants", "profile", "disabled"):
                if body.get(key) is not None:
                    conn[key] = body[key]
            for key in ("group", "icon"):
                if key in body:
                    if body[key]:
                        conn[key] = body[key]
                    else:
                        conn.pop(key, None)
            return 200, {"identity": parts[2], "connection": parts[4], **conn}
        return 404, None

    def _admin_profiles(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, Any]:
        if len(parts) == 2 and method == "GET":
            return 200, {"profiles": self.profiles}
        if len(parts) == 3 and method == "PUT":
            if "call" in (body.get("alias") or {}):
                return 400, {"error": f"profile '{parts[2]}' alias 'call' collides with a router meta-tool"}
            item = self.profiles.setdefault(parts[2], {"expose": [], "exposable": [], "alias": {}})
            for key in ("expose", "exposable", "alias", "auto_expose", "alias_expose"):
                if body.get(key) is not None:
                    item[key] = body[key]
            if "icon" in body:
                if body["icon"]:
                    item["icon"] = body["icon"]
                else:
                    item.pop("icon", None)
            return 200, {"profile": parts[2], **item}
        return 404, None

    def _admin_groups(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, Any]:
        if len(parts) == 2 and method == "GET":
            return 200, {"groups": self.groups}
        if len(parts) == 3 and method == "PUT":
            name = urllib.parse.unquote(parts[2]).strip()
            if not name or name.lower() == "none":
                return 400, {"error": "invalid group name"}
            item = dict(self.groups.get(name) or {})
            if "icon" in body:
                if body["icon"]:
                    item["icon"] = body["icon"]
                else:
                    item.pop("icon", None)
            if item:
                self.groups[name] = item
            else:
                self.groups.pop(name, None)
            return 200, {"group": name, **item}
        return 404, None

    def setting(self, key: str) -> int:
        spec = next(s for s in SETTING_SPECS if s[0] == key)
        return self.settings_set.get(key, spec[4])  # type: ignore[return-value]

    def _settings_view(self) -> list[dict[str, Any]]:
        return [{"key": k, "value": self.settings_set.get(k, d), "default": d, "explicit": k in self.settings_set,
                 "unit": unit, "minimum": lo, "maximum": hi, "restart": restart, "about": about}
                for k, unit, lo, hi, d, restart, about in SETTING_SPECS]

    def _admin_settings(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, Any]:
        if len(parts) != 2 or method not in ("GET", "PUT"):
            return 404, None
        if method == "GET":
            return 200, {"settings": self._settings_view()}
        changes = body.get("settings")
        if not isinstance(changes, dict):
            return 400, {"error": 'send {"settings": {"max_ttl_days": 90}}'}
        if not changes:
            return 400, {"error": "give at least one setting to change"}
        specs = {s[0]: s for s in SETTING_SPECS}
        for key, value in changes.items():
            if key not in specs:
                return 400, {"error": f"unknown setting '{key}'; the editable ones are: {', '.join(specs)}"}
            if value is None:
                continue
            _, unit, lo, hi, _d, _r, _a = specs[key]
            if isinstance(value, bool) or not isinstance(value, int):
                return 400, {"error": f"{key} must be a whole number of {unit}"}
            if not lo <= value <= hi:
                return 400, {"error": f"{key} must be between {lo} and {hi} {unit}"}
        staged, restart = dict(self.settings_set), []
        for key, value in changes.items():
            if value is None:
                if staged.pop(key, None) is not None and specs[key][5]:
                    restart.append(key)
            elif staged.get(key) != value:
                staged[key] = value
                if specs[key][5]:
                    restart.append(key)
        longest = staged.get("max_ttl_days", 365)
        normal = staged.get("default_ttl_days", 30)
        if normal > longest:
            return 400, {"error": f"default_ttl_days ({normal}) cannot be above max_ttl_days ({longest}): "
                                  "change both in one call"}
        self.settings_set = staged
        return 200, {"settings": self._settings_view(), "restart_needed": restart}

    def _admin_tokens(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, Any]:
        if len(parts) == 2 and method == "GET":
            return 200, {"tokens": [{"id": j, **t, "last_used": t.get("last_used")}
                                    for j, t in sorted(self.token_records.items())]}
        if len(parts) == 2 and method == "POST":
            for need in ("identity", "connection"):
                if need not in body:
                    return 400, {"error": f"missing field '{need}'"}
            if body["identity"] not in self.identities:
                return 400, {"error": f"unknown identity '{body['identity']}'"}
            ttl = int(body["ttl"]) if "ttl" in body else min(self.setting("default_ttl_days"), self.setting("max_ttl_days")) * 86400
            longest = self.setting("max_ttl_days") * 86400
            if ttl > longest:
                return 400, {"error": f"a token needs an expiry between 1 second and {longest // 86400} days"}
            if body.get("use", "mcp") not in ("mcp", "admin", "events", "notice"):
                return 400, {"error": f"unknown use {body['use']!r}"}
            jti = uuid.uuid4().hex[:12]
            record = {"identity": body["identity"], "connection": body["connection"], "use": body.get("use", "mcp"),
                      "label": body.get("label", ""), "created": int(time.time()), "expires": int(time.time()) + ttl,
                      "grants": body.get("grants"), "revoked": False}
            self.token_records[jti] = record
            return 201, {"token": f"mcpr_issued_{jti}", "record": {"id": jti, **record}}
        if len(parts) == 4 and parts[3] == "revoke" and method == "POST":
            if parts[2] not in self.token_records:
                return 404, {"error": f"unknown token '{parts[2]}'"}
            self.token_records[parts[2]]["revoked"] = True
            return 200, {"revoked": parts[2]}
        return 404, None
