"""The web view's server: the checks that keep other sites out, the RPC endpoint, approvals, and the static page.

Everything runs against the fake router and a throwaway config file, like the command line tests.
"""
from __future__ import annotations

import http.client
import json
import threading
import time
import unittest
from typing import Any

from routerctl.errors import TransportError, UsageError
from routerctl.settings import ConfigStore
from routerctl.views.web import make_server
from routerctl.views.web.api import ALLOWED
from routerctl.views.web.server import Approvals
from tests.support import CliCase, RouterCase

KEY = "test-key-123"
INDEX = "<!doctype html><title>page</title><script src=/assets/app.js></script>"


class WebCase(RouterCase):
    def setUp(self) -> None:
        super().setUp()
        self.static = self.folder / "site" / "static"
        (self.static / "assets").mkdir(parents=True)
        (self.static / "index.html").write_text(INDEX, encoding="utf-8")
        (self.static / "assets" / "app.js").write_text("console.log('hi')", encoding="utf-8")
        (self.folder / "site" / "secret.txt").write_text("outside the static folder", encoding="utf-8")
        self.web = self.start_web()

    def start_web(self, flags: dict[str, Any] | None = None, approval_timeout: float = 10.0, **env: str | None):
        store = ConfigStore(self.config, env={})
        server = make_server(store, self.env(**env), flags or {}, port=0, static_dir=self.static, key=KEY,
                             approval_timeout=approval_timeout)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    # -- a tiny browser
    def request(self, method: str, path: str, body: Any = None, *, cookie: bool = True, web=None,
                headers: dict[str, str] | None = None, raw: bytes | None = None, content_type: str | None = "application/json"):
        web = web or self.web
        head = dict(headers or {})
        if cookie:
            head.setdefault("Cookie", f"routerctl_key={KEY}")
        payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if payload is not None and content_type:
            head.setdefault("Content-Type", content_type)
        conn = http.client.HTTPConnection("127.0.0.1", web.port, timeout=20)
        try:
            conn.request(method, path, body=payload, headers=head)
            res = conn.getresponse()
            data = res.read()
            return res.status, res, data
        finally:
            conn.close()

    def call(self, op: str, args: dict[str, Any] | None = None, *, profile: str | None = None, web=None) -> dict:
        body: dict[str, Any] = {"op": op, "args": args or {}}
        if profile:
            body["profile"] = profile
        status, _, data = self.request("POST", "/api/call", body, web=web)
        self.assertEqual(status, 200, data)
        return json.loads(data)

    def wait_for_approval(self) -> dict:
        deadline = time.time() + 10
        while time.time() < deadline:
            _, _, data = self.request("GET", "/api/approvals")
            pending = json.loads(data)["data"]
            if pending:
                return pending[0]
            time.sleep(0.05)
        self.fail("no approval question appeared")


class TestKeepingOthersOut(WebCase):
    def test_without_the_cookie_nothing_is_served(self):
        for path in ("/", "/assets/app.js", "/api/info", "/api/approvals"):
            status, _, _ = self.request("GET", path, cookie=False)
            self.assertEqual(status, 401, path)
        status, _, data = self.request("POST", "/api/call", {"op": "sandboxes.list"}, cookie=False)
        self.assertEqual(status, 401)
        self.assertFalse(json.loads(data)["ok"])

    def test_the_wrong_cookie_is_refused(self):
        status, _, _ = self.request("GET", "/api/info", cookie=False, headers={"Cookie": "routerctl_key=nope"})
        self.assertEqual(status, 401)

    def test_the_key_in_the_address_becomes_a_strict_http_only_cookie(self):
        status, res, _ = self.request("GET", f"/?key={KEY}", cookie=False)
        self.assertEqual(status, 303)
        self.assertEqual(res.getheader("Location"), "/")
        cookie = res.getheader("Set-Cookie")
        self.assertIn(f"routerctl_key={KEY}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_a_wrong_key_in_the_address_gets_no_cookie(self):
        status, res, _ = self.request("GET", "/?key=wrong", cookie=False)
        self.assertEqual(status, 401)
        self.assertIsNone(res.getheader("Set-Cookie"))

    def test_a_foreign_host_header_is_refused_even_with_the_cookie(self):
        status, _, _ = self.request("GET", "/api/info", headers={"Host": f"evil.example:{self.web.port}"})
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", "/api/info", headers={"Host": "127.0.0.1:1"})
        self.assertEqual(status, 403)

    def test_localhost_is_accepted_as_a_host(self):
        status, _, _ = self.request("GET", "/api/info", headers={"Host": f"localhost:{self.web.port}"})
        self.assertEqual(status, 200)

    def test_a_cross_site_post_is_refused(self):
        status, _, data = self.request("POST", "/api/call", {"op": "sandboxes.list"},
                                       headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertFalse(json.loads(data)["ok"])
        self.assertEqual(self.fake.calls, [])  # nothing reached the router

    def test_a_same_origin_post_is_accepted(self):
        origin = f"http://127.0.0.1:{self.web.port}"
        status, _, _ = self.request("POST", "/api/call", {"op": "sandboxes.list"}, headers={"Origin": origin})
        self.assertEqual(status, 200)

    def test_a_post_that_is_not_json_is_refused(self):
        status, _, _ = self.request("POST", "/api/call", raw=b"op=sandboxes.list",
                                    content_type="application/x-www-form-urlencoded")
        self.assertEqual(status, 415)
        self.assertEqual(self.fake.calls, [])

    def test_it_only_listens_on_loopback_unless_told(self):
        store = ConfigStore(self.config, env={})
        with self.assertRaises(UsageError) as ctx:
            make_server(store, {}, {}, host="0.0.0.0", port=0)
        self.assertIn("--allow-remote", ctx.exception.hint)

    def test_a_busy_port_is_a_clear_error(self):
        store = ConfigStore(self.config, env={})
        with self.assertRaises(TransportError) as ctx:
            make_server(store, {}, {}, port=self.web.port)
        self.assertIn("cannot listen", str(ctx.exception))

    def test_responses_carry_the_security_headers(self):
        _, res, _ = self.request("GET", "/")
        self.assertIn("default-src 'none'", res.getheader("Content-Security-Policy"))
        self.assertIn("frame-ancestors 'none'", res.getheader("Content-Security-Policy"))
        self.assertEqual(res.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.getheader("Cache-Control"), "no-store")


class TestCalls(WebCase):
    def test_a_controller_answer_comes_back_as_json(self):
        r = self.call("sandboxes.list")
        self.assertTrue(r["ok"])
        self.assertEqual(r["kind"], "sandboxes")
        self.assertEqual({b["name"] for b in r["data"]}, {"work", "old"})

    def test_arguments_reach_the_controller(self):
        r = self.call("commands.run", {"command": "echo hi", "sandbox": "work"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["kind"], "exec")
        self.assertIn("ran: echo hi", r["data"]["stdout"])
        self.assertEqual(self.fake.inner[-1]["arguments"]["sandbox"], "work")

    def test_a_command_that_fails_reports_its_own_exit_code(self):
        r = self.call("commands.run", {"command": "fail"})
        self.assertEqual((r["ok"], r["exit_code"], r["data"]["exit_code"]), (True, 2, 2))
        self.assertIn("err line", r["data"]["stderr"])

    def test_a_failed_result_is_an_answer_not_an_http_error(self):
        r = self.call("sandboxes.show", {"name": "nope"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "error")
        self.assertTrue(r["message"])

    def test_an_unknown_operation_is_refused(self):
        for op in ("sandboxes.nope", "nope.list", "router.ctx", "sandboxes.__init__", "config", "", "sandboxes.list.x"):
            r = self.call(op)
            self.assertFalse(r["ok"], op)
            self.assertEqual(r["exit_code"], 2, op)
        self.assertEqual(self.fake.calls, [])

    def test_an_argument_the_method_does_not_take_is_refused_by_name(self):
        r = self.call("sandboxes.list", {"nonsense": 1})
        self.assertFalse(r["ok"])
        self.assertIn("nonsense", r["message"])
        self.assertIn("running_only", r["hint"])

    def test_a_missing_required_argument_is_a_clear_failure_not_a_crash(self):
        r = self.call("files.read", {})
        self.assertFalse(r["ok"])
        self.assertEqual(r["exit_code"], 2)
        self.assertIn("path", r["message"])

    def test_bad_bodies_are_400(self):
        for raw in (b"not json", b"[1, 2]", b'{"op": 5}', b'{"op": "sandboxes.list", "profile": 3}'):
            status, _, data = self.request("POST", "/api/call", raw=raw)
            self.assertEqual(status, 400, raw)
            self.assertFalse(json.loads(data)["ok"])

    def test_every_allowed_operation_names_a_real_controller_method(self):
        from routerctl.controllers import Controllers
        from routerctl.settings import Settings

        ctl = Controllers(Settings(url=self.url, token="mcpr_user"), ConfigStore(self.config, env={}))
        for area, methods in ALLOWED.items():
            for method in methods:
                self.assertTrue(callable(getattr(getattr(ctl, area), method, None)), f"{area}.{method}")

    def test_the_token_never_reaches_the_browser(self):
        seen = []
        for op in ("config.show", "router.status", "router.servers", "sandboxes.list"):
            _, _, data = self.request("POST", "/api/call", {"op": op})
            seen.append(data.decode())
        _, _, info = self.request("GET", "/api/info")
        seen.append(info.decode())
        for text in seen:
            self.assertNotIn("mcpr_user", text)

    def test_an_unknown_profile_is_a_failed_result(self):
        r = self.call("sandboxes.list", profile="nobody")
        self.assertFalse(r["ok"])
        self.assertEqual(r["exit_code"], 2)
        self.assertIn("nobody", r["message"])

    def test_options_given_to_the_command_apply_to_every_request(self):
        web = self.start_web(flags={"url": self.url, "sandbox_server": "sandbox"}, ROUTERCTL_URL=None)
        r = self.call("sandboxes.list", web=web)
        self.assertTrue(r["ok"], r)

    def test_login_saves_a_profile_and_the_profile_can_then_be_chosen(self):
        web = self.start_web(ROUTERCTL_TOKEN=None)  # a token in the environment would win over a profile's, as on the CLI
        for name, token in ("mine", "mcpr_user"), ("stale", "mcpr_stale"):
            r = self.call("config.login", {"name": name, "token": token, "verify": False}, web=web)
            self.assertTrue(r["ok"], r)
        shown = self.call("config.show", profile="mine", web=web)
        self.assertEqual(sorted(shown["data"]["profiles"]), ["mine", "stale"])
        for secret in ("mcpr_user", "mcpr_stale"):
            self.assertNotIn(secret, json.dumps(shown))
        self.assertTrue(self.call("sandboxes.list", profile="mine", web=web)["ok"])
        refused = self.call("sandboxes.list", profile="stale", web=web)  # saved, but not a token the router knows
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["exit_code"], 3)

    def test_the_page_can_save_an_admin_token_as_such(self):
        web = self.start_web(ROUTERCTL_TOKEN=None)
        plain = self.call("config.login", {"name": "adm", "token": self.ADMIN}, web=web)  # checked on the MCP endpoint
        self.assertFalse(plain["ok"])
        self.assertIn("admin token", plain["message"])
        self.assertIn("--admin", plain["hint"])
        saved = self.call("config.login", {"name": "adm", "token": self.ADMIN, "admin": True}, web=web)
        self.assertTrue(saved["ok"], saved)
        self.assertIn("accepted an admin token", saved["message"])
        self.assertNotIn(self.ADMIN, json.dumps(self.call("config.show", profile="adm", web=web)))
        self.assertTrue(self.call("admin.servers", profile="adm", web=web)["ok"])


class TestAdmin(WebCase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.start_web(ROUTERCTL_TOKEN=self.ADMIN)

    def test_tokens_carry_their_state_and_a_new_one_is_shown_once(self):
        issued = self.call("admin.issue_token", {"identity": "alice", "connection": "claude", "ttl_seconds": 3600,
                                                 "label": "laptop"}, web=self.admin)
        self.assertTrue(issued["ok"], issued)
        self.assertEqual(issued["kind"], "token")
        secret = issued["data"]["token"]
        self.assertTrue(secret)
        self.assertEqual(issued["data"]["record"]["state"], "active")
        listed = self.call("admin.tokens", web=self.admin)
        self.assertEqual(listed["kind"], "tokens")
        self.assertEqual([t["state"] for t in listed["data"]], ["active"])
        self.assertNotIn(secret, json.dumps(listed))
        tid = listed["data"][0]["id"]
        self.assertTrue(self.call("admin.revoke_token", {"token_id": tid}, web=self.admin)["ok"])
        after = self.call("admin.tokens", web=self.admin)
        self.assertEqual(after["data"][0]["state"], "revoked")

    def test_identities_roundtrip(self):
        r = self.call("admin.set_identity", {"name": "bob", "grants": ["sandbox.*"], "accounts": ["github:1"]},
                      web=self.admin)
        self.assertTrue(r["ok"], r)
        names = [i["name"] for i in self.call("admin.identities", web=self.admin)["data"]]
        self.assertEqual(sorted(names), ["alice", "bob"])

    def test_settings_are_read_and_changed_and_a_restart_is_announced(self):
        listed = self.call("admin.settings", web=self.admin)
        self.assertEqual((listed["ok"], listed["kind"]), (True, "settings"))
        by_key = {s["key"]: s for s in listed["data"]}
        self.assertEqual((by_key["max_ttl_days"]["value"], by_key["oauth_grant_days"]["restart"]), (365, True))
        saved = self.call("admin.set_settings", {"changes": {"max_ttl_days": "90d", "oauth_grant_days": 60}}, web=self.admin)
        self.assertTrue(saved["ok"], saved)
        self.assertEqual({s["key"]: s["value"] for s in saved["data"]}["max_ttl_days"], 90)
        self.assertEqual(len(saved["notes"]), 1)
        self.assertIn("oauth_grant_days", saved["notes"][0])
        refused = self.call("admin.set_settings", {"changes": {"default_ttl_days": 999}}, web=self.admin)
        self.assertEqual((refused["ok"], refused["exit_code"]), (False, 1))
        self.assertIn("cannot be above max_ttl_days", refused["message"])

    def test_a_user_token_may_not_change_settings(self):
        r = self.call("admin.set_settings", {"changes": {"max_ttl_days": 90}})
        self.assertEqual((r["ok"], r["exit_code"]), (False, 3))

    def test_a_user_token_may_not_administer(self):
        r = self.call("admin.identities")
        self.assertFalse(r["ok"])
        self.assertEqual(r["exit_code"], 3)


class TestAdminPage(WebCase):
    """The calls the Admin page makes, with the arguments its forms build."""

    def setUp(self) -> None:
        super().setUp()
        self.admin = self.start_web(ROUTERCTL_TOKEN=self.ADMIN)

    def identity(self, name):
        return next(i for i in self.call("admin.identities", web=self.admin)["data"] if i["name"] == name)

    def connection(self, identity, name):
        return next(c for c in self.identity(identity)["connections"] if c["name"] == name)

    def test_the_lists_the_page_reads_have_the_fields_it_shows(self):
        alice = self.identity("alice")
        self.assertEqual(set(alice), {"name", "grants", "accounts", "disabled", "icon", "connections"})
        self.assertEqual(set(alice["connections"][0]), {"name", "grants", "profile", "disabled", "group", "icon"})
        profile = self.call("admin.profiles", web=self.admin)["data"][0]
        self.assertEqual(set(profile), {"name", "expose", "exposable", "alias", "auto_expose", "alias_expose", "icon"})
        server = self.call("admin.servers", web=self.admin)["data"][0]
        self.assertTrue({"name", "transport", "description", "disabled", "notices", "skills"}.issubset(set(server)))
        self.assertTrue({"connected", "session_count", "sessions", "managed", "last_error", "endpoint"}.issubset(set(server)))
        key = self.call("admin.public_key", web=self.admin)
        self.assertEqual(key["kind"], "key")
        self.assertIn("BEGIN PUBLIC KEY", key["data"])
        self.assertEqual(self.call("admin.revocations", web=self.admin)["data"], [])

    def test_logs_and_server_config_management_work_through_web_api(self):
        logs = self.call("admin.logs", {"limit": 50}, web=self.admin)
        self.assertTrue(logs["ok"], logs)
        self.assertGreaterEqual(len(logs["data"]["entries"]), 1)
        cfg = self.call("admin.server_config", {"server": "sandbox"}, web=self.admin)
        self.assertTrue(cfg["ok"], cfg)
        self.assertEqual(cfg["data"]["config"]["headers"]["Authorization"], "••••••")
        saved = self.call("admin.set_server", {"server": "custom", "config": {"url": "http://127.0.0.1:9999/mcp"}}, web=self.admin)
        self.assertTrue(saved["ok"], saved)
        probed = self.call("admin.server_action", {"server": "custom", "action": "probe"}, web=self.admin)
        self.assertTrue(probed["ok"] and probed["data"]["ok"], probed)
        slog = self.call("admin.server_log", {"server": "broken"}, web=self.admin)
        self.assertTrue(slog["ok"] and slog["data"]["exists"], slog)
        deleted = self.call("admin.remove_server", {"server": "custom"}, web=self.admin)
        self.assertTrue(deleted["ok"], deleted)

    def test_the_tree_the_page_draws_has_every_field_and_each_tokens_state(self):
        self.call("admin.issue_token", {"identity": "alice", "connection": "claude", "label": "x"}, web=self.admin)
        tree = self.call("admin.tree", web=self.admin)
        self.assertEqual((tree["ok"], tree["kind"], tree["notes"]), (True, "tree", []))
        alice = tree["data"][0]
        self.assertEqual(set(alice), {"name", "grants", "accounts", "disabled", "icon", "known", "connections"})
        self.assertEqual([c["name"] for c in alice["connections"]], ["chatgpt", "claude"])
        seen, stored = alice["connections"]
        self.assertEqual(set(stored), {"name", "stored", "grants", "profile", "disabled", "group", "icon", "first_seen", "last_seen", "tokens"})
        self.assertEqual((seen["stored"], seen["last_seen"], seen["tokens"]), (False, 1_900_003_600, []))
        self.assertEqual((stored["stored"], [t["state"] for t in stored["tokens"]]), (True, ["active"]))

    def test_icons_and_connection_groups_round_trip_through_web_api(self):
        r1 = self.call("admin.set_identity", {"name": "alice", "icon": "preset:crown"}, web=self.admin)
        self.assertTrue(r1["ok"] and r1["data"][0]["icon"] == "preset:crown", r1)
        r2 = self.call("admin.set_connection", {"identity": "alice", "name": "claude", "group": "Anthropic", "icon": "preset:anthropic"}, web=self.admin)
        self.assertTrue(r2["ok"], r2)
        r3 = self.call("admin.set_profile", {"name": "lean", "icon": "glyph:⚡"}, web=self.admin)
        self.assertTrue(r3["ok"] and r3["data"][0]["icon"] == "glyph:⚡", r3)
        r4 = self.call("admin.set_group", {"name": "Anthropic", "icon": "preset:sparkles"}, web=self.admin)
        self.assertTrue(r4["ok"], r4)
        groups = self.call("admin.groups", web=self.admin)
        self.assertTrue(groups["ok"] and groups["data"]["Anthropic"]["icon"] == "preset:sparkles", groups)
        # Clearing with empty string removes custom icon and restores auto
        self.assertTrue(self.call("admin.set_group", {"name": "Anthropic", "icon": ""}, web=self.admin)["ok"])
        self.assertEqual(self.call("admin.groups", web=self.admin)["data"], {})

    def test_a_connection_that_allows_nothing_reaches_the_page_as_an_empty_list_not_as_null(self):
        # the page tells "no narrowing" (null) from "nothing allowed" ([]) by this difference
        self.fake.identities["alice"]["connections"]["claude"]["grants"] = []
        conns = {c["name"]: c for c in self.call("admin.tree", web=self.admin)["data"][0]["connections"]}
        self.assertEqual(conns["claude"]["grants"], [])
        self.assertIsNone(conns["chatgpt"]["grants"])
        self.fake.identities["alice"]["connections"]["claude"]["grants"] = ["sandbox.*"]
        conns = {c["name"]: c for c in self.call("admin.tree", web=self.admin)["data"][0]["connections"]}
        self.assertEqual(conns["claude"]["grants"], ["sandbox.*"])

    def test_the_catalog_the_selectors_read_has_servers_with_tools(self):
        catalog = self.call("admin.catalog", web=self.admin)
        self.assertEqual(catalog["kind"], "catalog")
        sandbox = next(s for s in catalog["data"] if s["name"] == "sandbox")
        self.assertEqual(set(sandbox), {"name", "description", "disabled", "loaded", "tools", "error"})
        self.assertEqual(sandbox["tools"][0], {"name": "sandbox_list", "description": "List sandboxes."})
        one = self.call("admin.catalog", {"load": True, "server": "demo"}, web=self.admin)
        self.assertEqual([t["name"] for s in one["data"] for t in s["tools"]], ["add"])
        unknown = self.call("admin.catalog", {"server": "nope"}, web=self.admin)
        self.assertEqual((unknown["ok"], unknown["exit_code"]), (False, 2))

    def test_a_token_form_sends_seconds_grants_and_use_and_the_secret_is_only_in_the_answer(self):
        issued = self.call("admin.issue_token", {"identity": "alice", "connection": "ci", "use": "admin",
                                                 "label": "", "ttl_seconds": 2592000, "grants": ["sandbox.*", "files.read"]},
                           web=self.admin)
        self.assertTrue(issued["ok"], issued)
        record = issued["data"]["record"]
        self.assertEqual((record["use"], record["state"], record["grants"]), ("admin", "active", ["sandbox.*", "files.read"]))
        self.assertTrue(30 * 86400 - 60 < record["expires"] - int(time.time()) <= 30 * 86400)
        self.assertTrue(any("only time" in n for n in issued["notes"]))
        self.assertTrue(any("admin token" in n for n in issued["notes"]))
        self.assertNotIn(issued["data"]["token"], json.dumps(self.call("admin.tokens", web=self.admin)))

    def test_a_token_for_an_identity_the_router_does_not_know_is_a_failed_result(self):
        r = self.call("admin.issue_token", {"identity": "nobody", "connection": "x", "use": "mcp", "label": ""}, web=self.admin)
        self.assertEqual((r["ok"], r["exit_code"]), (False, 1))
        self.assertIn("nobody", r["message"])

    def test_a_connection_form_without_grants_leaves_them_and_allow_nothing_sends_an_empty_list(self):
        saved = self.call("admin.set_connection", {"identity": "alice", "name": "phone", "profile": "lean",
                                                   "disabled": False, "grants": ["sandbox.*"]}, web=self.admin)
        self.assertTrue(saved["ok"], saved)
        self.assertEqual(self.connection("alice", "phone")["profile"], "lean")
        # the form with the grants field left empty sends no grants at all, and an empty profile removes the profile
        again = self.call("admin.set_connection", {"identity": "alice", "name": "phone", "profile": "", "disabled": True},
                          web=self.admin)
        self.assertTrue(again["ok"], again)
        phone = self.connection("alice", "phone")
        self.assertEqual(phone["grants"], ["sandbox.*"])
        self.assertTrue(phone["disabled"])
        self.assertFalse(phone["profile"])
        self.call("admin.set_connection", {"identity": "alice", "name": "phone", "profile": "", "disabled": False,
                                           "grants": []}, web=self.admin)
        self.assertEqual(self.connection("alice", "phone")["grants"], [])

    def test_a_connection_with_an_unknown_profile_is_refused_in_words(self):
        r = self.call("admin.set_connection", {"identity": "alice", "name": "tablet", "profile": "missing", "disabled": False},
                      web=self.admin)
        self.assertFalse(r["ok"])
        self.assertIn("missing", r["message"])

    def test_the_identity_form_sends_what_it_shows_and_the_toggle_only_the_flag(self):
        self.call("admin.set_identity", {"name": "carol", "grants": ["files.read"], "accounts": ["github:9"],
                                         "disabled": False}, web=self.admin)
        self.call("admin.set_identity", {"name": "carol", "disabled": True}, web=self.admin)  # the Disable button
        carol = self.identity("carol")
        self.assertEqual((carol["grants"], carol["accounts"], carol["disabled"]), (["files.read"], ["github:9"], True))
        self.call("admin.set_identity", {"name": "carol", "grants": [], "accounts": [], "disabled": False}, web=self.admin)
        carol = self.identity("carol")
        self.assertEqual((carol["grants"], carol["accounts"], carol["disabled"]), ([], [], False))

    def test_an_identity_is_removed_by_name(self):
        self.call("admin.set_identity", {"name": "dave", "grants": [], "accounts": [], "disabled": False}, web=self.admin)
        gone = self.call("admin.remove_identity", {"name": "dave"}, web=self.admin)
        self.assertTrue(gone["ok"], gone)
        names = [i["name"] for i in self.call("admin.identities", web=self.admin)["data"]]
        self.assertNotIn("dave", names)
        self.assertFalse(self.call("admin.remove_identity", {"name": "dave"}, web=self.admin)["ok"])

    def test_a_profile_form_saves_lists_aliases_and_flags_and_a_flag_left_out_stays(self):
        saved = self.call("admin.set_profile", {"name": "work", "expose": ["files.*"], "exposable": [],
                                                "alias": {"run": "sandbox.run_command"}, "auto_expose": True}, web=self.admin)
        self.assertTrue(saved["ok"], saved)
        work = next(p for p in self.call("admin.profiles", web=self.admin)["data"] if p["name"] == "work")
        self.assertEqual((work["expose"], work["exposable"], work["alias"]), (["files.*"], [], {"run": "sandbox.run_command"}))
        self.assertEqual((work["auto_expose"], work["alias_expose"]), (True, None))
        self.call("admin.set_profile", {"name": "work", "expose": [], "exposable": [], "alias": {}}, web=self.admin)
        work = next(p for p in self.call("admin.profiles", web=self.admin)["data"] if p["name"] == "work")
        self.assertEqual((work["expose"], work["alias"], work["auto_expose"]), ([], {}, True))
        clash = self.call("admin.set_profile", {"name": "bad", "alias": {"call": "x.y"}}, web=self.admin)
        self.assertFalse(clash["ok"])
        self.assertIn("collides", clash["message"])

    def test_a_manifest_is_data_and_a_server_without_one_says_so_in_words(self):
        with_one = self.call("admin.manifest", {"server": "sandbox"}, web=self.admin)
        self.assertEqual((with_one["ok"], with_one["data"]), (True, {"name": "sandbox"}))
        without = self.call("admin.manifest", {"server": "files"}, web=self.admin)
        self.assertEqual((without["ok"], without["data"]), (True, None))
        self.assertIn("no manifest", without["message"])
        unknown = self.call("admin.manifest", {"server": "nope"}, web=self.admin)
        self.assertFalse(unknown["ok"])

    def test_a_token_that_is_not_an_admin_token_gets_the_answer_the_gate_explains(self):
        for op in ("admin.identities", "admin.profiles"):
            r = self.call(op)
            self.assertEqual((r["ok"], r["exit_code"]), (False, 3), op)
            self.assertTrue(r["message"])

    def test_the_connection_page_knows_an_admin_profile_for_what_it_is(self):
        r = self.call("router.status", web=self.admin)
        self.assertEqual((r["ok"], r["data"]["admin"], r["data"]["admin_only"]), (True, True, True))
        self.assertIsNone(r["data"]["server"])


class TestChatHandle(WebCase):
    def test_a_handle_is_kept_for_the_profile_and_can_be_forgotten(self):
        before = self.call("sandboxes.set_defaults", {"sandbox": "work"})
        self.assertEqual((before["ok"], before["exit_code"]), (False, 2))  # defaults belong to a handle: none yet
        self.call("sandboxes.list")
        self.assertIsNone(self.fake.inner[-1]["handle"])
        opened = self.call("router.open_handle")
        self.assertTrue(opened["ok"], opened)
        handle = opened["data"]
        self.assertTrue(handle.startswith("rh_"))
        info = json.loads(self.request("GET", "/api/info")[2])
        self.assertEqual(list(info["data"]["handles"].values()), [handle])
        self.call("sandboxes.list")  # a later request carries it
        self.assertEqual(self.fake.inner[-1]["handle"], handle)
        self.assertTrue(self.call("web.forget_handle")["ok"])
        info = json.loads(self.request("GET", "/api/info")[2])
        self.assertEqual(info["data"]["handles"], {})
        self.call("sandboxes.list")
        self.assertIsNone(self.fake.inner[-1]["handle"])


class TestSandboxPages(WebCase):
    """What the Sandboxes and Terminal pages ask for, as the page sends it."""

    def test_the_limits_and_the_images_come_back_as_data(self):
        limits = self.call("sandboxes.backends")
        self.assertEqual(limits["kind"], "backends")
        self.assertEqual(sorted(limits["data"]), ["backends", "ceilings", "defaults", "profiles", "requestable_folder_mappings"])
        images = self.call("sandboxes.images", {"backend": "docker"})
        self.assertEqual([i["ref"] for i in images["data"]], ["python:3.12-slim"])

    def test_a_sandbox_is_created_from_the_form_and_destroyed(self):
        made = self.call("sandboxes.create", {"name": "form", "image": "python:3.12-slim", "cpus": 0.5, "memory_mb": 512,
                                              "env": ["A=1", "B=two words"], "ttl_seconds": 3600, "start": False})
        self.assertTrue(made["ok"], made)
        box = made["data"][0]
        self.assertEqual((box["name"], box["cpus"], box["memory_mb"]), ("form", 0.5, 512))
        self.assertEqual((box["env_names"], box["expires_in_seconds"], box["state"]), (["A", "B"], 3600, "stopped"))
        sent = self.fake.inner[-1]["arguments"]
        self.assertEqual(sent["env"], {"A": "1", "B": "two words"})  # the page sends NAME=value lines, the controller parses them
        started = self.call("sandboxes.start", {"name": "form"})
        self.assertEqual(started["data"][0]["state"], "running")
        self.assertTrue(self.call("sandboxes.extend", {"seconds": 600, "name": "form"})["ok"])
        gone = self.call("sandboxes.destroy", {"name": "form"})
        self.assertTrue(gone["ok"], gone)
        self.assertNotIn("form", self.fake.sandboxes)

    def test_the_edit_dialog_changes_limits_and_the_page_reads_what_happened_to_each(self):
        done = self.call("sandboxes.update", {"name": "work", "cpus": 2, "memory_mb": 2048})
        self.assertTrue(done["ok"], done)
        box = done["data"][0]
        self.assertEqual((box["cpus"], box["memory_mb"]), (2.0, 2048))
        self.assertEqual(box["extra"]["applied"], {"cpus": "live", "memory_mb": "live"})
        later = self.call("sandboxes.update", {"name": "old", "pids": 64})
        self.assertEqual(later["data"][0]["extra"]["applied"], {"pids": "saved"})
        self.assertEqual(len(later["notes"]), 1)
        refused = self.call("sandboxes.update", {"name": "work"})
        self.assertEqual((refused["ok"], refused["exit_code"]), (False, 2))

    def test_a_bad_environment_line_is_a_usage_error_and_nothing_is_created(self):
        bad = self.call("sandboxes.create", {"name": "nope", "env": ["not an assignment"]})
        self.assertEqual((bad["ok"], bad["exit_code"]), (False, 2))
        self.assertNotIn("nope", self.fake.sandboxes)

    def test_an_image_can_be_pulled_and_one_in_use_is_not_removed(self):
        self.assertTrue(self.call("sandboxes.pull_image", {"image": "alpine:3.20"})["ok"])
        refs = [i["ref"] for i in self.call("sandboxes.images")["data"]]
        self.assertIn("alpine:3.20", refs)
        self.assertTrue(self.call("sandboxes.remove_image", {"image": "alpine:3.20"})["ok"])
        busy = self.call("sandboxes.remove_image", {"image": "python:3.12-slim"})  # `work` uses it
        self.assertFalse(busy["ok"])
        self.assertIn("in use", busy["message"])

    def test_a_command_is_checked_without_running_it(self):
        ok = self.call("commands.check", {"command": "ls", "sandbox": "work"})
        self.assertEqual((ok["kind"], ok["data"]["action"], ok["data"]["would"]), ("check", "allow", "run"))
        bad = self.call("commands.check", {"command": "rm -rf /tmp/x"})
        self.assertEqual(bad["data"]["action"], "block")
        self.assertEqual({c["tool"] for c in self.fake.inner}, {"check_command"})

    def test_a_command_runs_with_its_folder_session_and_time_limit(self):
        r = self.call("commands.run", {"command": "ls", "sandbox": "work", "cwd": "/workspace/proj", "timeout": 30,
                                       "session": "web", "stdin": "x"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["stdout"].strip(), "ran: ls")
        sent = self.fake.inner[-1]["arguments"]
        self.assertEqual((sent["cwd"], sent["session"], sent["timeout_seconds"], sent["stdin"]), ("/workspace/proj", "web", 30, "x"))
        self.assertEqual(self.call("commands.run", {"command": "   "})["exit_code"], 2)
        self.assertEqual(self.call("commands.run", {"command": "ls", "timeout": 0})["exit_code"], 2)

    def test_shell_sessions_can_be_listed_and_reset(self):
        info = self.call("commands.shell_info", {"sandbox": "work"})
        self.assertEqual([s["name"] for s in info["data"]["sessions"]["open"]], ["default"])
        done = self.call("commands.reset_session", {"session": "default", "sandbox": "work"})
        self.assertTrue(done["ok"], done)
        self.assertEqual(self.fake.shell_resets, [{"sandbox": "work", "session": "default"}])

    def test_defaults_belong_to_the_chat_handle(self):
        without = self.call("sandboxes.show_defaults")
        self.assertEqual((without["ok"], without["exit_code"]), (False, 2))
        handle = self.call("router.open_handle")["data"]
        said = self.call("sandboxes.set_defaults", {"sandbox": "work", "lean": True})
        self.assertTrue(said["ok"], said)
        self.assertEqual(self.fake.defaults[handle]["input"], {"sandbox": "work"})
        self.assertEqual(self.fake.defaults[handle]["output"]["status"], False)
        self.assertIn("work", self.call("sandboxes.show_defaults")["message"])
        nothing = self.call("sandboxes.set_defaults", {})
        self.assertEqual((nothing["ok"], nothing["exit_code"]), (False, 2))


class TestFilesPage(WebCase):
    """What the Files page asks for. The server answers in text; the page parses the listing, so its format is pinned here."""

    def test_a_listing_names_the_folder_and_puts_folders_first(self):
        self.call("files.write", {"path": "/workspace/a.txt", "content": "hello"})
        self.call("files.write", {"path": "/workspace/sub/b.py", "content": "x = 1\n"})
        self.call("files.mkdir", {"path": "/workspace/empty"})
        plain = self.call("files.ls", {})
        self.assertEqual(plain["kind"], "text")
        self.assertEqual(plain["data"].splitlines(), ["/workspace  (3 entries)", "[DIR]  empty/", "[DIR]  sub/", "[FILE] a.txt"])
        detailed = self.call("files.ls", {"details": True})["data"].splitlines()
        self.assertEqual(detailed[3], "[FILE] a.txt  5 B  2026-12-20 10:00:00Z")
        self.assertEqual(detailed[1], "[DIR]  empty/  2026-12-20 10:00:00Z")
        inner = self.call("files.ls", {"path": "sub", "details": True})["data"].splitlines()
        self.assertEqual(inner[0], "/workspace/sub  (1 entries)")
        refused = self.call("files.ls", {"path": "a.txt"})
        self.assertEqual((refused["ok"], refused["message"]), (False, "not a directory"))

    def test_a_new_file_does_not_replace_and_a_saved_one_does(self):
        first = self.call("files.write", {"path": "/workspace/n.txt", "content": "one", "overwrite": False})
        self.assertTrue(first["ok"], first)
        clash = self.call("files.write", {"path": "/workspace/n.txt", "content": "two", "overwrite": False})
        self.assertFalse(clash["ok"])
        self.assertIn("exists", clash["message"])
        self.assertEqual(self.call("files.read", {"path": "/workspace/n.txt"})["data"], "one")
        self.assertTrue(self.call("files.write", {"path": "/workspace/n.txt", "content": "two", "overwrite": True})["ok"])
        self.assertEqual(self.call("files.read", {"path": "n.txt"})["data"], "two")  # a relative path is the same file

    def test_a_long_file_is_cut_with_a_trailer_that_says_where_to_continue(self):
        self.call("files.write", {"path": "/workspace/long.txt", "content": "aaaa\nbbbb\ncccc\ndddd\n"})
        self.fake.read_budget = 10
        first = self.call("files.read", {"path": "/workspace/long.txt"})["data"]
        self.assertEqual(first, "aaaa\nbbbb\n\n\n[truncated at 10-byte limit; continue with start_line=3]")
        rest = self.call("files.read", {"path": "/workspace/long.txt", "start_line": 3})["data"]
        self.assertEqual(rest, "cccc\ndddd\n")
        self.assertEqual(self.call("files.read", {"path": "/workspace/nope.txt"})["message"], "no such file: /workspace/nope.txt")

    def test_folders_are_made_moved_copied_and_deleted(self):
        self.call("files.write", {"path": "/workspace/d/f.txt", "content": "f"})
        self.assertTrue(self.call("files.copy", {"source": "/workspace/d", "destination": "/workspace/d2"})["ok"])
        self.assertTrue(self.call("files.move", {"source": "/workspace/d2/f.txt", "destination": "/workspace/g.txt"})["ok"])
        clash = self.call("files.copy", {"source": "/workspace/g.txt", "destination": "/workspace/d/f.txt"})
        self.assertIn("exists", clash["message"])
        self.assertTrue(self.call("files.copy", {"source": "/workspace/g.txt", "destination": "/workspace/d/f.txt",
                                                 "overwrite": True})["ok"])
        kept = self.call("files.delete", {"path": "/workspace/d"})
        self.assertEqual((kept["ok"], "recursive" in kept["message"]), (False, True))
        self.assertTrue(self.call("files.delete", {"path": "/workspace/d", "recursive": True})["ok"])
        names = self.call("files.ls", {})["data"].splitlines()[1:]
        self.assertEqual(names, ["[DIR]  d2/", "[FILE] g.txt"])

    def test_files_are_found_by_name_and_by_content(self):
        self.call("files.write", {"path": "/workspace/src/app.py", "content": "import os\nprint(1)\n"})
        self.call("files.write", {"path": "/workspace/src/notes.md", "content": "Print later\n"})
        found = self.call("files.find", {"pattern": "*.py", "path": "/workspace"})["data"]
        self.assertEqual(found, "/workspace/src/app.py")
        self.assertEqual(self.call("files.find", {"pattern": "*.zip"})["data"], "no matches")
        hits = self.call("files.grep", {"pattern": "print", "path": "/workspace"})["data"].splitlines()
        self.assertEqual(hits, ["/workspace/src/app.py:2: print(1)", "/workspace/src/notes.md:1: Print later"])
        exact = self.call("files.grep", {"pattern": "print", "case_sensitive": True, "file_glob": "*.py"})["data"]
        self.assertEqual(exact, "/workspace/src/app.py:2: print(1)")
        self.assertIn("bad regular expression", self.call("files.grep", {"pattern": "(", "regex": True})["message"])
        self.assertEqual(self.call("files.grep", {"pattern": ""})["exit_code"], 2)

    def test_a_file_can_be_inspected(self):
        self.call("files.write", {"path": "/workspace/i.txt", "content": "abc"})
        info = json.loads(self.call("files.stat", {"path": "/workspace/i.txt", "include_hash": True})["data"])
        self.assertEqual((info["type"], info["size"]), ("file", 3))
        self.assertEqual(info["sha256"], "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")

    def test_text_is_replaced_once_or_everywhere_and_a_preview_changes_nothing(self):
        self.call("files.write", {"path": "/workspace/e.txt", "content": "one\ntwo\ntwo\n"})
        preview = self.call("files.edit", {"path": "/workspace/e.txt", "old": "one", "new": "1", "dry_run": True})
        self.assertTrue(preview["data"].startswith("[dry run - nothing written]\n"), preview)
        self.assertEqual(self.call("files.read", {"path": "/workspace/e.txt"})["data"], "one\ntwo\ntwo\n")
        twice = self.call("files.edit", {"path": "/workspace/e.txt", "old": "two", "new": "2"})
        self.assertEqual((twice["ok"], "matches 2 places" in twice["message"]), (False, True))
        every = self.call("files.edit", {"path": "/workspace/e.txt", "old": "two", "new": "2", "replace_all": True})
        self.assertTrue(every["ok"], every)
        self.assertEqual(self.call("files.read", {"path": "/workspace/e.txt"})["data"], "one\n2\n2\n")
        self.assertIn("not found", self.call("files.edit", {"path": "/workspace/e.txt", "old": "zzz", "new": "y"})["message"])
        self.assertEqual(self.call("files.edit", {"path": "/workspace/e.txt", "old": "", "new": "x"})["exit_code"], 2)

    def test_a_tree_is_drawn_with_the_servers_connectors(self):
        self.call("files.write", {"path": "/workspace/t/a.py", "content": "x"})
        self.call("files.write", {"path": "/workspace/t/sub/b.py", "content": "x"})
        self.call("files.mkdir", {"path": "/workspace/t/empty"})
        tree = self.call("files.tree", {"path": "/workspace/t"})["data"].splitlines()
        self.assertEqual(tree, ["/workspace/t/", "|-- empty/", "|-- sub/", "|   `-- b.py", "`-- a.py"])
        shallow = self.call("files.tree", {"path": "/workspace/t", "max_depth": 1})["data"].splitlines()
        self.assertEqual(shallow, ["/workspace/t/", "|-- empty/", "|-- sub/", "`-- a.py"])

    def test_a_file_is_transferred_between_sandboxes_and_the_host_is_refused(self):
        self.call("files.write", {"path": "/workspace/t.txt", "content": "payload"})
        done = self.call("files.transfer", {"source_path": "/workspace/t.txt", "destination_path": "/workspace/t2.txt",
                                            "source_sandbox": "work", "destination_sandbox": "old"})
        self.assertTrue(done["ok"], done)
        self.assertEqual(self.fake.files[("old", "/workspace/t2.txt")], "payload")
        again = self.call("files.transfer", {"source_path": "/workspace/t.txt", "destination_path": "/workspace/t2.txt",
                                             "source_sandbox": "work", "destination_sandbox": "old"})
        self.assertIn("exists", again["message"])
        host = self.call("files.transfer", {"source_path": "/workspace/t.txt", "destination_path": "/x", "destination_sandbox": "host"})
        self.assertIn("not enabled", host["message"])

    def test_every_call_names_the_sandbox_the_page_chose(self):
        self.call("files.ls", {"sandbox": "old", "details": True})
        self.assertEqual(self.fake.inner[-1]["arguments"]["sandbox"], "old")
        self.assertEqual(self.fake.inner[-1]["arguments"]["details"], True)


class TestApprovals(WebCase):
    def run_in_background(self, op: str, args: dict[str, Any]) -> dict:
        out: dict[str, Any] = {}

        def work() -> None:
            out["result"] = self.call(op, args)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        out["thread"] = thread
        return out

    def test_a_question_waits_for_the_page_and_an_approval_lets_the_request_finish(self):
        bg = self.run_in_background("sandboxes.create", {"name": "net1", "network": "outbound"})
        question = self.wait_for_approval()
        self.assertIn("outbound network", question["message"])
        self.assertEqual(question["operation"], "sandboxes.create")
        self.assertTrue(bg["thread"].is_alive())  # still waiting for a person
        status, _, _ = self.request("POST", f"/api/approvals/{question['id']}", {"approve": True})
        self.assertEqual(status, 200)
        bg["thread"].join(10)
        self.assertTrue(bg["result"]["ok"], bg["result"])
        self.assertIn("net1", self.fake.sandboxes)
        self.assertEqual(json.loads(self.request("GET", "/api/approvals")[2])["data"], [])

    def test_a_refusal_declines_it(self):
        bg = self.run_in_background("sandboxes.create", {"name": "net2", "network": "outbound"})
        question = self.wait_for_approval()
        self.request("POST", f"/api/approvals/{question['id']}", {"approve": False})
        bg["thread"].join(10)
        self.assertFalse(bg["result"]["ok"])
        self.assertIn("declined", bg["result"]["message"])
        self.assertNotIn("net2", self.fake.sandboxes)

    def test_nothing_approves_on_its_own(self):
        web = self.start_web(approval_timeout=0.3)
        r = self.call("sandboxes.create", {"name": "net3", "network": "outbound"}, web=web)
        self.assertFalse(r["ok"])  # nobody answered within the time allowed: declined
        self.assertNotIn("net3", self.fake.sandboxes)

    def test_a_question_that_is_gone_or_a_bad_answer_is_an_error(self):
        status, _, _ = self.request("POST", "/api/approvals/deadbeef", {"approve": True})
        self.assertEqual(status, 404)
        status, _, _ = self.request("POST", "/api/approvals/deadbeef", {"approve": "yes"})
        self.assertEqual(status, 400)

    def test_control_characters_in_the_question_are_made_harmless(self):
        approvals = Approvals(timeout=5)
        answers: list[dict] = []
        thread = threading.Thread(
            target=lambda: answers.append(approvals.elicitor("x")("run \x1b[31mthis\x07", {"properties": {"ok": {"type": "boolean"}}})),
            daemon=True)
        thread.start()
        deadline = time.time() + 5
        while not approvals.pending() and time.time() < deadline:
            time.sleep(0.02)
        pending = approvals.pending()
        self.assertEqual(pending[0]["message"], "run ?[31mthis?")
        self.assertTrue(approvals.answer(pending[0]["id"], True))
        thread.join(5)
        self.assertEqual(answers, [{"action": "accept", "content": {"ok": True}}])

    def test_a_question_that_is_not_yes_or_no_is_declined_at_once(self):
        approvals = Approvals(timeout=5)
        answer = approvals.elicitor("x")("name?", {"properties": {"name": {"type": "string"}}})
        self.assertEqual(answer, {"action": "decline"})
        self.assertEqual(approvals.pending(), [])


class TestStaticPage(WebCase):
    def test_the_page_and_its_assets_are_served(self):
        status, res, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", res.getheader("Content-Type"))
        self.assertEqual(data.decode(), INDEX)
        status, res, data = self.request("GET", "/assets/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", res.getheader("Content-Type"))

    def test_nothing_outside_the_static_folder_is_served(self):
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt", "/..%2fsecret.txt",
                     "/assets/%00.js", "//etc/passwd"):
            status, _, data = self.request("GET", path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"outside the static folder", data, path)

    def test_a_missing_file_is_404(self):
        self.assertEqual(self.request("GET", "/assets/none.js")[0], 404)

    def test_an_unbuilt_page_says_how_to_build_it(self):
        (self.static / "index.html").unlink()
        status, _, data = self.request("GET", "/")
        self.assertEqual(status, 503)
        self.assertIn(b"npm run build", data)


class TestCommandLine(CliCase):
    def test_the_command_is_listed_and_documented(self):
        out = self.run_cli("web", "--help")
        self.assertEqual(out.code, 0, out.err)
        for word in ("--port", "--allow-remote", "--no-open"):
            self.assertIn(word, out.out)
        self.assertIn("web", self.run_cli("--help").out)

    def test_a_bad_port_is_a_usage_error_and_nothing_starts(self):
        out = self.run_cli("web", "--port", "70000", "--no-open")
        self.assertEqual(out.code, 2, out.err)
        self.assertIn("port", out.err)

    def test_a_non_loopback_address_needs_allow_remote(self):
        out = self.run_cli("web", "--host", "0.0.0.0", "--port", "0", "--no-open")
        self.assertEqual(out.code, 2, out.err)
        self.assertIn("--allow-remote", out.err)


if __name__ == "__main__":
    unittest.main()
