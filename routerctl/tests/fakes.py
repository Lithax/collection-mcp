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
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PROTOCOL = "2025-06-18"
PEM = "-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA\n-----END PUBLIC KEY-----\n"
MAX_TTL = 365 * 86400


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
        self.images: list[dict[str, Any]] = [{"ref": "python:3.12-slim", "size_mb": 130}]
        self.defaults: dict[str, dict[str, Any]] = {}  # chat handle -> what set_defaults stored
        self.shell_resets: list[dict[str, Any]] = []
        self.identities: dict[str, Any] = {"alice": {"grants": ["*"], "accounts": ["github:alice"], "disabled": False,
                                                     "connections": {"claude": {"grants": [], "profile": None,
                                                                                "disabled": False}}}}
        self.profiles: dict[str, Any] = {"lean": {"expose": ["call"], "exposable": ["sandbox.*"], "alias": {}}}
        self.token_records: dict[str, dict[str, Any]] = {}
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
                return self._value({"name": args["tool"], "description": "a tool", "inputSchema": {"type": "object"}})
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
        if tool == "write_file":
            key = (box, str(a["path"]))
            if key in self.files and not a.get("overwrite"):
                return self._error(f"{a['path']} exists; pass overwrite=true")
            self.files[key] = str(a.get("content", ""))
            return text(f"wrote {len(self.files[key])} bytes to {a['path']}")
        if tool == "append_file":
            key = (box, str(a["path"]))
            self.files[key] = self.files.get(key, "") + str(a.get("content", ""))
            return text(f"appended to {a['path']}")
        if tool == "read_file":
            key = (box, str(a["path"]))
            return text(self.files[key]) if key in self.files else self._error(f"no such file: {a['path']}")
        if tool == "list_directory":
            names = sorted(p for (b, p) in self.files if b == box)
            return text("\n".join(f"[F] {n}" for n in names) or "(empty)")
        if tool == "delete_path":
            return text(f"deleted {a['path']}") if self.files.pop((box, str(a["path"])), None) is not None \
                else self._error(f"no such path: {a['path']}")
        return self._error(f"unknown or denied tool '{tool}'")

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
        elif kind == "revocations" and method == "GET":
            status, payload = 200, {"revoked": sorted(j for j, t in self.token_records.items() if t.get("revoked"))}
        elif kind == "servers" and method == "GET":
            if len(parts) == 2:
                status, payload = 200, {"servers": {
                    "sandbox": {"transport": "http", "description": "Sandboxes", "disabled": False, "notices": False,
                                "skills": True},
                    "files": {"transport": "stdio", "description": "", "disabled": True, "notices": False,
                              "skills": False}}}
            elif len(parts) == 4 and parts[3] == "manifest":
                if parts[2] == "sandbox":
                    status, payload = 200, {"server": "sandbox", "manifest": {"name": "sandbox"}}
                elif parts[2] == "files":
                    status, payload = 200, {"server": "files", "manifest": None, "note": "stdio server has no manifest URL"}
                else:
                    status, payload = 404, {"error": f"unknown server '{parts[2]}'"}
        if payload is None:
            return self._plain(h, 404, "Not Found")  # no such route: Starlette's own plain-text 404
        self._json(h, status, payload)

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
            conn = ident["connections"].setdefault(parts[4], {"grants": [], "profile": None, "disabled": False})
            for key in ("grants", "profile", "disabled"):
                if body.get(key) is not None:
                    conn[key] = body[key]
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
            return 200, {"profile": parts[2], **item}
        return 404, None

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
            ttl = int(body.get("ttl", 30 * 86400))
            if ttl > MAX_TTL:
                return 400, {"error": f"ttl exceeds the maximum of {MAX_TTL // 86400} days"}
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
