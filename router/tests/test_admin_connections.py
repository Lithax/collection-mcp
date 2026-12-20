"""The admin API shows every connection that signed in (owner/claude is never stored) and the tools of every server.

A connection is not a record somebody creates: any name of a known identity is accepted (the Cloudflare worker, the
bridge and the OAuth sign-in invent one). auth.json therefore lists only the connections that were given settings, and
the Admin page could not show the Claude connection. The store now remembers each connection it authenticates.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from starlette.applications import Starlette

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))
sys.path.insert(0, str(ROUTER_DIR / "tests"))

import rauth  # noqa: E402
import router_auth  # noqa: E402
from test_admin_auth import _call  # noqa: E402


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_a_connection_that_signed_in_is_listed_though_it_was_never_stored(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("owner", grants=["sandbox.*"])
    store.set_connection("owner", "routerctl", profile=None, grants=["sandbox.sandbox_list"])

    assert store.principal("owner", "claude") is not None  # what the worker's assertion ends in
    view = store.connections()["owner"]

    assert view["claude"]["stored"] is False
    assert view["claude"]["grants"] is None and view["claude"]["profile"] is None
    assert view["claude"]["first_seen"] == view["claude"]["last_seen"] and view["claude"]["last_seen"]
    assert view["routerctl"]["stored"] is True and view["routerctl"]["grants"] == ["sandbox.sandbox_list"]
    assert view["routerctl"]["last_seen"] is None  # stored, but nobody has used it yet
    assert list(view) == ["claude", "routerctl"]


def test_storing_a_seen_connection_keeps_when_it_was_seen(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("owner", grants=["sandbox.*"])
    store.principal("owner", "claude")
    seen = store.connections()["owner"]["claude"]["first_seen"]

    store.set_connection("owner", "claude", grants=["sandbox.sandbox_list"])
    now = store.connections()["owner"]["claude"]
    assert now["stored"] is True and now["grants"] == ["sandbox.sandbox_list"] and now["first_seen"] == seen


def test_unknown_and_disabled_identities_are_not_remembered(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("owner", grants=["*"])
    store.set_identity("gone", grants=["*"], disabled=True)
    assert store.principal("nobody", "x") is None and store.principal("gone", "x") is None
    assert not (tmp_path / "seen.json").exists()
    assert store.connections() == {"owner": {}, "gone": {}}


def test_seen_is_written_once_a_minute_per_connection_and_survives_a_new_store(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("owner", grants=["*"])
    store.principal("owner", "claude")
    first = json.loads((tmp_path / "seen.json").read_text())["owner/claude"]
    store.principal("owner", "claude")
    store.principal("owner", "claude")
    assert json.loads((tmp_path / "seen.json").read_text())["owner/claude"] == first

    again = rauth.AuthStore(tmp_path)  # a restarted router
    assert again.connections()["owner"]["claude"]["first_seen"] == first["first"]
    (tmp_path / "seen.json").write_text("not json")  # bookkeeping never breaks the admin API
    assert rauth.AuthStore(tmp_path).connections()["owner"] == {}


def test_seen_entries_of_a_removed_identity_do_not_come_back(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("old", grants=["*"])
    store.principal("old", "x")
    store.remove_identity("old")
    assert "old" not in store.connections()


def test_admin_connections_and_catalog_routes(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("ops", grants=["admin.*"])
    asked = []

    async def catalog(load):
        asked.append(load)
        return {"sandbox": {"description": "", "disabled": False, "loaded": True, "error": None,
                            "tools": [{"name": "run_command", "description": "Run a command."}]}}

    app = Starlette(routes=router_auth.make_admin_routes(
        store, auth_mode_fn=lambda: "required", load_config_fn=lambda: {}, catalog_fn=catalog))
    admin_tok, _ = store.issue("ops", "admin", use="admin", grants=["admin.*"], ttl=86400)
    mcp_tok, _ = store.issue("ops", "app", ttl=86400)

    async def go():
        for path in ("/admin/connections", "/admin/catalog"):
            assert (await _call(app, "GET", path))[0] == 401
            assert (await _call(app, "GET", path, headers=_bearer(mcp_tok)))[0] == 403

        status, text = await _call(app, "GET", "/admin/connections", headers=_bearer(admin_tok))
        assert status == 200
        ops = json.loads(text)["connections"]["ops"]
        assert ops["admin"]["last_seen"]  # the admin token signed in
        assert ops["admin"]["stored"] and ops["app"]["stored"]  # issuing a token stores its connection
        assert ops["app"]["last_seen"] is None  # an mcp token is refused before it counts as signed in here

        status, text = await _call(app, "GET", "/admin/catalog", headers=_bearer(admin_tok))
        assert status == 200 and json.loads(text)["servers"]["sandbox"]["tools"][0]["name"] == "run_command"
        await _call(app, "GET", "/admin/catalog", headers=_bearer(admin_tok), query="load=1")
        assert asked == [False, True]

    asyncio.run(go())


def test_a_failing_catalog_is_a_502_and_no_catalog_is_a_404(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("ops", grants=["admin.*"])
    admin_tok, _ = store.issue("ops", "admin", use="admin", grants=["admin.*"], ttl=86400)

    async def broken(load):
        raise RuntimeError("upstream down")

    async def go():
        none = Starlette(routes=router_auth.make_admin_routes(store, auth_mode_fn=lambda: "required", load_config_fn=lambda: {}))
        assert (await _call(none, "GET", "/admin/catalog", headers=_bearer(admin_tok)))[0] == 404
        bad = Starlette(routes=router_auth.make_admin_routes(
            store, auth_mode_fn=lambda: "required", load_config_fn=lambda: {}, catalog_fn=broken))
        status, text = await _call(bad, "GET", "/admin/catalog", headers=_bearer(admin_tok))
        assert status == 502 and "upstream down" in json.loads(text)["error"]

    asyncio.run(go())


def test_the_routers_catalog_lists_every_server_and_starts_nothing_unless_asked(monkeypatch):
    import router

    class Tool:
        def __init__(self, name, description):
            self.name, self.description = name, description

    loaded = []

    async def fake_tools(name, *, refresh=False):
        loaded.append(name)
        if name == "broken":
            raise RuntimeError("cannot start")
        router._catalog[name] = [Tool("ping", None)]
        return router._catalog[name]

    monkeypatch.setattr(router, "load_config", lambda: {
        "sandbox": {"description": "Shell"}, "lazy": {}, "off": {"disabled": True}, "broken": {}})
    monkeypatch.setattr(router, "_catalog", {"sandbox": [Tool("run_command", "Run a command.\nLong detail " + "x" * 300)]})
    monkeypatch.setattr(router, "_tools_for_server", fake_tools)

    out = asyncio.run(router._admin_catalog(False))
    assert list(out) == ["broken", "lazy", "off", "sandbox"] and loaded == []
    assert out["sandbox"]["tools"] == [{"name": "run_command", "description": "Run a command."}]
    assert out["sandbox"]["description"] == "Shell" and out["off"]["disabled"] is True
    assert out["lazy"] == {"description": "", "disabled": False, "loaded": False, "tools": [], "error": None}

    out = asyncio.run(router._admin_catalog(True))
    assert sorted(loaded) == ["broken", "lazy"]  # never the disabled one, never one that is already loaded
    assert out["lazy"]["loaded"] is True and out["lazy"]["tools"] == [{"name": "ping", "description": ""}]
    assert out["broken"]["loaded"] is False and "cannot start" in out["broken"]["error"]
    assert out["off"]["tools"] == [] and out["off"]["loaded"] is False
