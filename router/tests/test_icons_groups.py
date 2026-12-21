from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

import rauth
import router_auth


def test_check_icon_validation():
    assert rauth.check_icon(None) is None
    assert rauth.check_icon("") is None
    assert rauth.check_icon("preset:anthropic") == "preset:anthropic"
    assert rauth.check_icon("glyph:⚡") == "glyph:⚡"
    assert rauth.check_icon("data:image/png;base64,iVBORw0KGgo=") == "data:image/png;base64,iVBORw0KGgo="

    with pytest.raises(rauth.AuthError):
        rauth.check_icon("data:image/svg+xml;base64,PHN2Zz4=")
    with pytest.raises(rauth.AuthError):
        rauth.check_icon("https://example.com/icon.png")
    with pytest.raises(rauth.AuthError):
        rauth.check_icon("preset:BAD!!")
    with pytest.raises(rauth.AuthError):
        rauth.check_icon("glyph:<script>")
    with pytest.raises(rauth.AuthError):
        rauth.check_icon("data:image/png;base64," + "A" * 70000)


def test_check_group_validation():
    assert rauth.check_group(None) is None
    assert rauth.check_group("") is None
    assert rauth.check_group("  Anthropic  ") == "Anthropic"
    assert rauth.check_group("none") == "none"

    with pytest.raises(rauth.AuthError):
        rauth.check_group("none", allow_none_marker=False)
    with pytest.raises(rauth.AuthError):
        rauth.check_group("bad/group")
    with pytest.raises(rauth.AuthError):
        rauth.check_group("x" * 41)


def test_store_icons_and_groups_persist_and_preserve_omitted(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("owner", grants=["*"], icon="preset:crown")
    assert store.data()["identities"]["owner"]["icon"] == "preset:crown"

    # Omitting icon keeps existing icon
    store.set_identity("owner", accounts=["github:1"])
    assert store.data()["identities"]["owner"]["icon"] == "preset:crown"

    # Empty string clears icon
    store.set_identity("owner", icon="")
    assert "icon" not in store.data()["identities"]["owner"]

    store.set_connection("owner", "claude", group="Anthropic", icon="preset:anthropic")
    conns = store.connections()["owner"]["claude"]
    assert conns["group"] == "Anthropic"
    assert conns["icon"] == "preset:anthropic"

    # Updating disabled preserves group and icon
    store.set_connection("owner", "claude", disabled=True)
    conns = store.connections()["owner"]["claude"]
    assert conns["disabled"] is True
    assert conns["group"] == "Anthropic"
    assert conns["icon"] == "preset:anthropic"

    store.set_connection("owner", "claude", group="", icon="")
    conns = store.connections()["owner"]["claude"]
    assert conns["group"] is None
    assert conns["icon"] is None

    store.set_profile("lean", expose=["call"], icon="glyph:⚡")
    assert store.profile("lean")["icon"] == "glyph:⚡"
    store.set_profile("lean", icon="")
    assert "icon" not in store.profile("lean")

    store.set_group("Anthropic", icon="preset:anthropic")
    assert store.groups()["Anthropic"]["icon"] == "preset:anthropic"
    store.set_group("Anthropic", icon="")
    assert "Anthropic" not in store.groups()


def test_admin_groups_and_metadata_routes(tmp_path):
    store = rauth.AuthStore(tmp_path)
    store.set_identity("owner", grants=["admin.*"])
    read_tok, _ = store.issue("owner", "ctl-r", use="admin", grants=["admin.read"])
    write_tok, _ = store.issue("owner", "ctl-w", use="admin", grants=["admin.*"])

    app = Starlette(routes=router_auth.make_admin_routes(store, auth_mode_fn=lambda: "on", load_config_fn=dict))
    client = TestClient(app)

    # Requires admin auth
    assert client.get("/admin/groups").status_code == 401

    r_hdr = {"Authorization": f"Bearer {read_tok}"}
    w_hdr = {"Authorization": f"Bearer {write_tok}"}

    # Read token can read groups but not write
    assert client.get("/admin/groups", headers=r_hdr).status_code == 200
    assert client.put("/admin/groups/OpenAI", headers=r_hdr, json={"icon": "preset:openai"}).status_code == 403

    # Write token sets group icon, rejects SVG and reserved 'none'
    ok = client.put("/admin/groups/OpenAI", headers=w_hdr, json={"icon": "preset:openai"})
    assert ok.status_code == 200 and ok.json()["icon"] == "preset:openai"
    assert client.get("/admin/groups", headers=r_hdr).json()["groups"]["OpenAI"]["icon"] == "preset:openai"

    assert client.put("/admin/groups/OpenAI", headers=w_hdr, json={"icon": "data:image/svg+xml;base64,PHN2Zz4="}).status_code == 400
    assert client.put("/admin/groups/none", headers=w_hdr, json={"icon": "preset:folder"}).status_code == 400

    # PUT identity/connection/profile accept icon/group and preserve when omitted
    assert client.put("/admin/identities/owner", headers=w_hdr, json={"icon": "preset:crown"}).json()["icon"] == "preset:crown"
    assert client.put("/admin/identities/owner", headers=w_hdr, json={"disabled": False}).json()["icon"] == "preset:crown"
    assert client.put("/admin/identities/owner/connections/claude", headers=w_hdr, json={"group": "Anthropic", "icon": "preset:anthropic"}).status_code == 200
    assert client.put("/admin/profiles/lean", headers=w_hdr, json={"icon": "preset:zap"}).json()["icon"] == "preset:zap"

    # Clearing group icon removes entry
    assert client.put("/admin/groups/OpenAI", headers=w_hdr, json={"icon": ""}).status_code == 200
    assert client.get("/admin/groups", headers=r_hdr).json()["groups"] == {}
