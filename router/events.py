"""Refresh events, WebSocket + long-poll /events endpoint, single-use tickets, and signed webhooks (Step 8d).

Design:
- Single shared EventLog with monotonic `rev` and a bounded ring buffer.
- Primary transport: WebSocket `/events?ticket=...&after=<rev>` (or Bearer `use="events"`).
  App-level JSON heartbeat every 20s (`{"type": "ping", "rev": ...}`) keeps Chrome MV3 / tunnels alive.
- Fallback transport: Long-poll `GET /events?after=<rev>&wait=<0..25>` using the same `EventLog`.
- Ticket exchange: `POST /events/ticket` (Bearer `use="events"` token) -> single-use 60s Ed25519 JWT (`typ="events_ticket"`),
  so browsers/extensions never place long-lived ACL tokens into WebSocket query URLs.
- Outbound signed webhooks (`settings.webhooks` and `settings.revocation_push_url`): delivered async in background tasks
  and signed with HMAC-SHA256 (`X-Router-Signature`) when a secret is set, plus `X-Router-Signature-JWT` using the
  router's Ed25519 key.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import time
import uuid
from collections import deque
from typing import Any

import httpx2
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.websockets import WebSocket, WebSocketDisconnect

import rauth

MAX_LONG_POLL_S = 25.0
WS_HEARTBEAT_S = 20.0
TICKET_TTL_S = 60
POLL_GRACE_S = 35.0


class EventLog:
    """Bounded event history + fan-out to live WebSocket/long-poll listeners."""

    def __init__(self, maxlen: int = 512, dispatcher: "WebhookDispatcher | None" = None) -> None:
        self.rev: int = 0
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._ws_listeners: dict[str, int] = {}    # conn_key -> open WebSocket count
        self._poll_listeners: dict[str, float] = {}  # conn_key -> expiry monotonic timestamp
        self._mcp_listeners: dict[str, int] = {}   # conn_key -> active MCP streams with list_changed support
        self._cond: asyncio.Condition | None = None
        self.dispatcher = dispatcher

    def _condition(self) -> asyncio.Condition:
        if self._cond is None:
            self._cond = asyncio.Condition()
        return self._cond

    def clear(self) -> None:
        self.rev = 0
        self._events.clear()
        self._ws_listeners.clear()
        self._poll_listeners.clear()
        self._mcp_listeners.clear()

    # -- listener presence (used to decide native exposure & auto_expose) ---
    def register_ws(self, conn_key: str) -> None:
        self._ws_listeners[conn_key] = self._ws_listeners.get(conn_key, 0) + 1

    def unregister_ws(self, conn_key: str) -> None:
        n = self._ws_listeners.get(conn_key, 0) - 1
        if n <= 0:
            self._ws_listeners.pop(conn_key, None)
        else:
            self._ws_listeners[conn_key] = n

    def touch_poll(self, conn_key: str, window_s: float = POLL_GRACE_S) -> None:
        self._poll_listeners[conn_key] = time.monotonic() + window_s

    def register_mcp_listener(self, conn_key: str) -> None:
        self._mcp_listeners[conn_key] = self._mcp_listeners.get(conn_key, 0) + 1

    def unregister_mcp_listener(self, conn_key: str) -> None:
        n = self._mcp_listeners.get(conn_key, 0) - 1
        if n <= 0:
            self._mcp_listeners.pop(conn_key, None)
        else:
            self._mcp_listeners[conn_key] = n

    def is_listening(self, conn_key: str) -> bool:
        """True if this connection currently has an open /events WebSocket, active long-poll, or MCP listener."""
        if self._ws_listeners.get(conn_key, 0) > 0:
            return True
        if self._mcp_listeners.get(conn_key, 0) > 0:
            return True
        exp = self._poll_listeners.get(conn_key, 0.0)
        if exp > time.monotonic():
            return True
        self._poll_listeners.pop(conn_key, None)
        return False

    # -- emission & reading --------------------------------------------------
    def emit(self, event: str, connection: str | None = None, **extra: Any) -> dict[str, Any]:
        """Record an event (e.g. tool_refresh), notify subscribers, and schedule outbound webhooks."""
        self.rev += 1
        item: dict[str, Any] = {"rev": self.rev, "event": event, "ts": int(time.time()), **extra}
        if connection is not None:
            item["connection"] = connection
        self._events.append(item)
        for q in list(self._subscribers):
            q.put_nowait(item)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            if self._cond is not None:
                loop.create_task(self._notify_cond())
            if self.dispatcher is not None:
                loop.create_task(self.dispatcher.dispatch(item))
        return item

    async def _notify_cond(self) -> None:
        cond = self._condition()
        async with cond:
            cond.notify_all()

    def since(self, after: int, connection: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for ev in self._events:
            if ev["rev"] <= after:
                continue
            target = ev.get("connection")
            if connection is None or target is None or target == connection:
                out.append(ev)
        return out

    async def wait_for(self, after: int, wait_s: float, connection: str | None = None) -> list[dict[str, Any]]:
        items = self.since(after, connection)
        if items or wait_s <= 0:
            return items
        deadline = time.monotonic() + min(max(0.0, wait_s), MAX_LONG_POLL_S)
        cond = self._condition()
        async with cond:
            while True:
                items = self.since(after, connection)
                if items:
                    return items
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return []
                try:
                    await asyncio.wait_for(cond.wait(), timeout=rem)
                except asyncio.TimeoutError:
                    return self.since(after, connection)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)


class TicketManager:
    """Single-use 60s WebSocket tickets signed with the router's Ed25519 key."""

    def __init__(self) -> None:
        self._used: dict[str, float] = {}  # jti -> exp unix timestamp

    def _prune(self) -> None:
        now = time.time()
        for k in [j for j, exp in self._used.items() if exp <= now]:
            del self._used[k]

    def mint(self, store: rauth.AuthStore, who: rauth.Principal, ttl: int = TICKET_TTL_S) -> tuple[str, int]:
        now = int(time.time())
        jti = uuid.uuid4().hex
        token = store.sign(
            {
                "aud": rauth.ISSUER,
                "typ": "events_ticket",
                "sub": who.identity,
                "con": who.connection,
                "jti": jti,
                "iat": now,
                "exp": now + ttl,
            }
        )
        return token, ttl

    def verify(self, store: rauth.AuthStore, ticket: str) -> rauth.Principal | None:
        self._prune()
        claims = store.verify(ticket, rauth.ISSUER)
        if claims is None or claims.get("typ") != "events_ticket":
            return None
        jti = claims["jti"]
        if jti in self._used:
            return None
        who = store.principal(claims["sub"], claims["con"])
        if who is None:
            return None
        self._used[jti] = float(claims["exp"])
        return who


class WebhookDispatcher:
    """Delivers signed outbound webhooks (`tool_refresh`, `revocation_list`, etc.)."""

    def __init__(self, store: rauth.AuthStore) -> None:
        self.store = store

    async def post_json(
        self,
        url: str,
        payload: dict[str, Any],
        *,
        secret: str | None = None,
        timeout: float = 5.0,
    ) -> bool:
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(body).hexdigest()
        now = int(time.time())
        sig_jwt = self.store.sign(
            {
                "aud": url,
                "typ": "webhook",
                "sub": rauth.ISSUER,
                "sha256": digest,
                "jti": uuid.uuid4().hex,
                "iat": now,
                "exp": now + 60,
            }
        )
        headers = {
            "Content-Type": "application/json",
            "X-Router-Signature-JWT": sig_jwt,
        }
        if secret:
            mac = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            headers["X-Router-Signature"] = f"sha256={mac}"
        try:
            async with httpx2.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, content=body, headers=headers)
                return 200 <= resp.status_code < 300
        except Exception as e:  # noqa: BLE001
            print(f"[router] webhook {url} failed: {e!r}", file=sys.stderr, flush=True)
            return False

    async def dispatch(self, event: dict[str, Any]) -> None:
        hooks = self.store.setting("webhooks") or []
        if not isinstance(hooks, list):
            return
        tasks = []
        for hook in hooks:
            if isinstance(hook, str):
                url, secret, wanted = hook, None, None
            elif isinstance(hook, dict) and hook.get("url"):
                url = str(hook["url"])
                secret = hook.get("secret")
                wanted = hook.get("events")
            else:
                continue
            if wanted and event.get("event") not in wanted:
                continue
            tasks.append(self.post_json(url, event, secret=secret))
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def push_revocations(self) -> bool:
        url = self.store.setting("revocation_push_url")
        if not url:
            return False
        secret = self.store.setting("revocation_push_secret")
        payload = {
            "event": "revocations",
            "revoked": self.store.revocations(),
            "ts": int(time.time()),
        }
        return await self.post_json(str(url), payload, secret=secret)


def _bearer(request_or_ws: Request | WebSocket) -> str | None:
    auth = request_or_ws.headers.get("authorization", "")
    scheme, _, rest = auth.partition(" ")
    if scheme.lower() == "bearer" and rest.strip():
        return rest.strip()
    return None


def make_events_routes(
    store: rauth.AuthStore,
    event_log: EventLog,
    tickets: TicketManager,
    *,
    auth_mode_fn: Any,
    heartbeat_s: float = WS_HEARTBEAT_S,
):
    """Build Starlette routes for /events/ticket (POST), /events (GET), and /events (WebSocket)."""
    from starlette.routing import Route, WebSocketRoute

    def _auth_http(request: Request, allow_ticket: bool = False) -> rauth.Principal | None:
        if auth_mode_fn() == "off":
            return rauth.ANONYMOUS
        tok = _bearer(request)
        if tok:
            return store.authenticate(tok, use="events")
        if allow_ticket:
            t = request.query_params.get("ticket")
            if t:
                return tickets.verify(store, t)
        return None

    async def post_ticket(request: Request) -> JSONResponse:
        who = _auth_http(request, allow_ticket=False)
        if who is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        ticket, ttl = tickets.mint(store, who)
        return JSONResponse({"ticket": ticket, "expires_in": ttl, "connection": who.key})

    async def get_events(request: Request) -> JSONResponse:
        who = _auth_http(request, allow_ticket=True)
        if who is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            after = int(request.query_params.get("after", "0"))
        except ValueError:
            return JSONResponse({"error": "invalid 'after'"}, status_code=400)
        try:
            wait = min(max(0.0, float(request.query_params.get("wait", "0"))), MAX_LONG_POLL_S)
        except ValueError:
            return JSONResponse({"error": "invalid 'wait'"}, status_code=400)

        conn_filter = None if who.anonymous else who.key
        if wait > 0:
            event_log.touch_poll(who.key, window_s=wait + POLL_GRACE_S)
        items = await event_log.wait_for(after, wait, connection=conn_filter)
        if wait > 0:
            event_log.touch_poll(who.key, window_s=POLL_GRACE_S)
        body: dict[str, Any] = {"rev": event_log.rev, "events": items}
        if items:
            body["event"] = items[-1]["event"]
            if "connection" in items[-1]:
                body["connection"] = items[-1]["connection"]
        return JSONResponse(body)

    async def ws_events(websocket: WebSocket) -> None:
        if auth_mode_fn() == "off":
            who: rauth.Principal | None = rauth.ANONYMOUS
        else:
            ticket = websocket.query_params.get("ticket")
            tok = _bearer(websocket)
            who = tickets.verify(store, ticket) if ticket else (store.authenticate(tok, use="events") if tok else None)
        if who is None:
            await websocket.close(code=4401)
            return

        await websocket.accept()
        try:
            after = int(websocket.query_params.get("after", "0"))
        except ValueError:
            after = 0

        conn_filter = None if who.anonymous else who.key
        event_log.register_ws(who.key)
        q = event_log.subscribe()
        try:
            await websocket.send_json({"type": "hello", "rev": event_log.rev, "connection": who.key})
            last_sent = after
            for ev in event_log.since(after, connection=conn_filter):
                await websocket.send_json(ev)
                last_sent = max(last_sent, ev["rev"])
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=heartbeat_s)
                    if ev["rev"] <= last_sent:
                        continue
                    target = ev.get("connection")
                    if conn_filter is None or target is None or target == conn_filter:
                        await websocket.send_json(ev)
                        last_sent = ev["rev"]
                except asyncio.TimeoutError:
                    await websocket.send_json({"type": "ping", "rev": event_log.rev, "ts": int(time.time())})
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            event_log.unsubscribe(q)
            event_log.unregister_ws(who.key)

    return [
        Route("/events/ticket", post_ticket, methods=["POST"]),
        Route("/events", get_events, methods=["GET"]),
        WebSocketRoute("/events", ws_events),
    ]
