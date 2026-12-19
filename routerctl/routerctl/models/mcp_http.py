"""A minimal MCP client for streamable HTTP, standard library only.

It exists so the CLI runs in any bare Python (a fresh sandbox has no fastmcp). It does what the CLI needs:
initialize, tools/call, closing the session, JSON or SSE replies, progress/keepalive notifications, and the one
server-initiated request that matters here: elicitation (a human approving a risky command). It never follows a
redirect, so the token cannot travel to another host.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from .. import __version__
from ..errors import AuthError, CtlError, RemoteError, TransportError

PROTOCOL_VERSION = "2025-06-18"

# (message, requested schema) -> {"action": "accept" | "decline" | "cancel", "content": {...}}
Elicit = Callable[[str, dict], dict]
Debug = Callable[[str], None]


@dataclass
class ToolResult:
    """What tools/call returned: content blocks, whether the tool failed, and structured output if any."""

    blocks: list[dict] = field(default_factory=list)
    is_error: bool = False
    structured: Any = None

    @property
    def text(self) -> str:
        parts: list[str] = []
        for b in self.blocks:
            kind = b.get("type")
            if kind == "text":
                parts.append(str(b.get("text", "")))
            elif kind in ("image", "audio"):
                parts.append(f"[{kind}: {b.get('mimeType', '?')}, about {len(str(b.get('data', ''))) * 3 // 4} bytes]")
            elif kind == "resource":
                parts.append(f"[resource: {(b.get('resource') or {}).get('uri', '?')}]")
            elif kind == "resource_link":
                parts.append(f"[resource link: {b.get('uri', '?')}]")
        return "\n".join(parts)

    def data(self) -> Any:
        """Structured output if the server sent it, else the text parsed as JSON, else the text.

        FastMCP wraps a non-object return as {"result": value}, so a tool that returns JSON text arrives as
        {"result": "<json text>"}: that string is parsed once more here."""
        s = self.structured
        if isinstance(s, dict) and set(s) == {"result"}:
            s = s["result"]
        if s is not None and not isinstance(s, str):
            return s
        text = s if isinstance(s, str) else self.text
        try:
            return json.loads(text)
        except ValueError:
            return text


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def _is_local(host: str) -> bool:
    if host in ("localhost", "host.docker.internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def make_opener(url: str) -> urllib.request.OpenerDirector:
    """An opener that never follows a redirect and skips the proxy for a router on this machine or LAN."""
    handlers: list[Any] = [_NoRedirect()]
    if _is_local(urllib.parse.urlparse(url).hostname or ""):
        handlers.append(urllib.request.ProxyHandler({}))  # a router on this machine or LAN is never behind the proxy
    return urllib.request.build_opener(*handlers)


def _lines(resp: Any) -> Iterator[str]:
    """Lines of a streaming body as they arrive (read1 returns what is there instead of waiting for more)."""
    buf = bytearray()
    while True:
        chunk = resp.read1(65536)
        if not chunk:
            break
        buf += chunk
        while (i := buf.find(b"\n")) >= 0:
            line = bytes(buf[:i]).rstrip(b"\r")
            del buf[: i + 1]
            yield line.decode("utf-8", "replace")
    if buf:
        yield bytes(buf).decode("utf-8", "replace")


def _sse_data(resp: Any) -> Iterator[str]:
    """The data of each server-sent event (comments such as keepalive pings are skipped)."""
    data: list[str] = []
    for line in _lines(resp):
        if not line:
            if data:
                yield "\n".join(data)
                data = []
        elif line.startswith(":"):
            continue
        else:
            name, _, value = line.partition(":")
            if name == "data":
                data.append(value[1:] if value.startswith(" ") else value)
    if data:
        yield "\n".join(data)


class McpHttpClient:
    def __init__(self, url: str, token: str | None = None, *, timeout: float = 60.0,
                 elicit: Elicit | None = None, debug: Debug | None = None):
        self.url, self.token, self.timeout, self.elicit = url, token, timeout, elicit
        self.debug: Debug = debug or (lambda _m: None)
        self.session_id: str | None = None
        self.protocol: str | None = None
        self.server_info: dict[str, Any] = {}
        self._next_id = 0
        self._ready = False
        self._opener = make_opener(url)

    # -- lifecycle -------------------------------------------------------------------------------
    def __enter__(self) -> "McpHttpClient":
        self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def connect(self) -> None:
        if self._ready:
            return
        caps: dict[str, Any] = {"elicitation": {}} if self.elicit else {}
        res = self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": caps,
                                           "clientInfo": {"name": "routerctl", "version": __version__}})
        self.protocol = str(res.get("protocolVersion") or PROTOCOL_VERSION)
        self.server_info = res.get("serverInfo") or {}
        self._notify("notifications/initialized")
        self._ready = True

    def close(self) -> None:
        """End the session (best effort: a server that does not support it answers 405, which is fine)."""
        if not self.session_id:
            return
        req = urllib.request.Request(self.url, method="DELETE", headers=self._headers())
        try:
            self._opener.open(req, timeout=5).close()
        except Exception:  # noqa: BLE001
            pass
        self.session_id, self._ready = None, False

    # -- what the models use ---------------------------------------------------------------------
    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, *,
                  read_timeout: float | None = None) -> ToolResult:
        self.connect()
        res = self._request("tools/call", {"name": name, "arguments": arguments or {}}, read_timeout)
        return ToolResult(blocks=list(res.get("content") or []), is_error=bool(res.get("isError")),
                          structured=res.get("structuredContent"))

    # -- JSON-RPC over HTTP ----------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
             "User-Agent": f"routerctl/{__version__}"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            h["MCP-Protocol-Version"] = self.protocol
        return h

    def _request(self, method: str, params: dict[str, Any], read_timeout: float | None = None) -> dict[str, Any]:
        self._next_id += 1
        rid = self._next_id
        self.debug(f"-> {method} #{rid}")
        out = self._exchange({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, rid, read_timeout)
        return out if isinstance(out, dict) else {}

    def _notify(self, method: str) -> None:
        self._exchange({"jsonrpc": "2.0", "method": method}, None, None)

    def _exchange(self, message: dict[str, Any], rid: int | None, read_timeout: float | None) -> Any:
        resp = self._post(message, read_timeout)
        try:
            if rid is None:  # a notification or a reply of ours: the server answers 202 with no body of interest
                resp.read()
                return None
            if resp.headers.get_content_type() == "text/event-stream":
                for payload in _sse_data(resp):
                    done, result = self._dispatch(payload, rid)
                    if done:
                        return result
                raise TransportError("the router closed the stream without answering")
            done, result = self._dispatch(resp.read().decode("utf-8", "replace"), rid)
            if not done:
                raise TransportError("the router's reply did not contain an answer")
            return result
        except CtlError:
            raise
        except (OSError, http.client.HTTPException) as e:  # includes timeouts and resets mid-stream
            raise self._lost(e) from None
        finally:
            resp.close()

    def _post(self, message: dict[str, Any], read_timeout: float | None) -> Any:
        req = urllib.request.Request(self.url, data=json.dumps(message).encode(), headers=self._headers(),
                                     method="POST")
        try:
            resp = self._opener.open(req, timeout=read_timeout or self.timeout)
        except urllib.error.HTTPError as e:
            raise self._http_error(e) from None
        except urllib.error.URLError as e:
            raise self._lost(e.reason) from None
        except (OSError, http.client.HTTPException) as e:
            raise self._lost(e) from None
        sid = resp.headers.get("Mcp-Session-Id")
        if sid:
            self.session_id = sid
        return resp

    def _dispatch(self, payload: str, rid: int) -> tuple[bool, Any]:
        try:
            parsed = json.loads(payload)
        except ValueError:
            self.debug("ignored a non-JSON event")
            return False, None
        for m in parsed if isinstance(parsed, list) else [parsed]:
            if not isinstance(m, dict):
                continue
            if "method" in m and "id" in m:  # the server asks us something
                self._answer(m)
            elif "method" in m:  # progress, log, list_changed: nothing to do, they keep the stream alive
                self.debug(f"<- {m['method']}")
            elif m.get("id") == rid:
                if "error" in m:
                    err = m["error"] if isinstance(m["error"], dict) else {}
                    raise RemoteError(f"{err.get('message', 'the router returned an error')} (code {err.get('code', '?')})")
                return True, m.get("result") or {}
        return False, None

    def _answer(self, req: dict[str, Any]) -> None:
        method = req.get("method")
        if method == "elicitation/create" and self.elicit:
            params = req.get("params") or {}
            try:
                result = self.elicit(str(params.get("message", "")), params.get("requestedSchema") or {})
            except Exception:  # noqa: BLE001
                result = {"action": "cancel"}
            reply: dict[str, Any] = {"jsonrpc": "2.0", "id": req["id"], "result": result}
        elif method == "ping":
            reply = {"jsonrpc": "2.0", "id": req["id"], "result": {}}
        else:
            reply = {"jsonrpc": "2.0", "id": req["id"],
                     "error": {"code": -32601, "message": f"routerctl does not support {method}"}}
        self._exchange(reply, None, None)

    # -- errors ----------------------------------------------------------------------------------
    def _http_error(self, e: urllib.error.HTTPError) -> CtlError:
        try:
            body = e.read(300).decode("utf-8", "replace").strip()
        except Exception:  # noqa: BLE001
            body = ""
        if e.code == 401:
            hint = ("the token may be expired, revoked or meant for another router; issue a new one on the router host "
                    "(python router.py auth token issue IDENTITY CONNECTION) and run: routerctl login"
                    if self.token else "no token is configured: run `routerctl login`, or set $ROUTERCTL_TOKEN, or use --token-file")
            return AuthError("the router refused the credentials (HTTP 401)", hint=hint)
        if e.code == 403:
            return AuthError("the router says this token may not do that (HTTP 403)",
                             hint="the identity's grants decide: python router.py auth identity list")
        if e.code in (301, 302, 303, 307, 308):
            return TransportError(f"{self.url} redirects to {e.headers.get('Location', '?')}",
                                  hint="use that URL; redirects are not followed so the token never goes elsewhere")
        if e.code == 404:
            return TransportError(f"HTTP 404 from {self.url}",
                                  hint="the MCP endpoint is usually /mcp; if the router restarted, just run the command again")
        return TransportError(f"HTTP {e.code} from the router" + (f": {body[:200]}" if body else ""))

    def _lost(self, reason: object) -> TransportError:
        text = str(reason) or type(reason).__name__
        if isinstance(reason, TimeoutError) or "timed out" in text:
            return TransportError(f"no data from the router for {self.timeout:g}s",
                                  hint="raise it with --net-timeout SECONDS for a slow call")
        return TransportError(f"cannot reach the router at {self.url}: {text}",
                              hint="is it running, and is the URL right? check with: routerctl config")
