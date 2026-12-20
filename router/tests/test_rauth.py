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


def test_default_expiry_is_a_setting_and_max_still_caps_it(tmp_path):
    store = rauth.AuthStore(tmp_path / "auth")
    store.set_identity("me", grants=["*"])
    _, rec = store.issue("me", "app")
    assert rec["expires"] - rec["created"] == 30 * 86400  # the shipped default
    store.set_settings({"default_ttl_days": 7})
    _, rec = store.issue("me", "app")
    assert rec["expires"] - rec["created"] == 7 * 86400
    _, rec = store.issue("me", "app", ttl=3600)  # an explicit expiry still wins
    assert rec["expires"] - rec["created"] == 3600
    # lowering the ceiling below the default is refused unless both move together; nothing is half-written
    with pytest.raises(rauth.AuthError, match="default_ttl_days"):
        store.set_settings({"max_ttl_days": 3})
    assert store.setting("max_ttl_days") == 365 and store.setting("default_ttl_days") == 7
    store.set_settings({"max_ttl_days": 3, "default_ttl_days": 2})
    with pytest.raises(rauth.AuthError, match="between 1 second and 3 days"):
        store.issue("me", "app", ttl=4 * 86400)
    store.set_settings({"max_ttl_days": 90, "default_ttl_days": None})  # null = back to the default (30)
    assert store.default_ttl() == 30 * 86400
    # a hand-edited file that puts the default above the ceiling must not make `token issue` fail
    store.update(lambda d: d["settings"].update({"max_ttl_days": 10, "default_ttl_days": 30}))
    _, rec = store.issue("me", "app")
    assert rec["expires"] - rec["created"] == 10 * 86400


def test_settings_validation_and_what_is_never_editable(tmp_path):
    store = rauth.AuthStore(tmp_path / "auth")
    store.update(lambda d: d["settings"].update({"oauth": {"github": {"client_secret": "s3cret"}}, "base_url": "https://x"}))
    keys = {s["key"] for s in store.settings_view()}
    assert keys == set(rauth.EDITABLE_KEYS) and "oauth" not in keys and "webhooks" not in keys
    assert "s3cret" not in json.dumps(store.settings_view())
    for bad in ({"oauth": {}}, {"base_url": "https://evil"}, {"webhooks": []}, {"nope": 1}):
        with pytest.raises(rauth.AuthError, match="unknown setting"):
            store.set_settings(bad)
    for bad in ({"max_ttl_days": 0}, {"max_ttl_days": 99999}, {"max_ttl_days": "90"}, {"max_ttl_days": True},
                {"max_ttl_days": 1.5}, {"oauth_access_ttl_seconds": 5}):
        with pytest.raises(rauth.AuthError):
            store.set_settings(bad)
    with pytest.raises(rauth.AuthError, match="at least one"):
        store.set_settings({})
    assert store.data()["settings"]["oauth"] == {"github": {"client_secret": "s3cret"}}  # untouched
    # the three sign-in lifetimes are read at start-up: the answer says so, and only for a real change
    assert store.set_settings({"oauth_access_ttl_seconds": 7200, "max_ttl_days": 100}) == ["oauth_access_ttl_seconds"]
    assert store.set_settings({"oauth_access_ttl_seconds": 7200}) == []
    assert store.set_settings({"oauth_access_ttl_seconds": None}) == ["oauth_access_ttl_seconds"]
    view = {s["key"]: s for s in store.settings_view()}
    assert view["max_ttl_days"]["explicit"] and view["max_ttl_days"]["value"] == 100
    assert not view["oauth_access_ttl_seconds"]["explicit"] and view["oauth_access_ttl_seconds"]["value"] is None


def test_command_line_settings(tmp_path, capsys):
    store = rauth.AuthStore(tmp_path / "auth")
    run = lambda *a: rauth_cli.main(list(a), store)  # noqa: E731
    assert run("settings", "show") == 0
    out = capsys.readouterr().out
    assert "max_ttl_days = default" in out and "oauth_grant_days" in out
    assert run("settings", "set", "max_ttl_days=90d", "default_ttl_days=14", "oauth_access_ttl_seconds=6h") == 0
    captured = capsys.readouterr()
    assert "restart" in captured.err and "oauth_access_ttl_seconds" in captured.err
    assert store.setting("max_ttl_days") == 90 and store.setting("default_ttl_days") == 14
    assert store.setting("oauth_access_ttl_seconds") == 6 * 3600
    assert run("settings", "set", "max_ttl_days=36h") == 2  # days settings take whole days
    assert run("settings", "set", "max_ttl_days") == 2 and run("settings", "set", "oauth=1") == 2
    assert run("settings", "set", "default_ttl_days=default", "oauth_access_ttl_seconds=default") == 0
    assert store.setting("default_ttl_days") == 30 and store.setting("oauth_access_ttl_seconds") is None
    capsys.readouterr()
    store.set_identity("me", grants=["*"])
    assert run("token", "issue", "me", "work") == 0  # no --ttl: the setting decides
    assert rauth_cli.parse_setting("oauth_grant_days", "2w") == 14 and rauth_cli.parse_setting("oauth_grant_days", "9") == 9
