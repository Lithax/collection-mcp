"""Tests for sandbox-mcp v3 identity assertions, owner isolation, per-identity policies,
handle-scoped defaults & shell sessions, calls.log tagging, and /.well-known/mcp-manifest.json.
"""
from __future__ import annotations

import json
import os
import time
import types
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from mcp.server.fastmcp.exceptions import ToolError
from starlette.testclient import TestClient

from conftest import fake_bin, make_cfg
from sbx import auth as authlib
from sbx.errors import ConfigError, SbxError
from sbx.manager import Manager
from sbx.server import build_server, make_http_app
import sbx.config as C


def _ed25519_pair() -> tuple[str, str]:
    priv = ed25519.Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    return priv_pem, pub_pem


def _sign(
    priv_pem: str,
    sub: str,
    con: str = "claude",
    *,
    aud: str = "sandbox",
    handle: str | None = None,
    profile: str | None = None,
    ttl: int = 60,
    typ: str = "identity",
) -> str:
    now = int(time.time())
    payload = {
        "iss": authlib.ROUTER_ISSUER,
        "sub": sub,
        "con": con,
        "aud": aud,
        "typ": typ,
        "iat": now,
        "exp": now + ttl,
        "jti": f"jti_{sub}_{con}_{handle or 'none'}",
    }
    if handle:
        payload["handle"] = handle
    if profile:
        payload["profile"] = profile
    return jwt.encode(payload, priv_pem, algorithm="EdDSA")


def _fake_http_ctx(token: str | None):
    headers = {"x-router-identity": token} if token else {}
    return types.SimpleNamespace(request=types.SimpleNamespace(headers=headers), meta=None)


def _fake_stdio_ctx(token: str | None):
    meta = {"router_identity": token} if token else None
    return types.SimpleNamespace(request=None, meta=meta)


def _text(res) -> str:
    blocks = res[0] if isinstance(res, tuple) else res
    return blocks[0].text


# --------------------------------------------------------------------------
# 1. Assertion verification (HTTP header + stdio _meta + require_assertion)
# --------------------------------------------------------------------------
def test_assertion_verification_and_resolve_caller(tmp_path):
    priv, pub = _ed25519_pair()
    other_priv, _ = _ed25519_pair()
    cfg = make_cfg(
        tmp_path,
        server={
            "router_public_key": pub,
            "router_audience": "sandbox",
            "require_assertion": True,
        },
    )

    # HTTP X-Router-Identity valid
    tok = _sign(priv, "alice", "claude-work", handle="rh_abcdef1234", profile="coder")
    caller = authlib.resolve_caller(_fake_http_ctx(tok), cfg.server)
    assert caller.authenticated is True
    assert caller.identity == "alice"
    assert caller.connection == "claude-work"
    assert caller.handle == "rh_abcdef1234"
    assert caller.log_tag == "claude-work:abcdef"

    # stdio _meta["router_identity"] valid
    caller_stdio = authlib.resolve_caller(_fake_stdio_ctx(tok), cfg.server)
    assert caller_stdio == caller

    # Expired / wrong audience / bad key / wrong typ rejected
    with pytest.raises(SbxError, match="invalid or expired"):
        authlib.resolve_caller(_fake_http_ctx(_sign(priv, "alice", ttl=-10)), cfg.server)
    with pytest.raises(SbxError, match="invalid or expired"):
        authlib.resolve_caller(_fake_http_ctx(_sign(priv, "alice", aud="wrong-srv")), cfg.server)
    with pytest.raises(SbxError, match="invalid or expired"):
        authlib.resolve_caller(_fake_http_ctx(_sign(other_priv, "alice")), cfg.server)
    with pytest.raises(SbxError, match="invalid router identity assertion type"):
        authlib.resolve_caller(_fake_http_ctx(_sign(priv, "alice", typ="other")), cfg.server)

    # Missing assertion rejected when require_assertion=True
    with pytest.raises(SbxError, match="router identity assertion is required"):
        authlib.resolve_caller(_fake_http_ctx(None), cfg.server)

    # Backward compat: require_assertion=False falls back to LOCAL_CALLER when absent
    cfg2 = make_cfg(tmp_path, server={"router_public_key": pub, "require_assertion": False})
    local = authlib.resolve_caller(_fake_http_ctx(None), cfg2.server)
    assert local.authenticated is False and local.identity == "local"


# --------------------------------------------------------------------------
# 2. Owner isolation & [identities.<id>] policies
# --------------------------------------------------------------------------
@pytest.mark.anyio
async def test_owner_isolation_and_identity_policies(tmp_path, fake_docker):
    priv, pub = _ed25519_pair()
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()
    ws = tmp_path / "guest-ws"
    ws.mkdir()

    raw = {
        "server": {
            "state_dir": str(tmp_path / "state"),
            "router_public_key": pub,
            "router_audience": "sandbox",
            "require_assertion": True,
        },
        "docker": {"binary": fake_bin(tmp_path)},
        "sandbox": {"workdir": str(ws), "ttl_seconds": 600, "mounts": ["a"]},
        "fs": {"guest_roots": [str(ws)], "read_only": False, "allow_delete": True},
        "limits": {
            "max_sandboxes": 5,
            "allow_outbound": True,
            "confirm_outbound": False,
            "allow_ports": True,
            "confirm_ports": False,
            "allow_mount_requests": True,
            "confirm_mounts": False,
        },
        "host": {"enabled": True, "roots": [str(proj_a)], "fs_write": False, "shell": False},
        "mounts": {
            "a": {"host": str(proj_a), "guest": "/workspace/a", "mode": "rw"},
            "b": {"host": str(proj_b), "guest": "/workspace/b", "mode": "ro"},
        },
        "profiles": {
            "basic": {"image": "python:3.12-slim"},
            "power": {"image": "python:3.12-slim", "network": "outbound"},
        },
        "identities": {
            "alice": {
                "max_sandboxes": 1,
                "mounts": ["a"],
                "allowed_mounts": ["a"],
                "profiles": ["basic"],
                "allow_outbound": False,
                "allow_ports": False,
                "allow_mount_requests": True,
                "host_access": False,
            },
            "bob": {
                "max_sandboxes": 3,
                "host_access": True,
            },
            "auditor": {
                "visible_owners": ["alice"],
            },
        },
    }
    cfg = C.from_dict(raw)
    mcp, hub = build_server(cfg)

    def _call_as(sub: str, tool: str, args: dict | None = None, *, handle: str | None = None, con: str = "cli"):
        tok = _sign(priv, sub, con, handle=handle)
        mcp._req_ctx = lambda: _fake_http_ctx(tok)
        return mcp.call_tool(tool, args or {})

    # Alice hits her profile/outbound/ports/mount/host ceilings
    with pytest.raises(ToolError, match="profile 'power' is not allowed"):
        await _call_as("alice", "sandbox_create", {"name": "a1", "profile": "power"})
    with pytest.raises(ToolError, match="network access is not allowed"):
        await _call_as("alice", "sandbox_create", {"name": "a1", "network": "outbound"})
    with pytest.raises(ToolError, match="publishing ports is not allowed"):
        await _call_as("alice", "sandbox_create", {"name": "a1", "ports": ["8080"]})
    with pytest.raises(ToolError, match="not allowed for identity 'alice'"):
        await _call_as("alice", "sandbox_create", {"name": "a1", "mounts": ["b"]})
    with pytest.raises(ToolError, match="host target is not permitted"):
        await _call_as("alice", "list_directory", {"sandbox": "host", "path": str(proj_a)})

    # Alice creates her 1 allowed sandbox -> recorded with owner="alice"
    res = await _call_as("alice", "sandbox_create", {"name": "alice-box", "start": True})
    info = json.loads(_text(res))
    assert info["owner"] == "alice"

    # Alice cannot create a second sandbox (max_sandboxes=1)
    with pytest.raises(ToolError, match="sandbox limit reached for identity 'alice'"):
        await _call_as("alice", "sandbox_create", {"name": "alice-box2"})

    # Bob cannot see or act on alice-box
    bob_list = _text(await _call_as("bob", "sandbox_list"))
    assert json.loads(bob_list) == "no sandboxes"
    for tool_name, t_args in [
        ("sandbox_info", {"name": "alice-box"}),
        ("sandbox_stop", {"name": "alice-box"}),
        ("sandbox_start", {"name": "alice-box"}),
        ("sandbox_destroy", {"name": "alice-box"}),
        ("sandbox_extend", {"name": "alice-box", "seconds": 60}),
        ("sandbox_update", {"name": "alice-box", "memory_mb": 256}),
        ("list_directory", {"sandbox": "alice-box", "path": "/workspace/a"}),
        ("run_command", {"sandbox": "alice-box", "command": "echo hi"}),
    ]:
        with pytest.raises(ToolError, match="no such sandbox"):
            await _call_as("bob", tool_name, t_args)

    # Bob CAN use host target (host_access=True)
    host_ls = _text(await _call_as("bob", "list_directory", {"sandbox": "host", "path": str(proj_a)}))
    assert host_ls is not None

    # Auditor with visible_owners=["alice"] CAN see alice-box
    aud_list = json.loads(_text(await _call_as("auditor", "sandbox_list")))
    assert len(aud_list) == 1 and aud_list[0]["name"] == "alice-box" and aud_list[0]["owner"] == "alice"


# --------------------------------------------------------------------------
# 3. Unknown identity config keys rejected loudly
# --------------------------------------------------------------------------
def test_unknown_identity_key_rejected(tmp_path):
    with pytest.raises(ConfigError, match="unknown setting"):
        C.from_dict({"identities": {"alice": {"bad_setting": True}}})


# --------------------------------------------------------------------------
# 4. Handle scoping: set_defaults, shell sessions, and calls.log
# --------------------------------------------------------------------------
@pytest.mark.anyio
async def test_handle_scoping_defaults_shell_sessions_and_calls_log(tmp_path, fake_docker):
    priv, pub = _ed25519_pair()
    proj = tmp_path / "proj"
    proj.mkdir()
    ws = tmp_path / "guest-ws"
    ws.mkdir()

    cfg = make_cfg(
        tmp_path,
        server={
            "router_public_key": pub,
            "router_audience": "sandbox",
            "require_assertion": True,
        },
        sandbox={"workdir": str(ws), "mounts": ["proj"]},
        mounts={"proj": {"host": str(proj), "guest": str(proj), "mode": "rw"}},
        collab={"log": True},
        defaults={"adopt_created": True},
        limits={"max_sandboxes": 5},
    )
    mcp, hub = build_server(cfg)

    def _call(sub: str, con: str, handle: str | None, tool: str, args: dict | None = None):
        tok = _sign(priv, sub, con, handle=handle)
        mcp._req_ctx = lambda: _fake_http_ctx(tok)
        return mcp.call_tool(tool, args or {})

    # No handle -> set_defaults / show_defaults refused cleanly and nothing stored
    with pytest.raises(ToolError, match="no chat handle"):
        await _call("alice", "claude", None, "set_defaults", {"input": {"sandbox": "b1"}})
    with pytest.raises(ToolError, match="no chat handle"):
        await _call("alice", "claude", None, "show_defaults")

    # Even with adopt_created=True, create without handle does NOT stick across calls
    await _call("alice", "claude", None, "sandbox_create", {"name": "b1", "start": True})
    await _call("alice", "claude", None, "sandbox_create", {"name": "b2", "start": True})

    # Mint two handles on the SAME connection (`alice/claude`): must stay isolated
    h1 = "rh_111111aaaa"
    h2 = "rh_222222bbbb"

    await _call("alice", "claude", h1, "set_defaults", {"input": {"sandbox": "b1"}, "output": {"json": "compact"}})
    await _call("alice", "claude", h2, "set_defaults", {"input": {"sandbox": "b2"}, "output": {"json": "pretty"}})

    d1 = json.loads(_text(await _call("alice", "claude", h1, "show_defaults")))
    d2 = json.loads(_text(await _call("alice", "claude", h2, "show_defaults")))
    assert d1["input"]["sandbox"] == "b1" and d1["output"]["json"] == "compact"
    assert d2["input"]["sandbox"] == "b2" and d2["output"]["json"] == "pretty"

    # Point both handles to `b1` and run shell commands WITHOUT passing `session`:
    # Server defaults session to caller.handle so each chat gets its own isolated shell session
    await _call("alice", "claude", h2, "set_defaults", {"input": {"sandbox": "b1"}})
    await _call("alice", "claude", h1, "run_command", {"command": f"cd {ws} && export FOO=one", "cwd": str(ws)})
    await _call("alice", "claude", h2, "run_command", {"command": f"cd {ws} && export FOO=two", "cwd": str(ws)})

    sinfo = json.loads(_text(await _call("alice", "claude", h1, "shell_info")))
    sess_names = {s["name"]: s["env_changed"] for s in sinfo["sessions"]["open"]}
    assert h1 in sess_names and h2 in sess_names
    assert "FOO" in sess_names[h1] and "FOO" in sess_names[h2]

    # calls.log records connection + handle[:6] tags cleanly
    await _call("alice", "claude", h1, "list_directory", {"path": str(proj)})
    await _call("alice", "claude", h2, "list_directory", {"path": str(proj)})
    log_text = (proj / ".collab" / "calls.log").read_text(encoding="utf-8")
    assert "| claude:111111 | list_directory@b1 |" in log_text
    assert "| claude:222222 | list_directory@b1 |" in log_text


# --------------------------------------------------------------------------
# 5. /.well-known/mcp-manifest.json HTTP endpoint + BearerAuth
# --------------------------------------------------------------------------
def test_manifest_endpoint_and_bearer_auth(tmp_path, fake_docker):
    _, pub = _ed25519_pair()
    proj = tmp_path / "proj"
    proj.mkdir()
    cfg = make_cfg(
        tmp_path,
        server={
            "router_public_key": pub,
            "router_audience": "sandbox",
            "require_assertion": True,
        },
        mounts={"proj": {"host": str(proj), "guest": "/workspace/proj", "mode": "rw"}},
        profiles={"py": {"image": "python:3.12-slim"}},
        identities={"alice": {"max_sandboxes": 2}},
    )
    mcp, _ = build_server(cfg)
    app = make_http_app(mcp, cfg, token="super-secret-sandbox-token")

    with TestClient(app) as tc:
        assert tc.get("/.well-known/mcp-manifest.json").status_code == 401
        r = tc.get(
            "/.well-known/mcp-manifest.json",
            headers={"Authorization": "Bearer super-secret-sandbox-token"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["identity_assertion"]["required"] is True
        assert body["identity_assertion"]["configured"] is True
        assert body["handles"]["supported"] is True
        assert body["profiles"] == ["py"]
        assert body["identities"] == ["alice"]
        assert body["mounts"]["proj"] == {"guest": "/workspace/proj", "mode": "rw"}
