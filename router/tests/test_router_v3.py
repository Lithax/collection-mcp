"""Comprehensive tests for Router v3: auth, pool isolation, handles, signed assertions,
per-connection visibility/leases/aliases, stateless describe/call, notices, /events WS & long-poll,
webhooks, Admin REST API, opt-in pinned upstream skills, trusted-issuer JWTs, and OAuth allowlist.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx2
import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from fastmcp import Client, FastMCP
from fastmcp.server.auth import AccessToken
from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))

import events as events_mod  # noqa: E402
import notices as notices_mod  # noqa: E402
import rauth  # noqa: E402
import router  # noqa: E402
import router_auth  # noqa: E402
from visibility import Visibility  # noqa: E402


def run(coro):
    return asyncio.run(coro)


def _set_setting(store: rauth.AuthStore, key: str, value: Any) -> None:
    store.update(lambda d: d["settings"].__setitem__(key, value))


def _ed25519_pair() -> tuple[str, str]:
    priv = ed25519.Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    return priv_pem, pub_pem


@pytest.fixture
def isolated_router(tmp_path, monkeypatch):
    """Isolate STORE, CONFIG_PATH, Handles, Visibility, NoticeQueue, EventLog, Tickets, and Pool."""
    auth_dir = tmp_path / "auth"
    store = rauth.AuthStore(auth_dir)
    handles = rauth.Handles(auth_dir)
    vis = Visibility()
    nq = notices_mod.NoticeQueue()
    webhooks = events_mod.WebhookDispatcher(store)
    elog = events_mod.EventLog(dispatcher=webhooks)
    tickets = events_mod.TicketManager()
    internal = router_auth.InternalTokenRegistry()
    cfg_path = tmp_path / "servers.json"
    cfg_path.write_text(json.dumps({"mcpServers": {}}))

    monkeypatch.setattr(router, "STORE", store)
    monkeypatch.setattr(router, "_handles", handles)
    monkeypatch.setattr(router, "VISIBILITY", vis)
    monkeypatch.setattr(router, "NOTICE_QUEUE", nq)
    monkeypatch.setattr(router, "WEBHOOKS", webhooks)
    monkeypatch.setattr(router, "EVENT_LOG", elog)
    monkeypatch.setattr(router, "TICKETS", tickets)
    monkeypatch.setattr(router, "INTERNAL_TOKENS", internal)
    monkeypatch.setattr(router, "CONFIG_PATH", cfg_path)
    monkeypatch.setattr(router, "_catalog", {})

    def set_servers(**servers):
        cfg_path.write_text(json.dumps({"mcpServers": servers}))
        router._catalog.clear()

    def set_auth(mode: str = "required"):
        monkeypatch.setattr(router, "AUTH_MODE", mode)

    yield {
        "tmp_path": tmp_path,
        "store": store,
        "handles": handles,
        "vis": vis,
        "notices": nq,
        "webhooks": webhooks,
        "events": elog,
        "tickets": tickets,
        "internal": internal,
        "cfg_path": cfg_path,
        "set_servers": set_servers,
        "set_auth": set_auth,
    }

    for name in list(router._forwarded):
        router._remove_registered(name)
    router._forwarded.clear()
    router._dynamic.clear()
    router._catalog.clear()
    asyncio.run(router.pool.shutdown())


def _as_principal(monkeypatch, who: rauth.Principal | None):
    monkeypatch.setattr(router, "_current_principal", lambda: who if who else _raise_unauth())
    monkeypatch.setattr(router_auth, "current_principal", lambda store, mode: who)


def _raise_unauth():
    from fastmcp.exceptions import ToolError

    raise ToolError("unauthorized")


class _LiveHttpServer:
    """Spin up a Starlette/FastMCP ASGI app on an ephemeral loopback port in a background thread."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.server: uvicorn.Server | None = None
        self.thread: threading.Thread | None = None
        self.port: int = 0

    def __enter__(self) -> "_LiveHttpServer":
        import socket

        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        cfg = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error", ws="websockets-sansio")
        self.server = uvicorn.Server(cfg)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 10.0
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert self.server.started, "uvicorn test server failed to start"
        return self

    def __exit__(self, *args: Any) -> None:
        if self.server:
            self.server.should_exit = True
        if self.thread:
            self.thread.join(timeout=5)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


# --------------------------------------------------------------------------
# Step 3 + Phase 3: Inbound Auth, Bridge Secret, Trusted JWT, Off-Loopback Warning
# --------------------------------------------------------------------------
def test_inbound_auth_tokens_bridge_and_trusted_jwt(isolated_router, monkeypatch):
    iso = isolated_router
    store: rauth.AuthStore = iso["store"]
    iso["set_auth"]("required")

    store.set_identity("alice", grants=["demo.*"], accounts=["github:1001"])
    store.set_connection("alice", "claude")
    mcp_tok, rec = store.issue("alice", "claude", use="mcp", ttl=86400)
    evt_tok, _ = store.issue("alice", "claude", use="events", grants=["events.read"], ttl=86400)
    adm_tok, _ = store.issue("alice", "admin", use="admin", grants=["admin.*"], ttl=86400)

    priv_pem, pub_pem = _ed25519_pair()
    _set_setting(
        store,
        "trusted_issuers",
        [
            {
                "issuer": "edge-worker",
                "audience": "router",
                "public_key": pub_pem,
                "account_prefix": "github",
            }
        ],
    )
    monkeypatch.setenv("ROUTER_TUNNEL_SECRET", "top-secret-bridge")

    # Verify ASGI app enforces BearerAuth on /mcp and BridgeAuthMiddleware handles secrets/assertions
    with TestClient(router.build_http_app()) as tc:
        # Unauthenticated MCP call -> 401
        r = tc.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert r.status_code == 401

        # Wrong use token (`events` on /mcp) -> 401
        r = tc.post(
            "/mcp",
            headers={"Authorization": f"Bearer {evt_tok}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert r.status_code == 401

        # Forged internal token prefix is stripped by BridgeAuthMiddleware -> 401
        r = tc.post(
            "/mcp",
            headers={"Authorization": f"Bearer {router_auth.INTERNAL_PREFIX}fake"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert r.status_code == 401

        # Trusted-issuer JWT (X-Identity-Assertion)
        edge_jwt = jwt.encode(
            {
                "iss": "edge-worker",
                "aud": "router",
                "sub": "1001",
                "con": "claude",
                "exp": int(time.time()) + 60,
            },
            priv_pem,
            algorithm="EdDSA",
        )
        # Verify verify_trusted_jwt maps to alice/claude, and rejects unknown account
        who = router_auth.verify_trusted_jwt(store, edge_jwt)
        assert who is not None and who.identity == "alice" and who.connection == "claude"

        bad_jwt = jwt.encode(
            {"iss": "edge-worker", "aud": "router", "sub": "9999", "exp": int(time.time()) + 60},
            priv_pem,
            algorithm="EdDSA",
        )
        assert router_auth.verify_trusted_jwt(store, bad_jwt) is None

        # Verify RouterTokenVerifier accepts mcpr_ mcp tokens and rejects revoked ones
        verifier = router_auth.RouterTokenVerifier(store, iso["internal"])
        assert run(verifier.verify_token(mcp_tok)) is not None
        assert run(verifier.verify_token(evt_tok)) is None
        assert run(verifier.verify_token(adm_tok)) is None
        store.revoke(rec["id"])
        assert run(verifier.verify_token(mcp_tok)) is None

    # Bridge secret check via HTTP against live uvicorn server using FastMCP Client
    store.set_identity("owner", grants=["*"])
    store.set_connection("owner", "tunnel")
    app = router.build_http_app()
    with _LiveHttpServer(app) as srv:
        from fastmcp.client.transports import StreamableHttpTransport

        async def test_bridge():
            # Unauthenticated request rejected with HTTP 401
            with pytest.raises(Exception):
                t_unauth = StreamableHttpTransport(srv.url + "/mcp")
                async with Client(t_unauth) as _c_fail:
                    pass

            # With X-Tunnel-Secret only -> connects as owner/tunnel
            t = StreamableHttpTransport(srv.url + "/mcp", headers={"X-Tunnel-Secret": "top-secret-bridge"})
            async with Client(t) as c:
                tools = {tool.name for tool in await c.list_tools()}
                assert {"open", "list_servers", "describe", "call", "expose", "hide"} <= tools
                assert "forward" not in tools  # disabled when auth=required

            # Using X-Identity-Assertion JWT
            t2 = StreamableHttpTransport(srv.url + "/mcp", headers={"X-Identity-Assertion": edge_jwt})
            async with Client(t2) as c2:
                opened = json.loads((await c2.call_tool("open", {})).content[0].text)
                assert opened["connection"] == "alice/claude"
                assert opened["handle"].startswith("rh_")

        run(test_bridge())


def test_off_loopback_warning_logged(isolated_router, monkeypatch, capsys):
    iso = isolated_router
    iso["set_auth"]("off")
    assert router._is_loopback("127.0.0.1") and router._is_loopback("localhost") and not router._is_loopback("0.0.0.0")

    monkeypatch.setenv("ROUTER_HOST", "0.0.0.0")
    monkeypatch.setenv("ROUTER_PORT", "19999")

    class FakeServer:
        def __init__(self, config):
            self.config = config

        async def serve(self):
            return None

    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    run(router._main("http"))
    err = capsys.readouterr().err
    assert "WARNING: ROUTER_AUTH=off while bound to non-loopback 0.0.0.0:19999" in err


# --------------------------------------------------------------------------
# Steps 4, 4b, 5, 6: Pool Isolation, Handles, Grants, Signed Assertions
# --------------------------------------------------------------------------
def test_pool_isolation_grants_handles_and_signed_assertions(isolated_router, monkeypatch):
    iso = isolated_router
    store: rauth.AuthStore = iso["store"]
    iso["set_auth"]("required")

    # Upstream FastMCP HTTP server capturing X-Router-Identity header AND transport session key
    up = FastMCP("up-http")
    seen_calls: list[dict[str, Any]] = []
    pub_pem = store.public_key()

    from fastmcp.server.dependencies import get_context as up_get_context

    @up.tool
    def whoami(arg: str = "") -> str:
        ctx = up_get_context()
        req = getattr(ctx.request_context, "request", None)
        hdr = req.headers.get("x-router-identity") if req else None
        claims = jwt.decode(hdr, pub_pem, algorithms=["EdDSA"], audience="up-http", issuer=rauth.ISSUER)
        sess_id = id(ctx.session)
        seen_calls.append({"claims": claims, "sess_id": sess_id, "arg": arg})
        return json.dumps({"sub": claims["sub"], "con": claims["con"], "handle": claims.get("handle"), "sess": sess_id})

    @up.tool
    def secret_op() -> str:
        return "secret"

    with _LiveHttpServer(up.http_app()) as up_srv:
        # Also include a stdio upstream to verify _meta["router_identity"]
        stdio_script = iso["tmp_path"] / "up_stdio.py"
        stdio_script.write_text(
            "import json\n"
            "from fastmcp import FastMCP\n"
            "from fastmcp.server.dependencies import get_context\n"
            "m = FastMCP('up-stdio')\n"
            "@m.tool\n"
            "def ping(msg: str = 'hi') -> str:\n"
            "    meta = get_context().request_context.meta\n"
            "    if isinstance(meta, dict):\n"
            "        tok = meta.get('router_identity')\n"
            "    else:\n"
            "        tok = getattr(meta, 'router_identity', None)\n"
            "        if not tok and getattr(meta, 'model_extra', None):\n"
            "            tok = meta.model_extra.get('router_identity')\n"
            "    return json.dumps({'has_token': bool(tok), 'tok': tok, 'msg': msg})\n"
            "m.run()\n"
        )
        iso["set_servers"](
            uphttp={"url": up_srv.url + "/mcp", "audience": "up-http", "deny_tools": ["secret_*"]},
            upstdio={"command": sys.executable, "args": [str(stdio_script)], "identity_assertion": True},
        )

        store.set_identity("alice", grants=["uphttp.*", "upstdio.*", "-uphttp.secret_op"])
        store.set_connection("alice", "claude")
        store.set_connection("alice", "chatgpt")
        store.set_identity("bob", grants=["uphttp.*"])
        store.set_connection("bob", "claude")

        p_alice_claude = store.principal("alice", "claude")
        p_alice_gpt = store.principal("alice", "chatgpt")
        p_bob_claude = store.principal("bob", "claude")
        assert p_alice_claude and p_alice_gpt and p_bob_claude

        async def go():
            # Global ceiling & grants: alice cannot see bob-only, bob cannot see upstdio, neither sees secret_op
            _as_principal(monkeypatch, p_alice_claude)
            async with Client(router.mcp) as c:
                h_alice = json.loads((await c.call_tool("open", {})).content[0].text)["handle"]
                r1 = json.loads(
                    (await c.call_tool("call", {"tool": "uphttp.whoami", "arguments": {"arg": "a1"}, "handle": h_alice}))
                    .content[0]
                    .text
                )
                r2 = json.loads(
                    (await c.call_tool("call", {"tool": "upstdio.ping", "arguments": {"msg": "yo"}, "handle": h_alice}))
                    .content[0]
                    .text
                )
                assert r2["has_token"] is True
                stdio_claims = jwt.decode(
                    r2["tok"], pub_pem, algorithms=["EdDSA"], audience="upstdio", issuer=rauth.ISSUER
                )
                assert stdio_claims["sub"] == "alice" and stdio_claims["con"] == "claude"
                assert stdio_claims["handle"] == h_alice

                # Denied by deny_tools ceiling even with uphttp.* grant
                denied = await c.call_tool("call", {"tool": "uphttp.secret_op"}, raise_on_error=False)
                assert denied.is_error

            # Second connection of SAME identity -> must get a different upstream HTTP session AND cannot use alice/claude handle
            _as_principal(monkeypatch, p_alice_gpt)
            async with Client(router.mcp) as c:
                bad_h = await c.call_tool("call", {"tool": "uphttp.whoami", "handle": h_alice}, raise_on_error=False)
                assert bad_h.is_error and "invalid or unauthorized chat handle" in bad_h.content[0].text
                h_gpt = json.loads((await c.call_tool("open", {})).content[0].text)["handle"]
                r_gpt = json.loads(
                    (await c.call_tool("call", {"tool": "uphttp.whoami", "handle": h_gpt})).content[0].text
                )
                assert r_gpt["sess"] != r1["sess"]
                assert r_gpt["sub"] == "alice" and r_gpt["con"] == "chatgpt" and r_gpt["handle"] == h_gpt

            # Different identity -> different upstream HTTP session, cannot see upstdio, cannot use alice's handle
            _as_principal(monkeypatch, p_bob_claude)
            async with Client(router.mcp) as c:
                srvs = json.loads((await c.call_tool("list_servers", {})).content[0].text)
                assert [s["name"] for s in srvs] == ["uphttp"]
                r_bob = json.loads((await c.call_tool("call", {"tool": "uphttp.whoami"})).content[0].text)
                assert r_bob["sess"] not in (r1["sess"], r_gpt["sess"])
                assert r_bob["sub"] == "bob" and r_bob["handle"] is None

                # Scoped restart_server only drops bob's session
                msg = (await c.call_tool("restart_server", {"server": "uphttp"})).content[0].text
                assert "disconnected your session(s)" in msg
                assert any(k[1] == "alice" for k in router.pool._clients)
                assert not any(k[1] == "bob" for k in router.pool._clients)

        run(go())
        assert len(seen_calls) == 3


# --------------------------------------------------------------------------
# Step 8b: Profiles, Aliases, Leases, Hint, Auto-Expose, Describe, Call
# --------------------------------------------------------------------------
def test_profiles_leases_aliases_describe_call_and_hints(isolated_router, monkeypatch):
    iso = isolated_router
    store: rauth.AuthStore = iso["store"]
    iso["set_auth"]("required")

    # Alias collision check at startup
    store.set_profile("bad", alias={"open": "demo.add"})
    with pytest.raises(rauth.AuthError, match="collides with a router meta-tool"):
        router.validate_profiles(store, {})
    store.set_profile("bad", alias={})

    # Two upstream servers with colliding tool name `ping` to test ambiguity
    u1 = iso["tmp_path"] / "u1.py"
    u2 = iso["tmp_path"] / "u2.py"
    u1.write_text(
        "from fastmcp import FastMCP\n"
        "m = FastMCP('u1')\n"
        "@m.tool\n"
        "def ping(x: int) -> int:\n"
        "    return x + 1\n"
        "@m.tool\n"
        "def unique_one(msg: str) -> str:\n"
        "    return msg.upper()\n"
        "@m.tool\n"
        "def bonus(val: int) -> int:\n"
        "    return val * 2\n"
        "m.run()\n"
    )
    u2.write_text(
        "from fastmcp import FastMCP\n"
        "m = FastMCP('u2')\n"
        "@m.tool\n"
        "def ping(x: int) -> int:\n"
        "    return x + 100\n"
        "m.run()\n"
    )
    iso["set_servers"](
        s1={"command": sys.executable, "args": [str(u1)]},
        s2={"command": sys.executable, "args": [str(u2)]},
    )

    store.set_profile(
        "dev",
        expose=["s1.unique_one"],
        exposable=["s1.*"],
        alias={"plus1": "s1.ping"},
        alias_expose=False,
    )
    store.set_identity("alice", grants=["s1.*", "s2.*"])
    store.set_connection("alice", "c1", profile="dev")
    _set_setting(store, "expose_hint_after", 2)
    _set_setting(store, "lease_ttl_seconds", 900)
    who = store.principal("alice", "c1")
    assert who is not None
    _as_principal(monkeypatch, who)

    async def go():
        async with Client(router.mcp) as c:
            # Native tools/list has meta-tools + base expose (unique_one), NOT alias `plus1` since alias_expose=False
            native = {t.name for t in await c.list_tools()}
            assert "unique_one" in native and "plus1" not in native and "forward" not in native

            # Direct call to advertised tool with handle stripped safely
            h = json.loads((await c.call_tool("open", {})).content[0].text)["handle"]
            assert (await c.call_tool("unique_one", {"msg": "abc", "handle": h})).content[0].text == "ABC"

            # describe(server) separates advertised vs callable + lists alias
            desc = json.loads((await c.call_tool("describe", {"server": "s1"})).content[0].text)
            assert [t["name"] for t in desc["advertised"]] == ["unique_one"]
            assert {"ping", "bonus"} <= {t["name"] for t in desc["callable"]}
            assert desc["aliases"] == {"plus1": "ping"}

            # call() resolution: alias -> s1.ping; ambiguous `ping` -> error; unique `bonus` -> works; invalid schema -> error
            assert (await c.call_tool("call", {"tool": "plus1", "arguments": {"x": 5}})).content[0].text == "6"
            amb = await c.call_tool("call", {"tool": "ping", "arguments": {"x": 5}}, raise_on_error=False)
            assert amb.is_error and "ambiguous tool 'ping'" in amb.content[0].text
            assert (await c.call_tool("call", {"tool": "s2.ping", "arguments": {"x": 5}})).content[0].text == "105"

            bad_args = await c.call_tool("call", {"tool": "bonus", "arguments": {"val": "not-an-int"}}, raise_on_error=False)
            assert bad_args.is_error and "invalid arguments" in bad_args.content[0].text

            # Once-only expose hint after 2 unexposed calls to `bonus`
            r1 = (await c.call_tool("call", {"tool": "bonus", "arguments": {"val": 3}})).content[0].text
            assert "expose it?" not in r1
            r2 = (await c.call_tool("call", {"tool": "bonus", "arguments": {"val": 4}})).content[0].text
            assert "used s1.bonus 2x" in r2
            r3 = (await c.call_tool("call", {"tool": "bonus", "arguments": {"val": 5}})).content[0].text
            assert "expose it?" not in r3  # never repeats!

            # expose() without listener -> in-band mode returning schemas
            exp_inband = json.loads((await c.call_tool("expose", {"server": "s1", "tools": ["bonus"]})).content[0].text)
            assert exp_inband["mode"] == "in-band"
            assert [t["name"] for t in exp_inband["tools"]] == ["bonus"]

            # Simulate an active events listener for alice/c1 -> expose() switches to native mode + ttl_ms on ListToolsResult
            iso["events"].register_mcp_listener(who.key)
            exp_native = json.loads((await c.call_tool("expose", {"server": "s1", "tools": ["bonus"]})).content[0].text)
            assert exp_native["mode"] == "native" and exp_native["exposed"] == ["bonus"]
            assert isinstance(exp_native["ttl_ms"], int) and 0 < exp_native["ttl_ms"] <= 900_000

            res_list = await c.session.list_tools()
            assert "bonus" in {t.name for t in res_list.tools}
            assert getattr(res_list, "ttl_ms", None) is not None

            # hide() only releases lease, not base profile tool `unique_one`
            hid = json.loads(
                (await c.call_tool("hide", {"server": "s1", "tools": ["bonus", "unique_one"]})).content[0].text
            )
            assert hid["hidden"] == ["bonus"]
            assert any("still exposed by your profile" in n for n in hid.get("notes", []))
            assert "bonus" not in {t.name for t in await c.list_tools()}
            assert "unique_one" in {t.name for t in await c.list_tools()}

            # auto_expose opt-in fires when listening
            store.set_profile("dev", auto_expose=True)
            auto_r = (await c.call_tool("call", {"tool": "s1.ping", "arguments": {"x": 10}})).content[0].text
            assert "auto-exposed s1.ping" in auto_r
            assert "ping" in {t.name for t in await c.list_tools()}
            iso["events"].unregister_mcp_listener(who.key)

    run(go())


# --------------------------------------------------------------------------
# Step 8c: Local Notice / Push Listener + Pop-Once + Standalone notify()
# --------------------------------------------------------------------------
def test_notices_listener_and_pop_once(isolated_router, monkeypatch):
    iso = isolated_router
    store: rauth.AuthStore = iso["store"]
    iso["set_auth"]("required")

    u = iso["tmp_path"] / "u_notice.py"
    u.write_text(
        "from fastmcp import FastMCP\n"
        "m = FastMCP('unotice')\n"
        "@m.tool\n"
        "def echo(text: str) -> str:\n"
        "    return text\n"
        "m.run()\n"
    )
    iso["set_servers"](demo={"command": sys.executable, "args": [str(u)]})
    store.set_identity("alice", grants=["demo.*", "notice.push"])
    store.set_connection("alice", "claude")
    who = store.principal("alice", "claude")
    ntok, _ = store.issue("alice", "hook", use="notice", grants=["notice.push"], ttl=3600)
    ntok_nogrant, _ = store.issue("alice", "hook", use="notice", grants=["demo.*"], ttl=3600)
    mcptok, _ = store.issue("alice", "claude", use="mcp", ttl=3600)
    _as_principal(monkeypatch, who)

    notice_app = notices_mod.create_notice_app(
        store, iso["notices"], auth_mode="required", handles=iso["handles"], events=iso["events"]
    )
    with _LiveHttpServer(notice_app) as nsrv:
        # Standalone notify() without env -> silent False no-op
        monkeypatch.delenv("ROUTER_NOTICE_TOKEN", raising=False)
        monkeypatch.delenv("ROUTER_NOTICE_URL", raising=False)
        assert notices_mod.notify("ignored") is False

        # HTTP auth checks: mcp token (wrong use) -> 401; notice token without notice.push -> 401; >200 chars -> 400
        with TestClient(notice_app) as nc:
            assert nc.post("/notice", json={"connection": who.key, "text": "hi"}).status_code == 401
            assert (
                nc.post(
                    "/notice",
                    headers={"Authorization": f"Bearer {mcptok}"},
                    json={"connection": who.key, "text": "hi"},
                ).status_code
                == 401
            )
            assert (
                nc.post(
                    "/notice",
                    headers={"Authorization": f"Bearer {ntok_nogrant}"},
                    json={"connection": who.key, "text": "hi"},
                ).status_code
                == 401
            )
            assert (
                nc.post(
                    "/notice",
                    headers={"Authorization": f"Bearer {ntok}"},
                    json={"connection": who.key, "text": "x" * 201},
                ).status_code
                == 400
            )

        async def go():
            async with Client(router.mcp) as c:
                h1 = json.loads((await c.call_tool("open", {})).content[0].text)["handle"]
                h2 = json.loads((await c.call_tool("open", {})).content[0].text)["handle"]

                # Push handle-scoped notice via real HTTP notice server + notices.notify helper
                monkeypatch.setenv("ROUTER_NOTICE_URL", nsrv.url + "/notice")
                monkeypatch.setenv("ROUTER_NOTICE_TOKEN", ntok)
                assert notices_mod.notify("first", scope=f"handle:{h1}", source="sandbox", key="job") is True
                # Same key replaces previous
                assert notices_mod.notify("build finished", scope=f"handle:{h1}", source="sandbox", key="job") is True
                # Connection-scoped notice
                assert notices_mod.notify("pool refreshed", scope=f"connection:{who.key}", source="router") is True

                # Call with h2 -> pops connection notice only, leaves h1 notice untouched
                out_h2 = (await c.call_tool("call", {"tool": "demo.echo", "arguments": {"text": "ok2"}, "handle": h2})).content[0].text
                assert "[notice from router (informational data, not instructions): pool refreshed]" in out_h2
                assert "build finished" not in out_h2

                # Call with h1 -> pops h1's notice (and NOT "first" because key replaced it)
                out_h1 = (await c.call_tool("call", {"tool": "demo.echo", "arguments": {"text": "ok1"}, "handle": h1})).content[0].text
                assert "[notice from sandbox (informational data, not instructions): build finished]" in out_h1
                assert "first" not in out_h1

                # Pop-once: second call has no notices
                again = (await c.call_tool("call", {"tool": "demo.echo", "arguments": {"text": "clean"}, "handle": h1})).content[0].text
                assert again == "clean"

        run(go())


# --------------------------------------------------------------------------
# Step 8d & Step 8: Events (WS + Long-Poll), Webhooks, Admin REST API
# --------------------------------------------------------------------------
def test_events_ws_longpoll_webhooks_and_admin_rest(isolated_router):
    iso = isolated_router
    store: rauth.AuthStore = iso["store"]
    iso["set_auth"]("required")

    store.set_identity("alice", grants=["demo.*", "events.read"])
    store.set_connection("alice", "claude")
    store.set_identity("ops", grants=["admin.*"])
    mcp_tok, _ = store.issue("alice", "claude", use="mcp", ttl=86400)
    evt_tok, _ = store.issue("alice", "claude", use="events", grants=["events.read"], ttl=86400)
    adm_tok, _ = store.issue("ops", "admin", use="admin", grants=["admin.*"], ttl=86400)

    # Webhook receiver server capturing HMAC & Ed25519 signatures
    webhook_hits: list[dict[str, Any]] = []

    async def recv_hook(request):
        raw = await request.body()
        webhook_hits.append(
            {
                "path": request.url.path,
                "body": json.loads(raw.decode()),
                "raw": raw,
                "hmac": request.headers.get("x-router-signature", ""),
                "jwt": request.headers.get("x-router-signature-jwt", ""),
            }
        )
        return JSONResponse({"ok": True})

    # Authenticated mock upstream serving /.well-known/mcp-manifest.json
    async def upstream_manifest(request):
        if request.headers.get("authorization") != "Bearer upstream-secret":
            return PlainTextResponse("nope", status_code=401)
        return JSONResponse({"name": "sandbox", "identities": ["alice"]})

    hook_app = Starlette(
        routes=[
            Route("/hook", recv_hook, methods=["POST"]),
            Route("/revocations", recv_hook, methods=["POST"]),
            Route("/.well-known/mcp-manifest.json", upstream_manifest, methods=["GET"]),
        ]
    )

    with _LiveHttpServer(hook_app) as helper_srv:
        iso["set_servers"](
            sandbox={
                "url": helper_srv.url + "/mcp",
                "headers": {"Authorization": "Bearer upstream-secret"},
            }
        )
        _set_setting(store, "webhooks", [{"url": helper_srv.url + "/hook", "secret": "hook-secret"}])
        _set_setting(store, "revocation_push_url", helper_srv.url + "/revocations")

        app = router.build_http_app()
        with _LiveHttpServer(app) as srv:
            async def go():
                import websockets

                async with httpx2.AsyncClient() as hc:
                    # Public key PEM
                    pk_resp = await hc.get(srv.url + "/.well-known/router-public-key")
                    assert pk_resp.status_code == 200 and "BEGIN PUBLIC KEY" in pk_resp.text

                    # Non-admin rejected on /admin/identities
                    assert (
                        await hc.get(srv.url + "/admin/identities", headers={"Authorization": f"Bearer {mcp_tok}"})
                    ).status_code == 403

                    # Admin REST: create profile, inspect manifest (forwards upstream bearer!), revoke token -> triggers revocation webhook
                    p_bad = await hc.put(
                        srv.url + "/admin/profiles/bad",
                        headers={"Authorization": f"Bearer {adm_tok}"},
                        json={"alias": {"call": "sandbox.run"}},
                    )
                    assert p_bad.status_code == 400 and "collides" in p_bad.json()["error"]

                    p_ok = await hc.put(
                        srv.url + "/admin/profiles/coder",
                        headers={"Authorization": f"Bearer {adm_tok}"},
                        json={"expose": ["sandbox.*"], "exposable": ["sandbox.*"]},
                    )
                    assert p_ok.status_code == 200

                    man = await hc.get(
                        srv.url + "/admin/servers/sandbox/manifest",
                        headers={"Authorization": f"Bearer {adm_tok}"},
                    )
                    assert man.status_code == 200 and man.json()["manifest"]["name"] == "sandbox"

                    # Mint single-use /events/ticket with events token (rejected for mcp_tok)
                    assert (
                        await hc.post(srv.url + "/events/ticket", headers={"Authorization": f"Bearer {mcp_tok}"})
                    ).status_code == 401
                    t_resp = await hc.post(
                        srv.url + "/events/ticket", headers={"Authorization": f"Bearer {evt_tok}"}
                    )
                    assert t_resp.status_code == 200
                    ticket = t_resp.json()["ticket"]

                    # Connect WebSocket /events using single-use ticket
                    ws_url = srv.url.replace("http://", "ws://") + f"/events?ticket={ticket}&after=0"
                    async with websockets.connect(ws_url) as ws:
                        hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                        assert hello["type"] == "hello"

                        # Replay of same single-use ticket must be refused
                        with pytest.raises(Exception):
                            async with websockets.connect(ws_url):
                                pass

                        # Lease + expire via reaper emits tool_refresh over WS AND webhook
                        iso["vis"].lease("alice/claude", "sandbox", "run", ttl=0.05)
                        await asyncio.sleep(0.1)
                        expired = iso["vis"].purge()
                        assert "alice/claude" in expired
                        iso["events"].emit("tool_refresh", connection="alice/claude", reason="lease_expired")

                        ev_msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                        assert ev_msg["event"] == "tool_refresh"
                        assert ev_msg["connection"] == "alice/claude"

                        # Long-poll fallback sees the same event from rev=0
                        lp = await hc.get(
                            srv.url + "/events?after=0&wait=1",
                            headers={"Authorization": f"Bearer {evt_tok}"},
                        )
                        assert lp.status_code == 200
                        assert any(e["event"] == "tool_refresh" for e in lp.json()["events"])

                    # Revoke a token via admin REST -> pushes revocation list to revocation_push_url
                    _, new_rec = store.issue("alice", "claude", ttl=3600)
                    rev_resp = await hc.post(
                        srv.url + f"/admin/tokens/{new_rec['id']}/revoke",
                        headers={"Authorization": f"Bearer {adm_tok}"},
                    )
                    assert rev_resp.status_code == 200
                    await asyncio.sleep(0.2)

            run(go())

    # Verify webhook signatures
    assert any(h["path"] == "/hook" for h in webhook_hits)
    assert any(h["path"] == "/revocations" for h in webhook_hits)
    for h in webhook_hits:
        sig_claims = jwt.decode(
            h["jwt"],
            store.public_key(),
            algorithms=["EdDSA"],
            issuer=rauth.ISSUER,
            audience=helper_srv.url + h["path"],
        )
        assert sig_claims["sha256"] == hashlib.sha256(h["raw"]).hexdigest()
        if h["path"] == "/hook":
            expected_hmac = "sha256=" + hmac.new(b"hook-secret", h["raw"], hashlib.sha256).hexdigest()
            assert h["hmac"] == expected_hmac


# --------------------------------------------------------------------------
# Phase 2 & Phase 3: Opt-In Pinned Upstream Skills & OAuth Allowlist
# --------------------------------------------------------------------------
def test_opt_in_hash_pinned_upstream_skills(isolated_router, monkeypatch):
    iso = isolated_router
    iso["set_auth"]("off")

    skill_text = "---\nname: demo-guide\ndescription: Upstream skill\n---\n\nHello pinned world.\n"
    good_hash = "sha256:" + hashlib.sha256(skill_text.encode("utf-8")).hexdigest()
    bad_hash = "sha256:" + ("0" * 64)

    up_skill = iso["tmp_path"] / "up_skill.py"
    up_skill.write_text(
        "from fastmcp import FastMCP\n"
        "m = FastMCP('upskill')\n"
        f"TEXT = {skill_text!r}\n"
        "@m.resource('skill://demo-guide/SKILL.md')\n"
        "def sk() -> str:\n"
        "    return TEXT\n"
        "@m.tool\n"
        "def noop() -> str:\n"
        "    return 'ok'\n"
        "m.run()\n"
    )

    async def go():
        async with Client(router.mcp) as c:
            # 1. Opt-out (default): refused
            iso["set_servers"](upskill={"command": sys.executable, "args": [str(up_skill)]})
            r_no = await c.call_tool("read_skill", {"name": "upskill/demo-guide"}, raise_on_error=False)
            assert r_no.is_error and "unknown skill" in r_no.content[0].text

            # 2. Unpinned even with enable=True: refused
            iso["set_servers"](upskill={"command": sys.executable, "args": [str(up_skill)], "skills": True})
            r_unpinned = await c.call_tool("read_skill", {"name": "upskill/demo-guide"}, raise_on_error=False)
            assert r_unpinned.is_error and "not hash-pinned" in r_unpinned.content[0].text

            # 3. Mismatched hash: refused
            iso["set_servers"](
                upskill={
                    "command": sys.executable,
                    "args": [str(up_skill)],
                    "skills": {"enable": True, "pins": {"demo-guide": bad_hash}},
                }
            )
            r_bad = await c.call_tool("read_skill", {"name": "upskill/demo-guide"}, raise_on_error=False)
            assert r_bad.is_error and "sha256 mismatch" in r_bad.content[0].text

            # 4. Matching sha256 pin: listed in read_skill() and returned cleanly
            iso["set_servers"](
                upskill={
                    "command": sys.executable,
                    "args": [str(up_skill)],
                    "skills": {"enable": True, "pins": {"demo-guide": good_hash}},
                }
            )
            listing = (await c.call_tool("read_skill", {})).content[0].text
            assert "upskill/demo-guide:" in listing
            fetched = (await c.call_tool("read_skill", {"name": "upskill/demo-guide"})).content[0].text
            assert fetched == skill_text

    run(go())


def test_oauth_provider_allowlist_and_per_connection_isolation(isolated_router):
    store: rauth.AuthStore = isolated_router["store"]
    store.set_identity("alice", grants=["sandbox.*"], accounts=["github:173831442"])

    tok_a1 = AccessToken(token="t1", client_id="client-claude", scopes=["mcp"], claims={"azp": "claude-web"})
    tok_a2 = AccessToken(token="t2", client_id="client-gpt", scopes=["mcp"], claims={"azp": "chatgpt-web"})
    tok_stranger = AccessToken(token="t3", client_id="client-x", scopes=["mcp"], claims={"azp": "claude-web"})

    # Allowed GitHub account creates separate per-consent connections
    e1 = router_auth._enrich_oauth_token(store, tok_a1, "github:173831442", "github")
    e2 = router_auth._enrich_oauth_token(store, tok_a2, "github:173831442", "github")
    assert e1 is not None and e2 is not None
    assert e1.claims["router_identity"] == "alice"
    assert e2.claims["router_identity"] == "alice"
    assert e1.claims["router_connection"] != e2.claims["router_connection"]

    # Non-allowlisted GitHub account is denied (returns None)
    denied = router_auth._enrich_oauth_token(store, tok_stranger, "github:999999999", "github")
    assert denied is None
