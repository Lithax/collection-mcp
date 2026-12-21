"""The router's admin REST API (/admin/...): identities, connections, router profiles, tokens, configured servers.

Plain HTTP with `Authorization: Bearer <token>`; the token must be a use="admin" token (the router refuses any other,
even while ROUTER_AUTH is off). Standard library only, like the MCP client and for the same reasons: a redirect is
never followed (so the token cannot travel to another host) and a router on this machine or LAN is never reached
through a proxy. Nothing here prints, and no error message ever contains the token.
"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .. import __version__
from ..errors import AuthError, CtlError, RemoteError, TransportError
from .mcp_http import make_opener
from .types import (CatalogServer, ConfiguredServer, Connection, ConnectionNode, Identity, IssuedToken, LogPage,
                    Profile, ServerActionResult, ServerConfig, ServerLog, Setting, TokenRecord)

Debug = Callable[[str], None]

TOKEN_USES = ("mcp", "admin", "events", "notice")


def _seg(value: str) -> str:
    """One URL path segment: names may hold anything the router accepts, so nothing is left unescaped."""
    return urllib.parse.quote(value, safe="")


def _clean(**fields: Any) -> dict[str, Any]:
    """A request body without the fields that were not given (the router keeps what it already has for those)."""
    return {k: v for k, v in fields.items() if v is not None}


class AdminGateway:
    def __init__(self, base_url: str, token: str | None, *, timeout: float = 60.0, debug: Debug | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.debug: Debug = debug or (lambda _m: None)
        self._opener = make_opener(self.base_url)

    # -- identities and connections --------------------------------------------------------------
    def identities(self) -> list[Identity]:
        data = self._object(self._send("GET", "/admin/identities"), "identities", dict)
        return [Identity.from_dict(name, d) for name, d in sorted(data.items()) if isinstance(d, dict)]

    def set_identity(self, name: str, *, grants: list[str] | None = None, accounts: list[str] | None = None,
                     disabled: bool | None = None, icon: str | None = None) -> Identity:
        """Create or update an identity. A field left as None keeps its current value; icon='' clears it."""
        body = _clean(grants=grants, accounts=accounts, disabled=disabled, icon=icon)
        return Identity.from_dict(name, self._send("PUT", f"/admin/identities/{_seg(name)}", body))

    def remove_identity(self, name: str) -> str:
        return str(self._send("DELETE", f"/admin/identities/{_seg(name)}").get("deleted", name))

    def set_connection(self, identity: str, name: str, *, grants: list[str] | None = None,
                       profile: str | None = None, disabled: bool | None = None,
                       group: str | None = None, icon: str | None = None) -> Connection:
        body = _clean(grants=grants, profile=profile, disabled=disabled, group=group, icon=icon)
        path = f"/admin/identities/{_seg(identity)}/connections/{_seg(name)}"
        return Connection.from_dict(name, self._send("PUT", path, body))

    def connections(self) -> dict[str, list[ConnectionNode]]:
        """Every connection of every identity: the stored ones plus those that only signed in (named by the worker, the
        bridge or the sign-in, so nobody ever created them). Keyed by identity name."""
        data = self._object(self._send("GET", "/admin/connections"), "connections", dict)
        return {ident: [ConnectionNode.from_dict(name, d) for name, d in sorted(conns.items())]
                for ident, conns in sorted(data.items()) if isinstance(conns, dict)}

    def groups(self) -> dict[str, dict[str, Any]]:
        """Saved icon/metadata for connection groups, keyed by group name."""
        data = self._object(self._send("GET", "/admin/groups"), "groups", dict)
        return {str(k): dict(v) for k, v in sorted(data.items()) if isinstance(v, dict)}

    def set_group(self, name: str, *, icon: str | None = None) -> dict[str, Any]:
        body = _clean(icon=icon)
        return self._send("PUT", f"/admin/groups/{_seg(name)}", body)

    # -- router profiles -------------------------------------------------------------------------
    def profiles(self) -> list[Profile]:
        data = self._object(self._send("GET", "/admin/profiles"), "profiles", dict)
        return [Profile.from_dict(name, d) for name, d in sorted(data.items())]

    def set_profile(self, name: str, *, expose: list[str] | None = None, exposable: list[str] | None = None,
                    alias: dict[str, str] | None = None, auto_expose: Any = None, alias_expose: Any = None,
                    icon: str | None = None) -> Profile:
        body = _clean(expose=expose, exposable=exposable, alias=alias, auto_expose=auto_expose,
                      alias_expose=alias_expose, icon=icon)
        return Profile.from_dict(name, self._send("PUT", f"/admin/profiles/{_seg(name)}", body))

    # -- tokens ----------------------------------------------------------------------------------
    def tokens(self) -> list[TokenRecord]:
        data = self._object(self._send("GET", "/admin/tokens"), "tokens", list)
        return [TokenRecord.from_dict(d) for d in data]

    def issue_token(self, identity: str, connection: str, *, ttl_seconds: int | None = None,
                    grants: list[str] | None = None, use: str = "mcp", label: str = "") -> IssuedToken:
        """Mint a token. It is returned once and the router keeps only its record: show it, never store it here."""
        if use not in TOKEN_USES:
            raise RemoteError(f"unknown token use {use!r}", hint="one of: " + ", ".join(TOKEN_USES))
        body = _clean(identity=identity, connection=connection, ttl=ttl_seconds, grants=grants or None, use=use,
                      label=label or None)
        data = self._send("POST", "/admin/tokens", body)
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise RemoteError("the router did not return a token")
        return IssuedToken(token=token, record=TokenRecord.from_dict(data.get("record")))

    def revoke_token(self, jti: str) -> str:
        return str(self._send("POST", f"/admin/tokens/{_seg(jti)}/revoke").get("revoked", jti))

    def revocations(self) -> list[str]:
        data = self._object(self._send("GET", "/admin/revocations"), "revoked", list)
        return [str(x) for x in data]

    # -- settings (token and sign-in lifetimes) --------------------------------------------------
    def settings(self) -> list[Setting]:
        data = self._object(self._send("GET", "/admin/settings"), "settings", list)
        return [Setting.from_dict(d) for d in data]

    def set_settings(self, changes: dict[str, int | None]) -> tuple[list[Setting], list[str]]:
        """Change settings in one call (all or nothing). None puts a setting back to its default.

        Returns the settings now in effect and the keys that only take effect after a router restart."""
        reply = self._send("PUT", "/admin/settings", {"settings": changes})  # not _clean(): None means "reset" here
        listed = [Setting.from_dict(d) for d in self._object(reply, "settings", list)]
        restart = reply.get("restart_needed")
        return listed, [str(k) for k in restart] if isinstance(restart, list) else []

    # -- live logs -------------------------------------------------------------------------------
    def logs(self, *, after: int = 0, limit: int = 200, source: str | None = None, level: str | None = None,
             q: str | None = None, server: str | None = None) -> LogPage:
        params: dict[str, Any] = {"after": int(after), "limit": int(limit)}
        for k, v in (("source", source), ("level", level), ("q", q), ("server", server)):
            if v:
                params[k] = v
        qs = urllib.parse.urlencode(params)
        return LogPage.from_dict(self._send("GET", f"/admin/logs?{qs}"))

    # -- servers and keys ------------------------------------------------------------------------
    def servers(self) -> list[ConfiguredServer]:
        """The servers in servers.json (the router answers with an object keyed by name)."""
        data = self._object(self._send("GET", "/admin/servers"), "servers", dict)
        return [ConfiguredServer.from_dict(name, d) for name, d in sorted(data.items())]

    def server_config(self, server: str) -> ServerConfig:
        return ServerConfig.from_dict(server, self._send("GET", f"/admin/servers/{_seg(server)}/config"))

    def set_server(self, server: str, config: dict[str, Any]) -> ServerConfig:
        return ServerConfig.from_dict(server, self._send("PUT", f"/admin/servers/{_seg(server)}", {"config": config}))

    def remove_server(self, server: str) -> str:
        return str(self._send("DELETE", f"/admin/servers/{_seg(server)}").get("deleted", server))

    def server_action(self, server: str, action: str) -> ServerActionResult:
        reply = self._send("POST", f"/admin/servers/{_seg(server)}/action", {"action": action})
        return ServerActionResult.from_dict(server, action, reply)

    def server_log(self, server: str, *, lines: int = 200) -> ServerLog:
        qs = urllib.parse.urlencode({"lines": int(lines)})
        return ServerLog.from_dict(server, self._send("GET", f"/admin/servers/{_seg(server)}/log?{qs}"))

    def catalog(self, *, load: bool = False) -> list[CatalogServer]:
        """Every configured server with the tools it offers. With `load` the router reads servers it has not read yet
        (it starts a stopped one, as the first `describe` by anybody would)."""
        data = self._object(self._send("GET", "/admin/catalog" + ("?load=1" if load else "")), "servers", dict)
        return [CatalogServer.from_dict(name, d) for name, d in sorted(data.items())]

    def manifest(self, server: str) -> Any:
        """The upstream's own manifest document, or None for a server that has none (stdio)."""
        return self._send("GET", f"/admin/servers/{_seg(server)}/manifest").get("manifest")

    def public_key(self) -> str:
        """The PEM key an edge or an upstream uses to verify tokens and identity assertions. Needs no token."""
        return str(self._send("GET", "/admin/public-key", expect_json=False))

    # -- HTTP ------------------------------------------------------------------------------------
    def _send(self, method: str, path: str, body: dict[str, Any] | None = None, *, expect_json: bool = True) -> Any:
        headers = {"Accept": "application/json" if expect_json else "*/*", "User-Agent": f"routerctl/{__version__}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        self.debug(f"-> {method} {path}")
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                text = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raise self._http_error(e, path) from None
        except urllib.error.URLError as e:
            raise self._lost(e.reason) from None
        except (OSError, http.client.HTTPException) as e:  # timeouts and resets while reading
            raise self._lost(e) from None
        if not expect_json:
            return text
        if not text.strip():
            return {}
        try:
            parsed = json.loads(text)
        except ValueError:
            raise RemoteError(f"{path}: the reply was not JSON",
                              hint=f"it began with: {' '.join(text.split())[:80]!r}") from None
        if not isinstance(parsed, dict):
            raise RemoteError(f"{path}: expected a JSON object")
        return parsed

    @staticmethod
    def _object(reply: dict[str, Any], key: str, kind: type) -> Any:
        value = reply.get(key)
        if not isinstance(value, kind):
            raise RemoteError(f"the router's reply has no {key!r} {'list' if kind is list else 'object'}")
        return value

    # -- errors ----------------------------------------------------------------------------------
    def _http_error(self, e: urllib.error.HTTPError, path: str) -> CtlError:
        message = ""
        try:
            payload = json.loads(e.read(2000).decode("utf-8", "replace"))
            if isinstance(payload, dict):
                message = str(payload.get("error") or "")
        except Exception:  # noqa: BLE001  (a plain-text or empty body: only the status is known)
            pass
        if e.code == 401:
            return AuthError("the router refused the credentials (HTTP 401)",
                             hint=("the token may be expired or revoked: issue a new one with `python router.py auth token "
                                   "issue IDENTITY CONNECTION --use admin`, then run: routerctl login"
                                   if self.token else "no token is configured: run `routerctl login`, or set $ROUTERCTL_TOKEN"))
        if e.code == 403:
            return AuthError(message or "forbidden (HTTP 403)",
                             hint="the admin API needs a token issued with --use admin; an mcp token cannot administer")
        if e.code in (301, 302, 303, 307, 308):
            return TransportError(f"{self.base_url}{path} redirects to {e.headers.get('Location', '?')}",
                                  hint="use that URL; redirects are not followed so the token never goes elsewhere")
        if e.code == 404 and not message:
            return TransportError(f"HTTP 404 for {path}",
                                  hint="this router may predate the admin API (v3), or the URL points at something else")
        if 400 <= e.code < 500:
            return RemoteError(message or f"the router rejected the request (HTTP {e.code})")
        return TransportError(f"HTTP {e.code} from the router" + (f": {message}" if message else ""))

    def _lost(self, reason: object) -> TransportError:
        text = str(reason) or type(reason).__name__
        if isinstance(reason, TimeoutError) or "timed out" in text:
            return TransportError(f"no data from the router for {self.timeout:g}s",
                                  hint="raise it with --net-timeout SECONDS for a slow call")
        return TransportError(f"cannot reach the router at {self.base_url}: {text}",
                              hint="is it running, and is the URL right? check with: routerctl config")
