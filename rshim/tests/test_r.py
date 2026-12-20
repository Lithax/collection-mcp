"""Unit tests for rshim/r against a local fake MCP HTTP server (stdlib only).

Run from rshim/:
    PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v
"""
import base64
import http.server
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib

SCRIPT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "r"))


def make_png(w=3, h=2):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def make_gif(w=5, h=4):
    return b"GIF89a" + struct.pack("<HH", w, h) + b"\x00\x00\x00;"


def make_jpeg(w=7, h=6):
    sof0 = b"\xff\xc0" + struct.pack(">H", 11) + b"\x08" + struct.pack(">HH", h, w) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + b"\xff\xe0\x00\x04xx" + sof0 + b"\xff\xd9"


def make_webp_vp8x(w=9, h=8):
    payload = b"\x00" * 4 + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    riff_body = b"WEBP" + b"VP8X" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


class FakeRouter:
    def __init__(self):
        self.mode = "json"  # or "sse"
        self.sids = set()
        self.handles = set()
        self.next_id = 0
        self.requests = []
        self.drop_next_sid = False
        self.drop_handle_once = False
        self.redirect_to = None
        self.auth_status = None
        self.open_status = None
        self.no_handles = False
        self.send_ping = False
        self.sleep_sec = 0.0
        self.lock = threading.Lock()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, body, ctype="application/json", headers=None):
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n).decode("utf-8", "replace")
                msg = json.loads(raw) if raw else {}
                with outer.lock:
                    outer.requests.append({
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": msg,
                    })
                if outer.redirect_to:
                    self._send(302, "", headers={"Location": outer.redirect_to})
                    return
                if outer.auth_status:
                    self._send(outer.auth_status, "denied", ctype="text/plain")
                    return
                if outer.sleep_sec and msg.get("method") == "tools/call":
                    time.sleep(outer.sleep_sec)
                method = msg.get("method")
                if method == "notifications/initialized" or ("id" not in msg and "method" in msg):
                    self._send(202, "")
                    return
                if "id" not in msg and ("result" in msg or "error" in msg):
                    self._send(202, "")
                    return
                if method == "initialize":
                    with outer.lock:
                        outer.next_id += 1
                        sid = "sid-%d" % outer.next_id
                        outer.sids.add(sid)
                    resp = {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": {
                            "protocolVersion": "2025-06-18",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "fake-router", "version": "0"},
                        },
                    }
                    self._send_rpc(resp, {"Mcp-Session-Id": sid})
                    return
                sid = self.headers.get("Mcp-Session-Id")
                with outer.lock:
                    if outer.drop_next_sid:
                        outer.drop_next_sid = False
                        outer.sids.discard(sid)
                    valid_sid = sid in outer.sids
                if not valid_sid:
                    self._send(404, "session not found", ctype="text/plain")
                    return
                if method == "tools/call":
                    params = msg.get("params") or {}
                    name = params.get("name")
                    args = params.get("arguments") or {}
                    result = outer.handle_tool(name, args)
                    if result == "__OPEN_500__":
                        self._send(500, "boom", ctype="text/plain")
                        return
                    resp = {"jsonrpc": "2.0", "id": msg["id"], "result": result}
                    self._send_rpc(resp, {"Mcp-Session-Id": sid}, ping=outer.send_ping)
                    outer.send_ping = False
                    return
                self._send_rpc({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "nope"}})

            def _send_rpc(self, resp, headers=None, ping=False):
                if outer.mode == "sse":
                    chunks = [": keepalive\n\n"]
                    if ping:
                        chunks.append("event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}) + "\n\n")
                    chunks.append("event: message\ndata: " + json.dumps(resp) + "\n\n")
                    self._send(200, "".join(chunks), ctype="text/event-stream", headers=headers)
                else:
                    self._send(200, json.dumps(resp), ctype="application/json", headers=headers)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = "http://127.0.0.1:%d/mcp" % self.port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def handle_tool(self, name, args):
        if name == "open":
            if self.open_status == 500:
                return "__OPEN_500__"
            if self.no_handles:
                return {"isError": True, "content": [{"type": "text", "text": "unknown tool open"}]}
            with self.lock:
                self.next_id += 1
                h = "rh_test_%d" % self.next_id
                self.handles.add(h)
            return {"content": [{"type": "text", "text": json.dumps({"handle": h})}]}
        if name == "list_servers":
            rows = [{"name": "demo", "description": "Demo server. Extra text.", "disabled": False, "connected": True,
                     "summary": "advertised: add, shout"}]
            return {"content": [{"type": "text", "text": json.dumps(rows)}]}
        if name == "describe":
            if args.get("tool") == "edit":
                d = {
                    "server": "demo",
                    "name": "edit",
                    "description": "Edit a file.",
                    "inputSchema": {
                        "$defs": {"Op": {"type": "object", "properties": {"old": {"type": "string"}, "all": {"type": "boolean", "default": False}}, "required": ["old"]}},
                        "properties": {
                            "path": {"type": "string", "description": "target path"},
                            "ops": {"type": "array", "items": {"$ref": "#/$defs/Op"}, "description": "ops list"},
                            "limit": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None},
                        },
                        "required": ["path", "ops"],
                    },
                }
                return {"content": [{"type": "text", "text": json.dumps(d)}]}
            d = {
                "server": "demo",
                "advertised": [{"name": "add", "description": "Add two ints."}],
                "callable": [{"name": "nap", "description": "Sleep."}],
                "aliases": {"hi": "demo.shout"},
            }
            return {"content": [{"type": "text", "text": json.dumps(d)}]}
        if name == "read_skill":
            return {"content": [{"type": "text", "text": "skill:%s:%s" % (args.get("name", ""), args.get("file", ""))}]}
        if name == "expose":
            return {"content": [{"type": "text", "text": "exposed " + ",".join(args.get("tools", []))}]}
        if name == "hide":
            return {"content": [{"type": "text", "text": "hidden " + args.get("server", "")}]}
        if name == "restart_server":
            return {"content": [{"type": "text", "text": "restarted " + args.get("server", "")}]}
        if name == "call":
            h = args.get("handle")
            if h:
                with self.lock:
                    if self.drop_handle_once:
                        self.drop_handle_once = False
                        self.handles.discard(h)
                    ok_h = h in self.handles
                if not ok_h:
                    return {"isError": True, "content": [{"type": "text", "text": "invalid or unauthorized chat handle; call open() to obtain a handle for this connection"}]}
            tool = args.get("tool")
            targs = args.get("arguments") or {}
            srv = args.get("server")
            if tool == "echo":
                return {"content": [{"type": "text", "text": json.dumps({"server": srv, "args": targs, "handle": h})}]}
            if tool == "add":
                for k in ("a", "b"):
                    if k in targs and not isinstance(targs[k], int):
                        return {"isError": True, "content": [{"type": "text", "text": "invalid arguments for demo.add: %r is not of type 'integer'" % targs[k]}]}
                return {"content": [{"type": "text", "text": str(targs["a"] + targs["b"]) + "\n[notice] heads up"}]}
            if tool == "flag":
                if not isinstance(targs.get("on"), bool):
                    return {"isError": True, "content": [{"type": "text", "text": "invalid arguments for demo.flag: %r is not of type 'boolean'" % targs.get("on")}]}
                return {"content": [{"type": "text", "text": "on=%s" % targs["on"]}]}
            if tool == "fail":
                return {"content": [{"type": "text", "text": "[error from demo.fail] boom"}]}
            if tool == "router_err":
                return {"isError": True, "content": [{"type": "text", "text": "permission denied"}]}
            if tool == "img":
                kind = targs.get("kind", "png")
                data, mime = {
                    "png": (make_png(3, 2), "image/png; charset=binary"),
                    "gif": (make_gif(5, 4), "image/gif"),
                    "jpg": (make_jpeg(7, 6), "image/jpeg"),
                    "webp": (make_webp_vp8x(9, 8), "image/webp"),
                    "evil": (make_png(1, 1), "image/../../x.sh"),
                }[kind]
                return {"content": [{"type": "image", "data": base64.b64encode(data).decode(), "mimeType": mime}]}
            if tool == "slow":
                return {"content": [{"type": "text", "text": "done"}]}
        return {"isError": True, "content": [{"type": "text", "text": "unknown tool " + str(name)}]}


class ShimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rshim-test-")
        self.cfg = os.path.join(self.tmp.name, "cfg")
        self.state = os.path.join(self.tmp.name, "state.json")
        self.media = os.path.join(self.tmp.name, "media")
        self.router = FakeRouter()
        self.env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": self.tmp.name,
            "PYTHONDONTWRITEBYTECODE": "1",
            "MCP_ROUTER_URL": self.router.url,
            "MCP_ROUTER_TOKEN": "mcpr_secret_test",
            "MCP_ROUTER_CONFIG_DIR": self.cfg,
            "MCP_ROUTER_STATE": self.state,
            "MCP_MEDIA_DIR": self.media,
        }

    def tearDown(self):
        self.router.close()
        self.tmp.cleanup()

    def run_r(self, *args, stdin=None, env_extra=None, timeout=15):
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        return subprocess.run([sys.executable, "-B", SCRIPT, *args], input=stdin, env=env,
                              capture_output=True, text=True, timeout=timeout)

    def test_help_and_meta_commands(self):
        p = self.run_r("help")
        self.assertEqual(p.returncode, 0)
        self.assertIn("r servers", p.stdout)

        p = self.run_r("servers")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("demo [up] Demo server", p.stdout)
        self.assertIn("advertised: add, shout", p.stdout)

        # Ensure initialize never advertises elicitation and sends custom UA + Accept header
        init = self.router.requests[0]
        self.assertEqual(init["body"]["method"], "initialize")
        self.assertEqual(init["body"]["params"]["capabilities"], {})
        self.assertIn("mcp-r/", init["headers"]["user-agent"])
        self.assertIn("text/event-stream", init["headers"]["accept"])
        self.assertEqual(init["headers"]["authorization"], "Bearer mcpr_secret_test")

        # state.json is 0600
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o600)

        p = self.run_r("describe", "demo")
        self.assertEqual(p.returncode, 0)
        self.assertIn("add", p.stdout)
        self.assertIn("also callable:", p.stdout)
        self.assertIn("hi -> demo.shout", p.stdout)

        p = self.run_r("describe", "demo", "edit")
        self.assertEqual(p.returncode, 0)
        self.assertIn("demo.edit(path: str, ops: [{old: str, all?: bool=false}], limit?: int)", p.stdout)

        p = self.run_r("describe", "demo", "edit", "-v")
        self.assertIn("- path: target path", p.stdout)

        p = self.run_r("describe", "demo", "edit", "--raw")
        self.assertEqual(json.loads(p.stdout)["name"], "edit")

        self.assertEqual(self.run_r("skill", "sandbox", "ref.md").stdout.strip(), "skill:sandbox:ref.md")
        self.assertEqual(self.run_r("expose", "demo", "nap").stdout.strip(), "exposed nap")
        self.assertEqual(self.run_r("hide", "demo").stdout.strip(), "hidden demo")
        self.assertEqual(self.run_r("restart", "demo").stdout.strip(), "restarted demo")
        self.assertTrue(self.run_r("open").stdout.strip().startswith("rh_test_"))

    def test_args_stdin_and_file(self):
        p = self.run_r("echo", "s=hello", "n:=42", "lit=@@raw", stdin="")
        self.assertEqual(p.returncode, 0, p.stderr)
        got = json.loads(p.stdout)["args"]
        self.assertEqual(got, {"s": "hello", "n": 42, "lit": "@raw"})

        raw_text = "line1 'quote' $HOME \"dbl\"\nline2\n"
        p = self.run_r("echo", "path=a.py", "content=-", stdin=raw_text)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["args"], {"path": "a.py", "content": raw_text})

        p = self.run_r("echo", "a=override", stdin='{"a":"old","b":[1,2]}') 
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["args"], {"a": "override", "b": [1, 2]})

        src = os.path.join(self.tmp.name, "src.txt")
        with open(src, "w", encoding="utf-8") as f:
            f.write("from file")
        p = self.run_r("echo", "body=@" + src)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["args"]["body"], "from file")

        # Invalid usages return exit 2
        self.assertEqual(self.run_r("echo", "badarg").returncode, 2)
        self.assertEqual(self.run_r("echo", "a:=notjson").returncode, 2)
        self.assertEqual(self.run_r("echo", "a=-", "b=-", stdin="x").returncode, 2)
        self.assertEqual(self.run_r("echo", stdin="not json").returncode, 2)

    def test_exit_codes_and_notice(self):
        p = self.run_r("add", "a:=2", "b:=3")
        self.assertEqual(p.returncode, 0)
        self.assertIn("5", p.stdout)
        self.assertIn("[notice] heads up", p.stdout)

        p = self.run_r("fail")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(p.stdout.strip(), "[error from demo.fail] boom")

        p = self.run_r("router_err")
        self.assertEqual(p.returncode, 2)
        self.assertIn("permission denied", p.stderr)

    def test_coercion_retry(self):
        p = self.run_r("add", "a=10", "b=5")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("15"))  # 10 + 5
        p = self.run_r("flag", "on=true")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "on=True")

    def test_sse_and_ping(self):
        self.router.mode = "sse"
        self.router.send_ping = True
        p = self.run_r("add", "a:=20", "b:=22")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("42"))  # 20 + 22
        self.assertTrue(any(r["body"].get("result") == {} and r["body"].get("id") == 99 for r in self.router.requests))

    def test_session_404_and_handle_reset(self):
        self.assertEqual(self.run_r("echo", "k=1").returncode, 0)
        self.router.drop_next_sid = True
        p = self.run_r("echo", "k=2")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("session reset", p.stderr)

        self.router.drop_handle_once = True
        p = self.run_r("echo", "k=3")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("handle reset", p.stderr)

    def test_open_transient_error_not_cached(self):
        self.router.open_status = 500
        p = self.run_r("echo", "k=1")
        self.assertEqual(p.returncode, 3)
        with open(self.state, encoding="utf-8") as f:
            st = json.load(f)
        self.assertNotIn("handle", st)
        self.router.open_status = None
        p = self.run_r("echo", "k=2")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(json.loads(p.stdout)["handle"].startswith("rh_test_"))

    def test_images_and_pruning(self):
        os.makedirs(self.media, exist_ok=True)
        old_ours = os.path.join(self.media, "abcdef0123.png")
        old_other = os.path.join(self.media, "keepme.png")
        for path in (old_ours, old_other):
            with open(path, "wb") as f:
                f.write(b"x")
            os.utime(path, (time.time() - 90000, time.time() - 90000))

        for kind, expect in (("png", "3x2"), ("gif", "5x4"), ("jpg", "7x6"), ("webp", "9x8")):
            p = self.run_r("img", "kind=" + kind)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(expect, p.stdout)
            self.assertIn("[image saved: " + self.media, p.stdout)

        p = self.run_r("img", "kind=evil")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(".bin | application/octet-stream", p.stdout)
        self.assertNotIn("..", p.stdout)
        self.assertFalse(os.path.exists(old_ours))
        self.assertTrue(os.path.exists(old_other))

    def test_batch_with_server_and_exit_code(self):
        jobs = "\n".join([
            json.dumps({"tool": "add", "arguments": {"a": 1, "b": 2}}),
            json.dumps({"server": "demo", "tool": "echo", "arguments": {"x": 9}}),
            json.dumps({"tool": "fail"}),
        ])
        p = self.run_r("batch", stdin=jobs)
        self.assertEqual(p.returncode, 1)
        self.assertIn("--- 1 add", p.stdout)
        self.assertIn("--- 2 demo.echo", p.stdout)
        self.assertIn('"server": "demo"', p.stdout)
        self.assertIn("--- 3 fail", p.stdout)
        self.assertIn("[error from demo.fail]", p.stdout)

    def test_redirect_auth_and_timeout(self):
        self.router.redirect_to = "http://127.0.0.1:9/steal"
        p = self.run_r("servers")
        self.assertEqual(p.returncode, 3)
        self.assertIn("not followed", p.stderr)
        self.router.redirect_to = None

        self.router.auth_status = 401
        p = self.run_r("servers")
        self.assertEqual(p.returncode, 3)
        self.assertIn("401", p.stderr)
        self.router.auth_status = None

        self.router.sleep_sec = 2.0
        calls_before = len([r for r in self.router.requests if r["body"].get("method") == "tools/call"])
        p = self.run_r("slow", env_extra={"MCP_ROUTER_TIMEOUT": "0.3"})
        self.assertEqual(p.returncode, 3)
        self.assertIn("check before repeating", p.stderr)
        calls_after = len([r for r in self.router.requests if r["body"].get("method") == "tools/call"])
        self.assertEqual(calls_after - calls_before, 1)  # no auto-retry on timeout

    def test_login_saves_0600_and_ignores_env(self):
        p = self.run_r("login", self.router.url, stdin="mcpr_saved_tok\n", env_extra={"MCP_ROUTER_TOKEN": "old", "MCP_ROUTER_URL": "http://127.0.0.1:9"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "ok")
        tok_path = os.path.join(self.cfg, "token")
        self.assertEqual(stat.S_IMODE(os.stat(tok_path).st_mode), 0o600)
        self.assertEqual(self.router.requests[-1]["headers"]["authorization"], "Bearer mcpr_saved_tok")
        self.assertEqual(self.run_r("login", "not-a-url", stdin="x").returncode, 2)


if __name__ == "__main__":
    unittest.main()
