"""Identities, grants, ACL tokens, chat handles, assertions, leases and the `auth` command line.

Run from the router directory:   python -m pytest tests -q
"""
import json
import stat
import sys
import time
from pathlib import Path

import jwt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rauth  # noqa: E402
import rauth_cli  # noqa: E402
from visibility import Visibility  # noqa: E402


@pytest.fixture
def store(tmp_path):
    s = rauth.AuthStore(tmp_path / "auth")
    s.set_identity("me", grants=["sandbox.*", "github.*", "-github.delete_*"])
    return s


def who(*layers):
    return rauth.Principal("me", "c", tuple(tuple(l) for l in layers))


def test_grants_deny_wins_and_default_is_deny():
    p = who(["sandbox.*", "github.get_*", "-sandbox.sandbox_destroy"])
    assert p.allows("sandbox", "run_command") and p.allows("github", "get_issue")
    assert not p.allows("sandbox", "sandbox_destroy")
    assert not p.allows("github", "create_issue")
    assert not p.allows("aurena", "search")
    assert who(["sandbox"]).allows("sandbox", "x") and who(["*"]).allows("any", "x")
    assert not who([]).allows("sandbox", "x")


def test_every_layer_only_narrows():
    p = who(["sandbox.*"], ["sandbox.read_*", "github.*"])
    assert p.allows("sandbox", "read_file")
    assert not p.allows("sandbox", "run_command")  # the second layer doesn't allow it
    assert not p.allows("github", "get_issue")  # the first layer doesn't


def test_server_visibility():
    p = who(["sandbox.read_*", "github.*", "-github.*"])
    assert p.sees("sandbox")
    assert not p.sees("github") and not p.sees("aurena")


def test_a_tool_name_with_dots_does_not_widen_a_grant():
    p = who(["*.read_*"])
    assert not p.allows("a", "x.read_y")


def test_token_round_trip(store):
    token, record = store.issue("me", "laptop", ttl=60)
    assert token.startswith("mcpr_")
    p = store.authenticate(token)
    assert (p.identity, p.connection, p.token_id) == ("me", "laptop", record["id"])
    assert p.allows("sandbox", "run_command") and not p.allows("github", "delete_repo")
    assert token not in store.path.read_text()  # only the record is kept
    assert store.tokens()[0]["last_used"]


def test_token_grants_narrow_and_grant_changes_apply_at_once(store):
    token, _ = store.issue("me", "ci", ttl=60, grants=["sandbox.read_*", "aurena.*"])
    p = store.authenticate(token)
    assert p.allows("sandbox", "read_file")
    assert not p.allows("sandbox", "run_command") and not p.allows("aurena", "search")
    store.set_identity("me", grants=["github.*"])
    assert not store.authenticate(token).allows("sandbox", "read_file")


def test_refused_tokens(store, tmp_path):
    token, record = store.issue("me", "laptop", ttl=60)
    assert store.authenticate(token, use="events") is None
    assert store.authenticate(token[:-4] + ("aaaa" if not token.endswith("aaaa") else "bbbb")) is None
    assert store.authenticate("nonsense") is None and store.authenticate("") is None

    other = rauth.AuthStore(tmp_path / "other")
    other.set_identity("me", grants=["*"])
    forged, _ = other.issue("me", "laptop", ttl=60)
    assert store.authenticate(forged) is None  # signed with another key

    store.set_identity("me", disabled=True)
    assert store.authenticate(token) is None
    store.set_identity("me", disabled=False)
    store.set_connection("me", "laptop", disabled=True)
    assert store.authenticate(token) is None
    store.set_connection("me", "laptop", disabled=False)
    assert store.authenticate(token)

    store.revoke(record["id"])
    assert store.authenticate(token) is None
    assert store.revocations() == [record["id"]]


def test_expiry_is_mandatory_and_bounded(store):
    for bad in (0, -1, None, 366 * 86400):
        with pytest.raises(rauth.AuthError):
            store.issue("me", "laptop", ttl=bad)
    token, record = store.issue("me", "laptop", ttl=1)
    time.sleep(2.1)
    assert store.authenticate(token) is None


def test_names_and_accounts_are_checked(store):
    for bad in ("", "a/b", "a b", "../x", "x" * 65):
        with pytest.raises(rauth.AuthError):
            store.set_identity(bad)
    with pytest.raises(rauth.AuthError):
        store.issue("nobody", "c", ttl=60)
    store.set_identity("me", accounts=["github:1"])
    with pytest.raises(rauth.AuthError):
        store.set_identity("you", grants=["*"], accounts=["github:1"])
    assert store.identity_of_account("github:1") == "me"
    assert store.identity_of_account("github:2") is None


def test_secret_files_are_private(store):
    store.issue("me", "laptop", ttl=60)
    for name in ("auth.json", "signing.key"):
        assert stat.S_IMODE((store.root / name).stat().st_mode) == 0o600, name


def test_a_broken_store_refuses(store):
    token, _ = store.issue("me", "laptop", ttl=60)
    store.path.write_text("{not json")
    with pytest.raises(ValueError):
        store.authenticate(token)


def test_handles_belong_to_one_identity_and_connection(tmp_path):
    a, b = rauth.Principal("me", "claude", ()), rauth.Principal("me", "chatgpt", ())
    handle = rauth.Handles(tmp_path).mint(a)
    assert handle.startswith("rh_")
    again = rauth.Handles(tmp_path)  # the router restarted
    assert again.owns(a, handle)
    assert not again.owns(b, handle)
    for bad in ("", "rh_", handle[:-1], handle[:-1] + ("0" if handle[-1] != "0" else "1"), "my-chat"):
        assert not again.owns(a, bad), bad


def test_assertion_verifies_with_the_public_key_for_one_server(store):
    p = store.principal("me", "laptop")
    signed = store.assertion(p, "sandbox", handle="rh_x")
    claims = jwt.decode(signed, store.public_key(), algorithms=["EdDSA"], audience="sandbox", issuer="mcp-router")
    assert (claims["sub"], claims["con"], claims["handle"], claims["typ"]) == ("me", "laptop", "rh_x", "identity")
    assert claims["exp"] - claims["iat"] == 60
    with pytest.raises(jwt.InvalidTokenError):
        jwt.decode(signed, store.public_key(), algorithms=["EdDSA"], audience="other", issuer="mcp-router")
    assert store.authenticate("mcpr_" + signed) is None  # an assertion is not an access token


def test_leases_lapse_and_are_per_connection():
    v = Visibility()
    v.lease("me/a", "s", "t", 0.2)
    assert v.is_leased("me/a", "s", "t") and not v.is_leased("me/b", "s", "t")
    assert v.leased_tools("s") == {"t"}
    time.sleep(0.15)
    v.renew("me/a", "s", "t")
    time.sleep(0.15)
    assert v.is_leased("me/a", "s", "t")
    time.sleep(0.25)
    assert not v.is_leased("me/a", "s", "t")
    assert v.purge() == {"me/a"} and v.leased("me/a") == []


def test_command_line(tmp_path, capsys):
    store = rauth.AuthStore(tmp_path / "auth")
    run = lambda *a: rauth_cli.main(list(a), store)  # noqa: E731
    assert run("identity", "add", "me", "--grant", "*", "--account", "github:7") == 0
    assert run("profile", "set", "lean", "--expose", "s.a", "--alias", "edit=s.edit_file", "--auto-expose", "on") == 0
    assert run("connection", "set", "me", "work", "--profile", "lean", "--grant", "s.*") == 0
    capsys.readouterr()
    assert run("token", "issue", "me", "work", "--ttl", "2h") == 0
    token = capsys.readouterr().out.strip()
    p = store.authenticate(token)
    assert p.profile == "lean" and p.allows("s", "a") and not p.allows("x", "a")
    assert store.profile("lean") == {"expose": ["s.a"], "alias": {"edit": "s.edit_file"}, "auto_expose": True}
    assert run("token", "revoke", p.token_id) == 0
    assert store.authenticate(token) is None
    assert run("token", "list") == 0 and "revoked" in capsys.readouterr().out
    assert run("identity", "add", "me") == 2
    assert run("token", "issue", "me", "work", "--ttl", "9999d") == 2
    assert run("public-key") == 0 and "BEGIN PUBLIC KEY" in capsys.readouterr().out
    assert rauth_cli.parse_ttl("8w") == 8 * 7 * 86400
    json.loads(store.path.read_text())
