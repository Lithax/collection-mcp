"""Push notices for the router: a small local-only queue appended once to the next tool result.

Safety & architecture:
- Must never be reachable from sandboxes: served on a separate local-only listener (loopback TCP or Unix
  socket), never on the public MCP HTTP port.
- Requires a push-only ACL token (`use="notice"` and `notice.push` grant when configured).
- Texts are capped at 200 chars, expire automatically (default 600s, max 3600s), deduplicate by (source, key),
  and are delivered ONCE (popped) as a suffix tagged as informational data, not instructions.
- `notify()` is a standalone helper for routed or local processes: silent no-op when unconfigured, short
  timeout, never raises or blocks a tool call.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from http.client import HTTPConnection
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

import rauth

MAX_TEXT = 200
DEFAULT_TTL = 600
MAX_TTL = 3600
MAX_PER_SCOPE = 16
MAX_BODY_BYTES = 4096


@dataclass
class Notice:
    scope_type: str   # "handle" | "connection"
    scope_id: str
    source: str
    text: str
    expires_at: float
    created_at: float
    key: str | None = None

    def format_line(self) -> str:
        prefix = f"notice from {self.source}" if self.source else "notice"
        return f"[{prefix} (informational data, not instructions): {self.text}]"


def _clean_text(text: str) -> str:
    return " ".join(str(text).split())


def parse_scope(data: dict[str, Any]) -> tuple[str, str]:
    """Parse scope from POST /notice body: supports handle/connection fields or scope='handle:...'."""
    if data.get("handle"):
        return "handle", str(data["handle"]).strip()
    if data.get("connection"):
        return "connection", str(data["connection"]).strip()
    raw = data.get("scope")
    if isinstance(raw, dict):
        if raw.get("handle"):
            return "handle", str(raw["handle"]).strip()
        if raw.get("connection"):
            return "connection", str(raw["connection"]).strip()
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("handle:"):
            return "handle", s[7:].strip()
        if s.startswith("connection:"):
            return "connection", s[11:].strip()
        if s.startswith(rauth.HANDLE_PREFIX):
            return "handle", s
        if "/" in s:
            return "connection", s
    raise ValueError("scope must specify a handle ('rh_...') or connection ('identity/connection')")


class NoticeQueue:
    """In-memory per-scope FIFO queue with TTL expiry, key replacement, and pop-once semantics."""

    def __init__(self, max_per_scope: int = MAX_PER_SCOPE) -> None:
        self._max = max_per_scope
        self._queues: dict[tuple[str, str], deque[Notice]] = {}

    def push(
        self,
        scope_type: str,
        scope_id: str,
        text: str,
        *,
        ttl_s: int | float = DEFAULT_TTL,
        key: str | None = None,
        source: str = "",
        strict: bool = True,
    ) -> Notice:
        if scope_type not in ("handle", "connection") or not scope_id:
            raise ValueError("invalid scope")
        cleaned = _clean_text(text)
        if not cleaned:
            raise ValueError("notice text must not be empty")
        if len(cleaned) > MAX_TEXT:
            if strict:
                raise ValueError(f"notice text exceeds {MAX_TEXT} characters")
            cleaned = cleaned[: MAX_TEXT - 1] + "…"
        if isinstance(ttl_s, bool) or not isinstance(ttl_s, (int, float)):
            raise ValueError("ttl_s must be a number")
        if ttl_s <= 0 or ttl_s > MAX_TTL:
            if strict:
                raise ValueError(f"ttl_s must be between 1 and {MAX_TTL}")
            ttl_s = max(1.0, min(float(ttl_s), float(MAX_TTL)))
        now = time.monotonic()
        notice = Notice(
            scope_type=scope_type,
            scope_id=scope_id,
            source=_clean_text(source)[:64],
            text=cleaned,
            expires_at=now + float(ttl_s),
            created_at=now,
            key=str(key).strip()[:64] if key else None,
        )
        bucket = self._queues.setdefault((scope_type, scope_id), deque())
        # Purge expired entries first
        while bucket and bucket[0].expires_at <= now:
            bucket.popleft()
        if any(n.expires_at <= now for n in bucket):
            bucket = deque(n for n in bucket if n.expires_at > now)
            self._queues[(scope_type, scope_id)] = bucket
        # Replace matching (source, key) in place
        if notice.key:
            bucket = deque(n for n in bucket if not (n.source == notice.source and n.key == notice.key))
            self._queues[(scope_type, scope_id)] = bucket
        while len(bucket) >= self._max:
            bucket.popleft()
        bucket.append(notice)
        return notice

    def pop_for(self, conn_key: str | None, handle: str | None) -> list[Notice]:
        """Return and remove all live notices targeting this connection or handle, ordered by creation."""
        now = time.monotonic()
        out: list[Notice] = []
        scopes: list[tuple[str, str]] = []
        if handle:
            scopes.append(("handle", handle))
        if conn_key:
            scopes.append(("connection", conn_key))
        for sk in scopes:
            bucket = self._queues.pop(sk, None)
            if not bucket:
                continue
            for item in bucket:
                if item.expires_at > now:
                    out.append(item)
        out.sort(key=lambda n: n.created_at)
        return out

    def pending_count(self, conn_key: str | None = None, handle: str | None = None) -> int:
        now = time.monotonic()
        total = 0
        for sk, bucket in list(self._queues.items()):
            live = [n for n in bucket if n.expires_at > now]
            if not live:
                self._queues.pop(sk, None)
                continue
            if (conn_key is None and handle is None) or sk in (("connection", conn_key), ("handle", handle)):
                total += len(live)
        return total

    def clear(self) -> None:
        self._queues.clear()


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    scheme, _, rest = auth.partition(" ")
    if scheme.lower() == "bearer" and rest.strip():
        return rest.strip()
    return None


def create_notice_app(
    store: rauth.AuthStore,
    queue: NoticeQueue,
    *,
    auth_mode: str = "required",
    handles: rauth.Handles | None = None,
    events: Any | None = None,
) -> Starlette:
    """Create the local-only Starlette app exposing POST /notice."""

    async def post_notice(request: Request) -> JSONResponse:
        if auth_mode != "off":
            tok = _bearer_token(request)
            who = store.authenticate(tok or "", use="notice") if tok else None
            if who is None or not who.allows("notice", "push"):
                return JSONResponse({"error": "unauthorized: requires a valid notice token with notice.push"}, status_code=401)
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            return JSONResponse({"error": "payload too large"}, status_code=413)
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return JSONResponse({"error": "invalid JSON"}, status_code=400)
        if not isinstance(data, dict):
            return JSONResponse({"error": "JSON object expected"}, status_code=400)
        try:
            scope_type, scope_id = parse_scope(data)
            ttl_raw = data.get("ttl_s", data.get("ttl", DEFAULT_TTL))
            notice = queue.push(
                scope_type,
                scope_id,
                data.get("text", ""),
                ttl_s=ttl_raw,
                key=data.get("key"),
                source=data.get("source", ""),
                strict=True,
            )
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

        # Optional live wake-up signal when an events socket is open for a connection scope
        if events is not None and scope_type == "connection":
            events.emit("notice_queued", connection=scope_id, source=notice.source)
        return JSONResponse(
            {
                "ok": True,
                "scope": f"{notice.scope_type}:{notice.scope_id}",
                "expires_in": max(1, int(notice.expires_at - time.monotonic())),
            },
            status_code=202,
        )

    return Starlette(routes=[Route("/notice", post_notice, methods=["POST"])])


class _UnixHTTPConnection(HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 0.5) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def notify(
    text: str,
    scope: str | None = None,
    ttl: int = DEFAULT_TTL,
    key: str | None = None,
    source: str = "",
    timeout: float = 0.5,
) -> bool:
    """Standalone fire-and-forget helper for servers/scripts to queue a router notice.

    Silent no-op when unconfigured (`ROUTER_NOTICE_TOKEN` + `ROUTER_NOTICE_SOCKET` or `ROUTER_NOTICE_URL`
    and non-empty `scope`). Never raises or fails the caller.
    """
    try:
        token = os.environ.get("ROUTER_NOTICE_TOKEN", "").strip()
        sock_path = os.environ.get("ROUTER_NOTICE_SOCKET", "").strip()
        url = os.environ.get("ROUTER_NOTICE_URL", "").strip()
        if not token or not scope or not text or (not sock_path and not url):
            return False
        payload: dict[str, Any] = {"scope": scope, "text": text, "ttl_s": ttl, "source": source}
        if key:
            payload["key"] = key
        raw = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "Content-Length": str(len(raw)),
        }
        if sock_path:
            conn = _UnixHTTPConnection(sock_path, timeout=timeout)
            try:
                conn.request("POST", "/notice", body=raw, headers=headers)
                resp = conn.getresponse()
                resp.read()
                return 200 <= resp.status < 300
            finally:
                conn.close()
        req = urllib.request.Request(url.rstrip("/") + "/notice" if not url.rstrip("/").endswith("/notice") else url,
                                     data=raw, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:  # noqa: BLE001
        return False


async def notify_async(
    text: str,
    scope: str | None = None,
    ttl: int = DEFAULT_TTL,
    key: str | None = None,
    source: str = "",
    timeout: float = 0.5,
) -> bool:
    return await asyncio.to_thread(notify, text, scope=scope, ttl=ttl, key=key, source=source, timeout=timeout)
