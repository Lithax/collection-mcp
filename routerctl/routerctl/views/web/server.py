"""The web view: a small local server that keeps the token and serves the page. Standard library only.

    browser  --(localhost, cookie)-->  this server  --(token)-->  the router

The browser never sees a token: it asks this server to run a controller method (`POST /api/call`), and the server
resolves the settings, runs it exactly as the command line would, and answers with the Result as JSON. What it adds on top
of the controllers is only what a browser needs:

  * the router's questions that need a person (approval of a risky command) become entries the page lists and answers;
  * a chat handle is remembered for each profile, so shell sessions and defaults stay together between requests;
  * the built page, from `static/`.

The page can run commands in sandboxes and issue admin tokens, so the server is hard to reach by accident or by another
site: it binds to 127.0.0.1, refuses a Host header that is not its own (DNS rebinding), refuses a cross-site POST, and
needs a random key (printed once, in the URL) that is swapped for an HttpOnly SameSite=Strict cookie.
"""
from __future__ import annotations

import hmac
import json
import mimetypes
import secrets
import threading
import time
import traceback
from dataclasses import replace
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qs, unquote, urlsplit

from ... import __version__
from ...controllers import Controllers, Result
from ...errors import CtlError, TransportError, UsageError
from ...models.mcp_http import Elicit
from ...settings import ConfigStore, Settings, resolve
from .api import is_known, result_json, run_operation
from .opener import open_browser as launch_browser, why_not

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_PORT = 8787
COOKIE = "routerctl_key"
MAX_BODY = 16 * 1024 * 1024
APPROVAL_TIMEOUT = 600.0  # seconds a request waits for a person before the question is declined
LOOPBACK = ("127.0.0.1", "localhost")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")

Log = Callable[[str], None]


def _printable(text: str) -> str:
    """Control characters (escape sequences included) made harmless, as the command line does for its prompt."""
    return "".join("?" if (ord(c) < 32 and c not in "\n\t") or 0x7F <= ord(c) <= 0x9F else c for c in text)


# -- the router's questions for a person -------------------------------------------------------------------
class _Pending:
    def __init__(self, operation: str, message: str, fields: list[str]):
        self.id = secrets.token_hex(8)
        self.operation = operation
        self.message = message
        self.fields = fields
        self.created = time.time()
        self.approved = False
        self.done = threading.Event()


class Approvals:
    """Questions the router asked while a request ran. The request blocks until the page answers or `timeout` passes.

    There is deliberately no way to approve without a person pressing the button: nothing here answers on its own."""

    def __init__(self, timeout: float = APPROVAL_TIMEOUT):
        self.timeout = timeout
        self._lock = threading.Lock()
        self._items: dict[str, _Pending] = {}

    def elicitor(self, operation: str) -> Elicit:
        def elicit(message: str, schema: dict) -> dict:
            properties = (schema or {}).get("properties") or {}
            if any(not isinstance(p, dict) or p.get("type") != "boolean" for p in properties.values()):
                return {"action": "decline"}  # only yes or no questions can be shown as one button
            item = _Pending(operation, _printable(message), list(properties))
            with self._lock:
                self._items[item.id] = item
            try:
                answered = item.done.wait(self.timeout)
            finally:
                with self._lock:
                    self._items.pop(item.id, None)
            if answered and item.approved:
                return {"action": "accept", "content": {name: True for name in properties}}
            return {"action": "decline"}

        return elicit

    def pending(self) -> list[dict[str, Any]]:
        with self._lock:
            items = sorted(self._items.values(), key=lambda i: i.created)
        return [{"id": i.id, "operation": i.operation, "message": i.message, "created": i.created} for i in items]

    def answer(self, item_id: str, approve: bool) -> bool:
        with self._lock:
            item = self._items.get(item_id)
        if item is None:
            return False
        item.approved = bool(approve)
        item.done.set()
        return True


# -- the server --------------------------------------------------------------------------------------------
class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], *, store: ConfigStore, env: Mapping[str, str],
                 flags: Mapping[str, Any], static_dir: Path, key: str, check_host: bool, log: Log | None,
                 approval_timeout: float = APPROVAL_TIMEOUT):
        super().__init__(address, _Handler)
        self.store = store
        self.env = env
        self.flags = dict(flags)  # what was given to `routerctl web` itself: applies to every request, as on the CLI
        self.static_dir = static_dir
        self.key = key
        self.check_host = check_host
        self.log = log
        self.approvals = Approvals(approval_timeout)
        self.handles: dict[str, str] = {}  # profile name -> chat handle

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    @property
    def url(self) -> str:
        return f"http://{self.server_address[0]}:{self.port}/?key={self.key}"

    def settings_for(self, profile: str | None) -> Settings:
        flags = dict(self.flags)
        if profile:
            flags["profile"] = profile
        settings = resolve(flags, self.env, self.store)
        handle = self.handles.get(settings.profile)
        return replace(settings, handle=handle) if handle and not settings.handle else settings

    def call(self, op: str, args: Any, profile: str | None) -> Result:
        """Run one operation. A failed Result is an answer, not an exception (like everywhere else)."""
        if not is_known(op):
            return Result.failure(UsageError(f"unknown operation {op!r}"))
        try:
            settings = self.settings_for(profile)
            if op == "web.forget_handle":
                self.handles.pop(settings.profile, None)
                return Result.info("forgot the chat handle")
            debug = (lambda line: self.log(f"{op}: {line}")) if self.log and settings.verbose else None
            with Controllers(settings, self.store, elicit=self.approvals.elicitor(op), debug=debug) as ctl:
                result = ctl.router.open_handle() if op == "router.open_handle" else run_operation(ctl, op, args)
            if op == "router.open_handle" and result.ok:
                self.handles[settings.profile] = str(result.data)
            return result
        except CtlError as e:
            return Result.failure(e)


class _Handler(BaseHTTPRequestHandler):
    server: WebServer
    server_version = "routerctl-web"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if self.server.log:
            self.server.log(f"{self.address_string()} {format % args}")

    # -- plumbing
    def _send(self, status: int, body: bytes, content_type: str, headers: Sequence[tuple[str, str]] = ()) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload: dict[str, Any], status: int = 200) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _fail(self, status: int, message: str, hint: str = "") -> None:
        if self.path.startswith("/api/"):
            self._json(result_json(Result.failure(UsageError(message, hint=hint))), status)
        else:
            page = f"<!doctype html><meta charset=utf-8><title>routerctl web</title><h1>{status}</h1><p>{_escape(message)}</p>"
            self._send(status, page.encode("utf-8"), "text/html; charset=utf-8")

    # -- the checks that keep other sites and other programs out
    def _host_ok(self) -> bool:
        if not self.server.check_host:
            return True
        host = (self.headers.get("Host") or "").lower()
        return host in {f"{name}:{self.server.port}" for name in LOOPBACK}

    def _key_ok(self, candidate: str | None) -> bool:
        return bool(candidate) and hmac.compare_digest(candidate.encode(), self.server.key.encode())

    def _authorized(self) -> bool:
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie") or "")
        except Exception:  # a malformed Cookie header is simply no cookie
            return False
        morsel = jar.get(COOKIE)
        return self._key_ok(morsel.value if morsel else None)

    def _same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True  # not a browser's cross-site request; the cookie is still required
        return urlsplit(origin).netloc.lower() == (self.headers.get("Host") or "").lower()

    # -- routing
    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        try:
            self._route(method)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # a bug here must not kill the thread silently or leak a half answer
            if self.server.log:
                self.server.log("internal error:\n" + traceback.format_exc())
            try:
                self._fail(500, f"internal error: {type(e).__name__}: {e}")
            except Exception:
                pass

    def _route(self, method: str) -> None:
        url = urlsplit(self.path)
        if not self._host_ok():
            return self._fail(403, "this server only answers to its own address (127.0.0.1 or localhost)")
        query = parse_qs(url.query)
        if method == "GET" and "key" in query:
            if not self._key_ok(query["key"][0]):
                return self._fail(401, "that key is not the one this server printed")
            cookie = f"{COOKIE}={self.server.key}; HttpOnly; SameSite=Strict; Path=/"
            return self._send(303, b"", "text/plain", [("Location", url.path or "/"), ("Set-Cookie", cookie)])
        if not self._authorized():
            return self._fail(401, "open the address that `routerctl web` printed: it carries the key for this session")
        path = url.path
        if method == "POST":
            if not self._same_origin():
                return self._fail(403, "cross-site request refused")
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self._fail(415, "send JSON")
            if path == "/api/call":
                return self._api_call()
            if path.startswith("/api/approvals/"):
                return self._api_answer(path[len("/api/approvals/"):])
            return self._fail(404, "no such endpoint")
        if path == "/api/info":
            return self._json({"ok": True, "kind": "info", "message": "", "hint": "", "exit_code": 0, "notes": [],
                               "data": {"version": __version__, "handles": dict(self.server.handles),
                                        "launch": {k: v for k, v in self.server.flags.items() if v}}})
        if path == "/api/approvals":
            return self._json({"ok": True, "kind": "approvals", "message": "", "hint": "", "exit_code": 0, "notes": [],
                               "data": self.server.approvals.pending()})
        if path.startswith("/api/"):
            return self._fail(404, "no such endpoint")
        self._static(path)

    # -- endpoints
    def _body(self) -> Any:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise UsageError("bad Content-Length") from None
        if length > MAX_BODY:
            raise UsageError(f"the request is larger than {MAX_BODY // (1024 * 1024)} MB")
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise UsageError("the body is not JSON") from None
        if not isinstance(body, dict):
            raise UsageError("the body must be a JSON object")
        return body

    def _api_call(self) -> None:
        try:
            body = self._body()
            profile = body.get("profile")
            if profile is not None and not isinstance(profile, str):
                raise UsageError("the profile must be a name")
            op = body.get("op")
            if not isinstance(op, str):
                raise UsageError("the operation must be a string such as sandboxes.list")
        except UsageError as e:
            return self._json(result_json(Result.failure(e)), 400)
        result = self.server.call(op, body.get("args"), profile or None)
        self._json(result_json(result))

    def _api_answer(self, item_id: str) -> None:
        try:
            body = self._body()
        except UsageError as e:
            return self._json(result_json(Result.failure(e)), 400)
        if not isinstance(body.get("approve"), bool):
            return self._json(result_json(Result.failure(UsageError("approve must be true or false"))), 400)
        if not self.server.approvals.answer(item_id, body["approve"]):
            return self._json(result_json(Result.failure(UsageError("that question is no longer waiting"))), 404)
        self._json(result_json(Result.info("answered")))

    def _static(self, path: str) -> None:
        root = self.server.static_dir
        if not (root / "index.html").is_file():
            page = ("<!doctype html><meta charset=utf-8><title>routerctl web</title><h1>The page is not built</h1>"
                    "<p>Build it once: <code>cd routerctl/web &amp;&amp; npm install &amp;&amp; npm run build</code></p>")
            return self._send(503, page.encode("utf-8"), "text/html; charset=utf-8")
        try:
            relative = unquote(path).lstrip("/") or "index.html"
            target = (root / relative).resolve()
            target.relative_to(root.resolve())
            found = target.is_file()
        except (ValueError, OSError):
            found = False
        if not found:
            return self._fail(404, "not found")
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind in ("application/javascript", "application/json"):
            kind += "; charset=utf-8"
        self._send(200, target.read_bytes(), kind)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# -- starting it -------------------------------------------------------------------------------------------
def make_server(store: ConfigStore, env: Mapping[str, str], flags: Mapping[str, Any], *, host: str = "127.0.0.1",
                port: int = DEFAULT_PORT, allow_remote: bool = False, static_dir: Path | None = None,
                key: str | None = None, log: Log | None = None, approval_timeout: float = APPROVAL_TIMEOUT) -> WebServer:
    """Bind the server (it does not serve until `serve_forever`). Port 0 picks a free one."""
    if host not in LOOPBACK and not allow_remote:
        raise UsageError(f"{host} is not this machine's loopback address",
                         hint="the page can run commands and issue tokens, so it listens on 127.0.0.1 only; "
                              "--allow-remote overrides that (put authentication in front of it)")
    try:
        return WebServer((host, port), store=store, env=env, flags=flags, static_dir=static_dir or STATIC_DIR,
                         key=key or secrets.token_urlsafe(24), check_host=not allow_remote, log=log,
                         approval_timeout=approval_timeout)
    except OSError as e:
        raise TransportError(f"cannot listen on {host}:{port}: {e.strerror or e}",
                             hint="another program may use that port: try --port 0 for a free one") from None


def announce(server: "WebServer", say: Callable[[str], None], *, host: str, open_browser: bool = True,
             opener: Callable[[str], "str | None"] = launch_browser,
             advice: Callable[[], str] = why_not) -> "threading.Thread | None":
    """Say where the page is and, unless told not to, open it. Returns the thread that opens the browser.

    The browser is opened off the main thread (an opener can take a moment) and what came of it is said when it is known."""
    say(f"routerctl web is running at http://{host}:{server.port}/")
    say("open this address in a browser (it carries this session's key, so keep it to yourself):")
    say(f"  {server.url}")
    say("leave this window open while you use the page; press Ctrl-C here to stop it.")
    if not open_browser:
        return None

    def work() -> None:
        try:
            used = opener(server.url)
        except Exception:  # an opener must never take the server down
            used = None
        say(f"opened it in your {used}." if used else advice())

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def serve(store: ConfigStore, env: Mapping[str, str], flags: Mapping[str, Any], *, host: str = "127.0.0.1",
          port: int = DEFAULT_PORT, allow_remote: bool = False, open_browser: bool = True,
          say: Callable[[str], None] = print, log: Log | None = None) -> int:
    """Serve until Ctrl-C. Says the address (with the session key) once, and opens it unless told not to."""
    server = make_server(store, env, flags, host=host, port=port, allow_remote=allow_remote, log=log)
    announce(server, say, host=host, open_browser=open_browser)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        say("")  # the terminal shows ^C without ending its line
    finally:
        server.server_close()
    return 0
