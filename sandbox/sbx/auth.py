"""Router identity assertion verification and per-request caller context for sandbox-mcp."""

from __future__ import annotations

import contextlib
import contextvars
import os
from dataclasses import dataclass
from typing import Any, Iterator

import jwt

from .errors import SbxError

ROUTER_ISSUER = "mcp-router"


@dataclass(frozen=True)
class Caller:
    identity: str = "local"
    connection: str = "local"
    handle: str | None = None
    profile: str | None = None
    authenticated: bool = False

    @property
    def conn_key(self) -> str:
        return f"{self.identity}/{self.connection}"

    @property
    def log_tag(self) -> str:
        if not self.authenticated:
            return "-"
        if self.handle and len(self.handle) >= 9:
            return f"{self.connection}:{self.handle[3:9]}"
        return self.connection


LOCAL_CALLER = Caller()
_ACTIVE: contextvars.ContextVar[Caller] = contextvars.ContextVar("sbx_caller", default=LOCAL_CALLER)


def current_caller() -> Caller:
    return _ACTIVE.get()


@contextlib.contextmanager
def activate(caller: Caller) -> Iterator[Caller]:
    tok = _ACTIVE.set(caller)
    try:
        yield caller
    finally:
        _ACTIVE.reset(tok)


def load_public_key(cfg_server: Any) -> str | None:
    """Resolve the router's Ed25519 public key from config or environment."""
    inline = (getattr(cfg_server, "router_public_key", "") or os.environ.get("SANDBOX_ROUTER_PUBLIC_KEY", "")).strip()
    if inline:
        return inline.replace("\\n", "\n")
    path = (
        getattr(cfg_server, "router_public_key_file", "") or os.environ.get("SANDBOX_ROUTER_PUBLIC_KEY_FILE", "")
    ).strip()
    if path:
        with open(os.path.expanduser(path), encoding="utf-8") as fh:
            return fh.read().strip()
    return None


def verify_assertion(token: str, public_key: str, audience: str) -> Caller:
    """Verify a short-lived signed `X-Router-Identity` assertion JWT from mcp-router."""
    try:
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["EdDSA"],
            audience=audience,
            issuer=ROUTER_ISSUER,
            options={"require": ["exp", "jti", "sub"]},
        )
    except jwt.InvalidTokenError as e:
        raise SbxError(f"invalid or expired router identity assertion ({type(e).__name__})") from None
    if claims.get("typ") != "identity":
        raise SbxError("invalid router identity assertion type")
    sub = str(claims.get("sub") or "").strip()
    con = str(claims.get("con") or "default").strip()
    if not sub:
        raise SbxError("router identity assertion missing subject")
    handle = claims.get("handle")
    profile = claims.get("profile")
    return Caller(
        identity=sub,
        connection=con,
        handle=str(handle) if handle else None,
        profile=str(profile) if profile else None,
        authenticated=True,
    )


def extract_token_from_context(req_ctx: Any) -> str | None:
    """Pull `X-Router-Identity` header (HTTP) or `_meta['router_identity']` (stdio) from MCP RequestContext."""
    if req_ctx is None:
        return None
    req = getattr(req_ctx, "request", None)
    if req is not None:
        headers = getattr(req, "headers", None)
        if headers is not None:
            val = headers.get("x-router-identity") or headers.get("X-Router-Identity")
            if val:
                return str(val).strip()
    meta = getattr(req_ctx, "meta", None)
    if meta is not None:
        if isinstance(meta, dict):
            val = meta.get("router_identity")
            if val:
                return str(val).strip()
        val = getattr(meta, "router_identity", None)
        if val:
            return str(val).strip()
        extra = getattr(meta, "model_extra", None)
        if isinstance(extra, dict) and extra.get("router_identity"):
            return str(extra["router_identity"]).strip()
    return None


def resolve_caller(req_ctx: Any, cfg_server: Any) -> Caller:
    """Authenticate the caller for one MCP tool call, respecting `require_assertion` and public key."""
    pub = load_public_key(cfg_server)
    tok = extract_token_from_context(req_ctx)
    req_required = bool(getattr(cfg_server, "require_assertion", False))
    if tok:
        if not pub:
            raise SbxError("router identity assertion was sent, but [server] router_public_key is not configured")
        aud = str(getattr(cfg_server, "router_audience", "") or getattr(cfg_server, "name", "sandbox"))
        return verify_assertion(tok, pub, aud)
    if req_required:
        raise SbxError("router identity assertion is required (call must come through the authenticated router)")
    return LOCAL_CALLER
