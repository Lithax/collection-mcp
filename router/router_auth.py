"""Router inbound authentication, bridge credentials, trusted-issuer JWTs, OAuth/OIDC proxies, and Admin REST API.

Handles:
- Step 3: Inbound auth (`ROUTER_AUTH=off|required`), `mcpr_` ACL tokens, and `X-Tunnel-Secret` bridge credential.
- Step 8: REST Admin API (`/admin/*` with `use="admin"` tokens), public-key endpoint, upstream manifest lookup.
- Phase 3: Trusted-issuer JWT verification (e.g. Cloudflare Worker assertions) and built-in OAuth/OIDC sign-in for
  dumb tunnels (`RouterGitHubProvider` / `RouterOIDCProxy` + `MultiAuth`) with account allowlisting and per-grant
  connection isolation.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import json
import os
import re
import secrets
import sys
import time
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx2
import jwt
from fastmcp.server.auth import AccessToken, AuthProvider, MultiAuth, TokenVerifier
from fastmcp.server.auth.providers.github import GitHubProvider
from fastmcp.server.auth.oidc_proxy import OIDCProxy
from fastmcp.server.dependencies import get_access_token
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

import rauth

INTERNAL_PREFIX = "mcpr_int_"


def slugify_connection(name: str, suffix: str = "") -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "oauth").strip()).strip("-._").lower() or "oauth"
    if suffix:
        max_base = max(1, 63 - len(suffix) - 1)
        return f"{base[:max_base]}-{suffix}"
    return base[:64]


def _jwk_key(issuer_cfg: dict[str, Any], token: str) -> Any:
    """Resolve verification key for a trusted-issuer config."""
    if issuer_cfg.get("public_key"):
        return issuer_cfg["public_key"]
    if issuer_cfg.get("public_key_file"):
        return open(os.path.expanduser(issuer_cfg["public_key_file"]), encoding="utf-8").read()
    jwks_url = issuer_cfg.get("jwks_url") or issuer_cfg.get("jwks_uri")
    if jwks_url:
        client = jwt.PyJWKClient(str(jwks_url))
        return client.get_signing_key_from_jwt(token).key
    if issuer_cfg.get("secret"):
        return issuer_cfg["secret"]
    return None


def verify_trusted_jwt(store: rauth.AuthStore, token: str) -> rauth.Principal | None:
    """Verify a JWT signed by a configured trusted issuer (e.g. temp-cf-tun Worker)."""
    issuers = store.setting("trusted_issuers") or []
    if not isinstance(issuers, list) or not issuers:
        return None
    for cfg in issuers:
        if not isinstance(cfg, dict):
            continue
        try:
            key = _jwk_key(cfg, token)
            if not key:
                continue
            algs = cfg.get("algorithms") or ["EdDSA", "RS256", "ES256"]
            kwargs: dict[str, Any] = {"algorithms": algs, "options": {"require": ["exp", "sub"]}}
            if cfg.get("issuer"):
                kwargs["issuer"] = cfg["issuer"]
            if cfg.get("audience"):
                kwargs["audience"] = cfg["audience"]
            else:
                kwargs["options"]["verify_aud"] = False
            claims = jwt.decode(token, key, **kwargs)
        except Exception:  # noqa: BLE001
            continue

        # Map claims to an allowed router identity + connection
        account_prefix = cfg.get("account_prefix", "")
        raw_account = claims.get(cfg.get("account_claim", "account"))
        if not raw_account and account_prefix:
            raw_account = f"{account_prefix}:{claims['sub']}"
        identity = None
        if raw_account:
            identity = store.identity_of_account(str(raw_account))
        if identity is None:
            id_claim = cfg.get("identity_claim", "identity")
            cand = claims.get(id_claim) or (claims["sub"] if not account_prefix else None)
            if cand and str(cand) in store.data()["identities"]:
                identity = str(cand)
        if not identity:
            return None
        conn = str(
            claims.get(cfg.get("connection_claim", "con"))
            or claims.get("connection")
            or claims.get("client_id")
            or cfg.get("default_connection")
            or "trusted"
        )
        try:
            conn = rauth.check_name(conn, "connection")
        except rauth.AuthError:
            conn = slugify_connection(conn)
        token_grants = claims.get("grants")
        if isinstance(token_grants, list):
            try:
                token_grants = rauth.check_grants(token_grants)
            except rauth.AuthError:
                return None
        else:
            token_grants = None
        who = store.principal(identity, conn, token_grants=token_grants, token_id=claims.get("jti"))
        if who is not None:
            return who
    return None


def principal_to_access_token(
    who: rauth.Principal, raw_token: str, *, issuer: str = rauth.ISSUER, extra_claims: dict[str, Any] | None = None
) -> AccessToken:
    claims = {
        "iss": issuer,
        "router_identity": who.identity,
        "router_connection": who.connection,
        "router_layers": [list(layer) for layer in who.layers],
        "router_profile": who.profile,
        "router_token_id": who.token_id,
        **(extra_claims or {}),
    }
    return AccessToken(
        token=raw_token,
        client_id=who.key,
        scopes=["mcp"],
        claims=claims,
    )


def principal_from_access_token(store: rauth.AuthStore, token: AccessToken | None) -> rauth.Principal | None:
    """Resolve live Principal from FastMCP AccessToken (ACL, internal bridge, or OAuth)."""
    if token is None:
        return None
    claims = token.claims or {}
    identity = claims.get("router_identity")
    conn = claims.get("router_connection")
    if identity and conn:
        if claims.get("bridge_owner") and identity not in store.data()["identities"]:
            return rauth.Principal(identity, conn, (("*",),), token_id=claims.get("router_token_id"))
        layers = claims.get("router_layers")
        # ACL tokens store optional token-level grants as the last narrowing layer (when len > identity+conn)
        tok_id = claims.get("router_token_id")
        token_grants = None
        if tok_id and tok_id in store.data()["tokens"]:
            rec = store.data()["tokens"][tok_id]
            if rec.get("revoked") or rec["expires"] <= time.time():
                return None
            token_grants = rec.get("grants")
        elif isinstance(layers, list) and len(layers) > 2:
            token_grants = list(layers[-1])
        return store.principal(identity, conn, token_grants=token_grants, token_id=tok_id)
    return None


class InternalTokenRegistry:
    """Short-lived in-process tokens injected ONLY by BridgeAuthMiddleware."""

    def __init__(self) -> None:
        self._tokens: dict[str, tuple[float, rauth.Principal]] = {}

    def mint(self, who: rauth.Principal, ttl: float = 10.0) -> str:
        now = time.monotonic()
        for k in [k for k, (exp, _) in self._tokens.items() if exp <= now]:
            del self._tokens[k]
        tok = INTERNAL_PREFIX + secrets.token_urlsafe(32)
        self._tokens[tok] = (now + ttl, who)
        return tok

    def resolve(self, tok: str) -> rauth.Principal | None:
        item = self._tokens.get(tok)
        if item is None:
            return None
        exp, who = item
        if exp <= time.monotonic():
            self._tokens.pop(tok, None)
            return None
        return who


class RouterTokenVerifier(TokenVerifier):
    """Validates internal bridge tokens, router ACL tokens (`mcpr_`), and configured trusted-issuer JWTs."""

    def __init__(
        self,
        store: rauth.AuthStore,
        internal_tokens: InternalTokenRegistry,
        *,
        base_url: str | None = None,
    ) -> None:
        super().__init__(base_url=base_url)
        self.store = store
        self.internal_tokens = internal_tokens

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token:
            return None
        if token.startswith(INTERNAL_PREFIX):
            who = self.internal_tokens.resolve(token)
            if who is None:
                return None
            extra = {"bridge_owner": True} if who.identity not in self.store.data()["identities"] else None
            return principal_to_access_token(who, token, extra_claims=extra)
        if token.startswith(rauth.TOKEN_PREFIX):
            who = self.store.authenticate(token, use="mcp")
            if who is not None:
                return principal_to_access_token(who, token)
            return None
        who = verify_trusted_jwt(self.store, token)
        if who is not None:
            return principal_to_access_token(who, token, issuer="trusted")
        return None


class RouterAuthProvider(AuthProvider):
    """AuthProvider used when router validates tokens/bridges without running its own OAuth server."""

    def __init__(
        self,
        store: rauth.AuthStore,
        internal_tokens: InternalTokenRegistry,
        *,
        base_url: str | None = None,
    ) -> None:
        super().__init__(base_url=base_url)
        self._verifier = RouterTokenVerifier(store, internal_tokens, base_url=base_url)

    async def verify_token(self, token: str) -> AccessToken | None:
        return await self._verifier.verify_token(token)


class BridgeAuthMiddleware:
    """ASGI middleware enforcing bridge credentials (`X-Tunnel-Secret` / trusted `X-Identity-Assertion`)
    before FastMCP's Bearer auth middleware runs.

    - Strips any client-supplied internal token prefix (`mcpr_int_`) so external callers can never impersonate it.
    - When `X-Identity-Assertion` verifies against a configured trusted issuer (and optional `X-Tunnel-Secret`
      matches if configured), injects an ephemeral internal Bearer token for that principal.
    - Otherwise, when `X-Tunnel-Secret` matches `ROUTER_TUNNEL_SECRET` (or settings `tunnel_secret`) and no
      Authorization header is present, injects an ephemeral internal Bearer token for the configured bridge owner
      (`ROUTER_BRIDGE_IDENTITY` / `ROUTER_BRIDGE_CONNECTION`, default `owner`/`tunnel`).
    """

    def __init__(
        self,
        app: Any,
        *,
        store: rauth.AuthStore,
        internal_tokens: InternalTokenRegistry,
        tunnel_secret_fn: Callable[[], str],
        auth_mode_fn: Callable[[], str],
        bridge_identity: str = "owner",
        bridge_connection: str = "tunnel",
    ) -> None:
        self.app = app
        self.store = store
        self.internal_tokens = internal_tokens
        self.tunnel_secret_fn = tunnel_secret_fn
        self.auth_mode_fn = auth_mode_fn
        self.bridge_identity = bridge_identity
        self.bridge_connection = bridge_connection

    def _replace_auth_header(self, scope: dict[str, Any], new_bearer: str) -> dict[str, Any]:
        headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"authorization"]
        headers.append((b"authorization", f"Bearer {new_bearer}".encode("latin-1")))
        return {**scope, "headers": headers}

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        # Strip forged internal tokens on inbound requests
        raw_headers = list(scope.get("headers", []))
        auth_val = ""
        tunnel_val = ""
        assertion_val = ""
        for k, v in raw_headers:
            kl = k.lower()
            if kl == b"authorization":
                auth_val = v.decode("latin-1", "replace")
            elif kl == b"x-tunnel-secret":
                tunnel_val = v.decode("latin-1", "replace")
            elif kl == b"x-identity-assertion":
                assertion_val = v.decode("latin-1", "replace")

        if INTERNAL_PREFIX in auth_val:
            cleaned = [(k, v) for k, v in raw_headers if k.lower() != b"authorization"]
            scope = {**scope, "headers": cleaned}
            auth_val = ""

        if self.auth_mode_fn() != "off" and scope.get("type") == "http":
            path = scope.get("path", "")
            # Only inject bridge tokens on MCP paths when no explicit Bearer token is supplied (or trusted assertion)
            if path.startswith("/mcp"):
                expected_secret = self.tunnel_secret_fn()
                secret_ok = bool(expected_secret) and bool(tunnel_val) and hmac.compare_digest(tunnel_val, expected_secret)
                if assertion_val:
                    if expected_secret and not secret_ok and self.store.setting("require_tunnel_secret_for_assertion"):
                        pass
                    else:
                        who = verify_trusted_jwt(self.store, assertion_val)
                        if who is not None:
                            tok = self.internal_tokens.mint(who)
                            scope = self._replace_auth_header(scope, tok)
                            await self.app(scope, receive, send)
                            return
                if secret_ok and not auth_val:
                    bid = os.environ.get("ROUTER_BRIDGE_IDENTITY", self.bridge_identity)
                    bcon = os.environ.get("ROUTER_BRIDGE_CONNECTION", self.bridge_connection)
                    who = self.store.principal(bid, bcon)
                    if who is None:
                        if bid not in self.store.data()["identities"]:
                            who = rauth.Principal(bid, bcon, (("*",),))
                    if who is not None:
                        tok = self.internal_tokens.mint(who)
                        scope = self._replace_auth_header(scope, tok)
        await self.app(scope, receive, send)


# --------------------------------------------------------------------------
# Built-in OAuth/OIDC for dumb tunnels (Phase 3)
# --------------------------------------------------------------------------
def _enrich_oauth_token(
    store: rauth.AuthStore, validated: AccessToken, account: str, default_prefix: str
) -> AccessToken | None:
    identity = store.identity_of_account(account)
    if not identity:
        return None
    claims = dict(validated.claims or {})
    # Keep per-consent connection isolation: derive from client metadata / grant / sub
    up_claims = claims.get("upstream_claims") or {}
    raw_con = (
        up_claims.get("router_connection")
        or claims.get("router_connection")
        or claims.get("azp")
        or claims.get("client_id")
        or validated.client_id
    )
    digest = hashlib.sha256(f"{account}:{raw_con}".encode("utf-8")).hexdigest()[:6]
    conn_name = slugify_connection(f"{default_prefix}-{digest}")
    # Auto-create connection entry on first OAuth sign-in if identity exists and connection doesn't
    ident_data = store.data()["identities"].get(identity, {})
    if conn_name not in ident_data.get("connections", {}):
        try:
            store.set_connection(identity, conn_name)
        except rauth.AuthError:
            pass
    who = store.principal(identity, conn_name)
    if who is None:
        return None
    return validated.model_copy(
        update={
            "client_id": who.key,
            "claims": {
                **claims,
                "sub": identity,
                "account": account,
                "router_identity": who.identity,
                "router_connection": who.connection,
                "router_layers": [list(layer) for layer in who.layers],
                "router_profile": who.profile,
            },
        }
    )


class RouterGitHubProvider(GitHubProvider):
    """GitHub OAuth provider enforcing router's account allowlist and per-connection separation."""

    def __init__(self, *, store: rauth.AuthStore, **kwargs: Any) -> None:
        self._router_store = store
        super().__init__(**kwargs)

    async def load_access_token(self, token: str) -> AccessToken | None:
        validated = await super().load_access_token(token)
        if validated is None:
            return None
        claims = validated.claims or {}
        sub = claims.get("sub") or claims.get("id") or validated.client_id
        if not sub:
            return None
        return _enrich_oauth_token(self._router_store, validated, f"github:{sub}", "github")


class RouterOIDCProxy(OIDCProxy):
    """Generic OIDC provider enforcing router's account allowlist and per-connection separation."""

    def __init__(self, *, store: rauth.AuthStore, account_prefix: str = "oidc", **kwargs: Any) -> None:
        self._router_store = store
        self._account_prefix = account_prefix
        super().__init__(**kwargs)

    async def load_access_token(self, token: str) -> AccessToken | None:
        validated = await super().load_access_token(token)
        if validated is None:
            return None
        claims = validated.claims or {}
        sub = claims.get("sub") or claims.get("email") or validated.client_id
        if not sub:
            return None
        return _enrich_oauth_token(self._router_store, validated, f"{self._account_prefix}:{sub}", self._account_prefix)


def oauth_lifetime_kwargs(store: rauth.AuthStore, provider: type) -> dict[str, int]:
    """The lifetimes of the router's own sign-in, from the settings (`auth settings`, PUT /admin/settings).

    The router has to keep its connections alive on its own behind a dumb tunnel, so these are the same knobs the
    Cloudflare worker has (ACCESS_TOKEN_TTL_SECONDS, GRANT_LIFETIME_DAYS). A setting that is not set is not passed, so
    FastMCP's own defaults apply; one that this FastMCP version does not know is skipped with a note instead of a crash.
    """
    wanted: dict[str, int] = {}
    seconds = store.setting("oauth_access_ttl_seconds")
    if seconds:
        wanted["fastmcp_access_token_expiry_seconds"] = int(seconds)
    grant_days = store.setting("oauth_grant_days")
    if grant_days:
        wanted["fallback_refresh_token_expiry_seconds"] = int(grant_days) * 86400
    registration_days = store.setting("oauth_registration_days")
    if registration_days:
        wanted["client_registration_ttl_seconds"] = int(registration_days) * 86400
    known = inspect.signature(provider.__init__).parameters
    for name in [n for n in wanted if n not in known]:
        print(f"[router] this FastMCP does not support {name}: that sign-in lifetime setting is ignored", file=sys.stderr)
        del wanted[name]
    return wanted


def build_auth_provider(
    store: rauth.AuthStore, internal_tokens: InternalTokenRegistry, auth_mode: str
) -> AuthProvider | None:
    """Create FastMCP AuthProvider based on auth_mode and auth.json settings."""
    if auth_mode == "off":
        return None
    base_url = store.setting("base_url") or os.environ.get("ROUTER_BASE_URL") or None
    verifier = RouterTokenVerifier(store, internal_tokens, base_url=base_url)

    oauth_cfg = store.setting("oauth") or {}
    if isinstance(oauth_cfg, dict) and base_url:
        gh = oauth_cfg.get("github")
        if isinstance(gh, dict) and gh.get("client_id") and gh.get("client_secret"):
            gh_provider = RouterGitHubProvider(
                store=store,
                client_id=gh["client_id"],
                client_secret=os.path.expandvars(str(gh["client_secret"])),
                base_url=base_url,
                allowed_client_redirect_uris=gh.get("allowed_client_redirect_uris"),
                **oauth_lifetime_kwargs(store, GitHubProvider),
            )
            return MultiAuth(server=gh_provider, verifiers=[verifier], base_url=base_url)
        oidc = oauth_cfg.get("oidc")
        if isinstance(oidc, dict) and oidc.get("config_url") and oidc.get("client_id"):
            oidc_provider = RouterOIDCProxy(
                store=store,
                account_prefix=oidc.get("account_prefix", "oidc"),
                config_url=oidc["config_url"],
                client_id=oidc["client_id"],
                client_secret=os.path.expandvars(str(oidc["client_secret"])) if oidc.get("client_secret") else None,
                base_url=base_url,
                audience=oidc.get("audience"),
                allowed_client_redirect_uris=oidc.get("allowed_client_redirect_uris"),
                **oauth_lifetime_kwargs(store, OIDCProxy),
            )
            return MultiAuth(server=oidc_provider, verifiers=[verifier], base_url=base_url)

    return RouterAuthProvider(store, internal_tokens, base_url=base_url)


def current_principal(store: rauth.AuthStore, auth_mode: str) -> rauth.Principal | None:
    """Get the active Principal for the current MCP request.

    - In `auth_mode == 'off'`, returns `rauth.ANONYMOUS` (full access, local/local).
    - In `auth_mode == 'required'`, looks up FastMCP AccessToken and resolves live from `store`.
      Returns None if unauthenticated or revoked/disabled.
    """
    if auth_mode == "off":
        return rauth.ANONYMOUS
    return principal_from_access_token(store, get_access_token())


# --------------------------------------------------------------------------
# Admin REST API & Public Key / Manifest endpoints (Step 8)
# --------------------------------------------------------------------------
def _bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    scheme, _, rest = auth.partition(" ")
    if scheme.lower() == "bearer" and rest.strip():
        return rest.strip()
    return None


async def _read_json(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON object expected")
    return data


def _origin_manifest_url(server_url: str) -> str:
    parsed = urlparse(server_url)
    return f"{parsed.scheme}://{parsed.netloc}/.well-known/mcp-manifest.json"


def _expand_headers(headers: Any) -> dict[str, str]:
    if not isinstance(headers, dict):
        return {}
    return {str(k): os.path.expandvars(str(v)) for k, v in headers.items()}


def make_admin_routes(
    store: rauth.AuthStore,
    *,
    auth_mode_fn: Callable[[], str],
    load_config_fn: Callable[[], dict[str, dict[str, Any]]],
    event_log: Any | None = None,
    webhooks: Any | None = None,
    on_policy_change: Callable[[], Any] | None = None,
    catalog_fn: Callable[[bool], Awaitable[dict[str, Any]]] | None = None,
    logs_fn: Callable[..., dict[str, Any]] | None = None,
    server_status_fn: Callable[[], dict[str, Any]] | None = None,
    server_config_fn: Callable[[str], dict[str, Any]] | None = None,
    save_server_fn: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    delete_server_fn: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
    server_action_fn: Callable[[str, str], Awaitable[dict[str, Any]]] | None = None,
    server_log_fn: Callable[[str, int], dict[str, Any]] | None = None,
) -> list[Route]:
    """Build Starlette routes for `/.well-known/router-public-key` and `/admin/*`."""

    reserved_tools = {
        "open",
        "list_servers",
        "describe",
        "call",
        "expose",
        "hide",
        "list_tools",
        "describe_tool",
        "call_tool",
        "restart_server",
        "forward",
        "read_skill",
    }

    def _require_admin(request: Request, action: str = "write") -> rauth.Principal | JSONResponse:
        # Always a use="admin" token, ROUTER_AUTH=off included: these routes edit the auth store, and a token minted
        # anonymously while auth is off would still be valid after the switch to `required`.
        # Bootstrap offline: python router.py auth token issue <identity> <connection> --use admin
        tok = _bearer(request)
        if not tok:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        who = store.authenticate(tok, use="admin")
        if who is None or not who.allows("admin", action):
            return JSONResponse({"error": "forbidden: requires admin token"}, status_code=403)
        return who

    async def public_key_pem(request: Request) -> PlainTextResponse:
        return PlainTextResponse(store.public_key(), media_type="application/x-pem-file")

    async def list_identities(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        return JSONResponse({"identities": store.data()["identities"]})

    async def put_identity(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        name = request.path_params["name"]
        try:
            body = await _read_json(request)
            item = store.set_identity(
                name,
                grants=body.get("grants"),
                accounts=body.get("accounts"),
                disabled=body.get("disabled"),
                icon=body["icon"] if "icon" in body else rauth._UNSET,
            )
            if on_policy_change is not None:
                on_policy_change()
            if event_log is not None:
                for conn in item.get("connections", {}):
                    event_log.emit("tool_refresh", connection=f"{name}/{conn}", reason="identity_updated")
            return JSONResponse({"identity": name, **item})
        except (rauth.AuthError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def delete_identity(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        name = request.path_params["name"]
        try:
            conns = list(store.data()["identities"].get(name, {}).get("connections", {}))
            store.remove_identity(name)
            if on_policy_change is not None:
                on_policy_change()
            if event_log is not None:
                for conn in conns:
                    event_log.emit("tool_refresh", connection=f"{name}/{conn}", reason="identity_removed")
            if webhooks is not None:
                asyncio.create_task(webhooks.push_revocations())
            return JSONResponse({"deleted": name})
        except rauth.AuthError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

    async def put_connection(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        identity = request.path_params["identity"]
        name = request.path_params["name"]
        try:
            body = await _read_json(request)
            item = store.set_connection(
                identity,
                name,
                grants=body.get("grants"),
                profile=body.get("profile"),
                disabled=body.get("disabled"),
                group=body["group"] if "group" in body else rauth._UNSET,
                icon=body["icon"] if "icon" in body else rauth._UNSET,
            )
            if on_policy_change is not None:
                on_policy_change()
            if event_log is not None:
                event_log.emit("tool_refresh", connection=f"{identity}/{name}", reason="connection_updated")
            return JSONResponse({"identity": identity, "connection": name, **item})
        except (rauth.AuthError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def list_profiles(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        return JSONResponse({"profiles": store.data()["profiles"]})

    async def put_profile(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        name = request.path_params["name"]
        try:
            body = await _read_json(request)
            aliases = body.get("alias")
            if isinstance(aliases, dict):
                for short in aliases:
                    if short in reserved_tools:
                        return JSONResponse(
                            {"error": f"profile '{name}' alias '{short}' collides with a router meta-tool"},
                            status_code=400,
                        )
            item = store.set_profile(
                name,
                expose=body.get("expose"),
                exposable=body.get("exposable"),
                alias=aliases,
                auto_expose=body.get("auto_expose"),
                alias_expose=body.get("alias_expose"),
                icon=body["icon"] if "icon" in body else rauth._UNSET,
            )
            if on_policy_change is not None:
                on_policy_change()
            if event_log is not None:
                # Notify every connection using this profile
                for ident_name, ident in store.data()["identities"].items():
                    for conn_name, c in ident.get("connections", {}).items():
                        if c.get("profile") == name:
                            event_log.emit("tool_refresh", connection=f"{ident_name}/{conn_name}", reason="profile_updated")
            return JSONResponse({"profile": name, **item})
        except (rauth.AuthError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def list_tokens(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        return JSONResponse({"tokens": store.tokens()})

    async def create_token(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        try:
            body = await _read_json(request)
            ttl = body.get("ttl")  # not sent: the router's default_ttl_days setting
            ask = {} if ttl is None else {"ttl": int(ttl)}
            token, record = store.issue(
                body["identity"],
                body["connection"],
                grants=body.get("grants"),
                use=body.get("use", "mcp"),
                label=body.get("label", ""),
                **ask,
            )
            return JSONResponse({"token": token, "record": record}, status_code=201)
        except KeyError as e:
            return JSONResponse({"error": f"missing field {e}"}, status_code=400)
        except (rauth.AuthError, ValueError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def revoke_token(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        jti = request.path_params["jti"]
        try:
            store.revoke(jti)
            if event_log is not None:
                event_log.emit("token_revoked", jti=jti)
            if webhooks is not None:
                asyncio.create_task(webhooks.push_revocations())
            return JSONResponse({"revoked": jti})
        except rauth.AuthError as e:
            return JSONResponse({"error": str(e)}, status_code=404)

    async def list_revocations(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        return JSONResponse({"revoked": store.revocations()})

    async def get_settings(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        return JSONResponse({"settings": store.settings_view()})

    async def put_settings(request: Request) -> JSONResponse:
        """Body: {"settings": {key: whole number | null}}; null puts the key back to its default. All or nothing."""
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        try:
            body = await _read_json(request)
            changes = body.get("settings")
            if not isinstance(changes, dict):
                return JSONResponse({"error": 'send {"settings": {"max_ttl_days": 90}}'}, status_code=400)
            restart = store.set_settings(changes)
            return JSONResponse({"settings": store.settings_view(), "restart_needed": restart})
        except (rauth.AuthError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def get_logs(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        if logs_fn is None:
            return JSONResponse({"error": "this router does not expose live logs"}, status_code=404)
        try:
            after = int(request.query_params.get("after", "0") or 0)
            limit = int(request.query_params.get("limit", "200") or 200)
        except ValueError:
            return JSONResponse({"error": "after and limit must be integers"}, status_code=400)
        data = logs_fn(
            after=after,
            limit=limit,
            source=request.query_params.get("source") or None,
            level=request.query_params.get("level") or None,
            q=request.query_params.get("q") or None,
            server=request.query_params.get("server") or None,
        )
        return JSONResponse(data)

    async def list_servers(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        if server_status_fn is not None:
            return JSONResponse({"servers": server_status_fn()})
        out = {}
        for name, cfg in sorted(load_config_fn().items()):
            out[name] = {
                "transport": "http" if "url" in cfg else "stdio",
                "description": cfg.get("description", ""),
                "disabled": bool(cfg.get("disabled")),
                "notices": bool(cfg.get("notices")),
                "skills": bool(cfg.get("skills")),
            }
        return JSONResponse({"servers": out})

    async def get_server_config(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        if server_config_fn is None:
            return JSONResponse({"error": "this router does not expose server config editing"}, status_code=404)
        name = request.path_params["name"]
        try:
            return JSONResponse(server_config_fn(name))
        except KeyError as e:
            return JSONResponse({"error": str(e).strip("'")}, status_code=404)

    async def put_server(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        if save_server_fn is None:
            return JSONResponse({"error": "this router does not support editing servers.json"}, status_code=404)
        name = request.path_params["name"]
        try:
            body = await _read_json(request)
            entry = body.get("config") if isinstance(body.get("config"), dict) else body
            result = await save_server_fn(name, entry)
            return JSONResponse(result)
        except (rauth.AuthError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def delete_server(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        if delete_server_fn is None:
            return JSONResponse({"error": "this router does not support deleting servers"}, status_code=404)
        name = request.path_params["name"]
        try:
            return JSONResponse(await delete_server_fn(name))
        except KeyError as e:
            return JSONResponse({"error": str(e).strip("'")}, status_code=404)

    async def server_action(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        if server_action_fn is None:
            return JSONResponse({"error": "this router does not support server actions"}, status_code=404)
        name = request.path_params["name"]
        try:
            body = await _read_json(request)
            action = str(body.get("action") or "")
            return JSONResponse(await server_action_fn(name, action))
        except KeyError as e:
            return JSONResponse({"error": str(e).strip("'")}, status_code=404)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def get_server_log(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        if server_log_fn is None:
            return JSONResponse({"error": "this router does not expose server logs"}, status_code=404)
        name = request.path_params["name"]
        try:
            lines = int(request.query_params.get("lines", "200") or 200)
        except ValueError:
            return JSONResponse({"error": "lines must be an integer"}, status_code=400)
        try:
            return JSONResponse(server_log_fn(name, lines))
        except KeyError as e:
            return JSONResponse({"error": str(e).strip("'")}, status_code=404)

    async def list_connections(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        return JSONResponse({"connections": store.connections()})

    async def list_groups(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        return JSONResponse({"groups": store.groups()})

    async def put_group(request: Request) -> JSONResponse:
        auth = _require_admin(request, "write")
        if isinstance(auth, JSONResponse):
            return auth
        name = request.path_params["name"]
        try:
            body = await _read_json(request)
            item = store.set_group(
                name,
                icon=body["icon"] if "icon" in body else rauth._UNSET,
            )
            return JSONResponse({"group": name, **item})
        except (rauth.AuthError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    async def get_catalog(request: Request) -> JSONResponse:
        """Every configured server with the tools it offers, for pickers (grants, aliases, expose lists)."""
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        if catalog_fn is None:
            return JSONResponse({"error": "this router has no tool catalog"}, status_code=404)
        refresh = request.query_params.get("load", "").lower() in ("1", "true", "yes")
        try:
            return JSONResponse({"servers": await catalog_fn(refresh)})
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": f"catalog failed: {e}"}, status_code=502)

    async def server_manifest(request: Request) -> JSONResponse:
        auth = _require_admin(request, "read")
        if isinstance(auth, JSONResponse):
            return auth
        name = request.path_params["name"]
        cfg = load_config_fn().get(name)
        if cfg is None:
            return JSONResponse({"error": f"unknown server '{name}'"}, status_code=404)
        url = cfg.get("manifest_url") or (_origin_manifest_url(cfg["url"]) if "url" in cfg else None)
        if not url:
            return JSONResponse({"server": name, "manifest": None, "note": "stdio server has no manifest URL"})
        try:
            headers = _expand_headers(cfg.get("headers"))
            async with httpx2.AsyncClient(timeout=5.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code != 200:
                    return JSONResponse({"error": f"upstream returned HTTP {resp.status_code}"}, status_code=502)
                return JSONResponse({"server": name, "manifest": resp.json()})
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": f"manifest fetch failed: {e}"}, status_code=502)

    return [
        Route("/.well-known/router-public-key", public_key_pem, methods=["GET"]),
        Route("/admin/public-key", public_key_pem, methods=["GET"]),
        Route("/admin/identities", list_identities, methods=["GET"]),
        Route("/admin/identities/{name}", put_identity, methods=["PUT"]),
        Route("/admin/identities/{name}", delete_identity, methods=["DELETE"]),
        Route("/admin/identities/{identity}/connections/{name}", put_connection, methods=["PUT"]),
        Route("/admin/connections", list_connections, methods=["GET"]),
        Route("/admin/groups", list_groups, methods=["GET"]),
        Route("/admin/groups/{name}", put_group, methods=["PUT"]),
        Route("/admin/catalog", get_catalog, methods=["GET"]),
        Route("/admin/profiles", list_profiles, methods=["GET"]),
        Route("/admin/profiles/{name}", put_profile, methods=["PUT"]),
        Route("/admin/tokens", list_tokens, methods=["GET"]),
        Route("/admin/tokens", create_token, methods=["POST"]),
        Route("/admin/tokens/{jti}/revoke", revoke_token, methods=["POST"]),
        Route("/admin/revocations", list_revocations, methods=["GET"]),
        Route("/admin/settings", get_settings, methods=["GET"]),
        Route("/admin/settings", put_settings, methods=["PUT"]),
        Route("/admin/logs", get_logs, methods=["GET"]),
        Route("/admin/servers", list_servers, methods=["GET"]),
        Route("/admin/servers/{name}", put_server, methods=["PUT"]),
        Route("/admin/servers/{name}", delete_server, methods=["DELETE"]),
        Route("/admin/servers/{name}/config", get_server_config, methods=["GET"]),
        Route("/admin/servers/{name}/action", server_action, methods=["POST"]),
        Route("/admin/servers/{name}/log", get_server_log, methods=["GET"]),
        Route("/admin/servers/{name}/manifest", server_manifest, methods=["GET"]),
    ]
