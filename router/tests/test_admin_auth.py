"""/admin/* needs a use="admin" token in every auth mode, ROUTER_AUTH=off included.

Regression: with auth off the routes answered anyone, so a caller with no credentials could mint a long-lived admin
token that stayed valid after the router was switched to `required`. Bootstrap offline instead:
python router.py auth token issue <identity> <connection> --use admin
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from starlette.applications import Starlette

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))

import rauth  # noqa: E402
import router_auth  # noqa: E402


async def _call(app, method, path, body=None, headers=None, query=""):
    """One in-process ASGI request: no port and no live router involved."""
    payload = json.dumps(body).encode() if body is not None else b""
    hdrs = [(b"content-type", b"application/json")]
    hdrs += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "path": path, "raw_path": path.encode(), "query_string": query.encode(), "headers": hdrs,
        "client": ("172.17.0.2", 4242), "server": ("172.17.0.1", 10443), "scheme": "http",
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": payload, "more_body": False}
        return {"type": "http.disconnect"}

    out: dict = {"status": None, "body": b""}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await app(scope, receive, send)
    return out["status"], out["body"].decode()


@pytest.mark.parametrize("mode", ["off", "required"])
def test_admin_routes_need_an_admin_token_in_every_mode(tmp_path, mode):
    store = rauth.AuthStore(tmp_path)
    app = Starlette(
        routes=router_auth.make_admin_routes(store, auth_mode_fn=lambda: mode, load_config_fn=lambda: {})
    )
    mint = {"identity": "planted", "connection": "c", "use": "admin", "grants": ["admin.*"], "ttl": 86400}

    async def go():
        # No credentials: nothing readable, nothing writable, nothing stored.
        for method, path, body in (
            ("GET", "/admin/identities", None),
            ("GET", "/admin/tokens", None),
            ("PUT", "/admin/identities/planted", {"grants": ["admin.*"]}),
            ("POST", "/admin/tokens", mint),
        ):
            status, _ = await _call(app, method, path, body)
            assert status == 401, (mode, method, path, status)
        assert "planted" not in store.data()["identities"]
        assert not store.tokens()

        # A real admin token works; a token that is only good for MCP does not.
        store.set_identity("ops", grants=["admin.*"])
        admin_tok, _ = store.issue("ops", "admin", use="admin", grants=["admin.*"], ttl=86400)
        mcp_tok, _ = store.issue("ops", "app", ttl=86400)
        status, _ = await _call(app, "GET", "/admin/identities", headers={"Authorization": f"Bearer {admin_tok}"})
        assert status == 200
        status, _ = await _call(app, "GET", "/admin/identities", headers={"Authorization": f"Bearer {mcp_tok}"})
        assert status == 403

    asyncio.run(go())


def test_public_key_stays_public_while_auth_is_off(tmp_path):
    store = rauth.AuthStore(tmp_path)
    app = Starlette(
        routes=router_auth.make_admin_routes(store, auth_mode_fn=lambda: "off", load_config_fn=lambda: {})
    )

    async def go():
        status, body = await _call(app, "GET", "/.well-known/router-public-key")
        assert status == 200 and "BEGIN PUBLIC KEY" in body

    asyncio.run(go())


def test_admin_settings_route(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("ops", grants=["admin.*"])
    store.update(lambda d: d["settings"].update({"oauth": {"github": {"client_secret": "s3cret"}}}))
    app = Starlette(routes=router_auth.make_admin_routes(store, auth_mode_fn=lambda: "required", load_config_fn=lambda: {}))
    admin_tok, _ = store.issue("ops", "admin", use="admin", grants=["admin.*"], ttl=86400)
    mcp_tok, _ = store.issue("ops", "app", ttl=86400)
    bearer = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731

    async def go():
        for method, body in (("GET", None), ("PUT", {"settings": {"max_ttl_days": 90}})):
            assert (await _call(app, method, "/admin/settings", body))[0] == 401
            assert (await _call(app, method, "/admin/settings", body, bearer(mcp_tok)))[0] == 403
        assert store.setting("max_ttl_days") == 365

        status, text = await _call(app, "GET", "/admin/settings", headers=bearer(admin_tok))
        assert status == 200 and "s3cret" not in text
        listed = {s["key"]: s for s in json.loads(text)["settings"]}
        assert listed["max_ttl_days"]["value"] == 365 and not listed["max_ttl_days"]["explicit"]

        status, text = await _call(app, "PUT", "/admin/settings", {"settings": {"max_ttl_days": 90, "oauth_grant_days": 60}},
                                   bearer(admin_tok))
        reply = json.loads(text)
        assert status == 200 and reply["restart_needed"] == ["oauth_grant_days"]
        assert {s["key"]: s["value"] for s in reply["settings"]}["max_ttl_days"] == 90

        # a token asked for without a ttl gets default_ttl_days, and the new ceiling applies at once
        status, text = await _call(app, "POST", "/admin/tokens", {"identity": "ops", "connection": "x"}, bearer(admin_tok))
        rec = json.loads(text)["record"]
        assert status == 201 and rec["expires"] - rec["created"] == 30 * 86400
        status, text = await _call(app, "POST", "/admin/tokens",
                                   {"identity": "ops", "connection": "x", "ttl": 91 * 86400}, bearer(admin_tok))
        assert status == 400 and "90 days" in json.loads(text)["error"]

        # refused, and nothing changes: secrets are not settings, a bad value, an empty or a malformed body
        for body in ({"settings": {"oauth": {}}}, {"settings": {"max_ttl_days": 0}}, {"settings": {}}, {"max_ttl_days": 5},
                     {"settings": [1]}):
            status, text = await _call(app, "PUT", "/admin/settings", body, bearer(admin_tok))
            assert status == 400 and "error" in json.loads(text), body
        assert store.setting("max_ttl_days") == 90
        assert store.data()["settings"]["oauth"] == {"github": {"client_secret": "s3cret"}}

        # null puts a setting back to its default
        status, text = await _call(app, "PUT", "/admin/settings", {"settings": {"max_ttl_days": None}}, bearer(admin_tok))
        assert status == 200 and store.setting("max_ttl_days") == 365

    asyncio.run(go())


def test_sign_in_lifetimes_reach_the_providers(tmp_path, capsys):
    from fastmcp.server.auth.oidc_proxy import OIDCProxy
    from fastmcp.server.auth.providers.github import GitHubProvider

    store = rauth.AuthStore(tmp_path)
    assert router_auth.oauth_lifetime_kwargs(store, GitHubProvider) == {}  # nothing set: FastMCP's own defaults
    store.set_settings({"oauth_access_ttl_seconds": 7200, "oauth_grant_days": 60, "oauth_registration_days": 14})
    assert router_auth.oauth_lifetime_kwargs(store, GitHubProvider) == {
        "fastmcp_access_token_expiry_seconds": 7200,
        "fallback_refresh_token_expiry_seconds": 60 * 86400,
        "client_registration_ttl_seconds": 14 * 86400,
    }
    assert set(router_auth.oauth_lifetime_kwargs(store, OIDCProxy)) == {
        "fastmcp_access_token_expiry_seconds", "fallback_refresh_token_expiry_seconds", "client_registration_ttl_seconds"}

    class OldProvider:  # a FastMCP that does not know one of them: skipped with a note, never a crash
        def __init__(self, fastmcp_access_token_expiry_seconds=None):
            pass

    assert router_auth.oauth_lifetime_kwargs(store, OldProvider) == {"fastmcp_access_token_expiry_seconds": 7200}
    assert "fallback_refresh_token_expiry_seconds" in capsys.readouterr().err
