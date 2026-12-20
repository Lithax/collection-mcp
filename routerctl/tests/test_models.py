"""Model-layer tests: settings, parsers, the MCP transport and the three gateways, against the fake router."""
from __future__ import annotations

import os
import socket
import stat
import tempfile
import time
import unittest
from pathlib import Path

from routerctl.errors import AuthError, ConfigError, CtlError, RemoteError, TransportError
from routerctl.models.admin import AdminGateway
from routerctl.models.mcp_http import McpHttpClient
from routerctl.models.router import RouterGateway
from routerctl.models.sandbox import SandboxGateway
from routerctl.models.types import (CatalogServer, Connection, ConnectionNode, IssuedToken, Sandbox, Setting, TokenRecord,
                                    parse_exec, to_jsonable)
from routerctl.settings import ConfigStore, Settings, check_token, mask, normalize_url, resolve
from tests.fakes import FakeRouter


# -- pure: no network -----------------------------------------------------------------------------------------
class TestParseExec(unittest.TestCase):
    def test_status_line_and_both_sections(self):
        r = parse_exec("exit code: 3  (0.52s)\n--- stdout ---\nhi\n--- stderr ---\nboom")
        self.assertEqual((r.exit_code, r.stdout, r.stderr, r.duration), (3, "hi", "boom", 0.52))
        self.assertFalse(r.ok)
        self.assertEqual(r.returncode, 3)

    def test_lean_layout_is_just_the_output(self):
        r = parse_exec("hello\nworld")
        self.assertEqual((r.exit_code, r.stdout, r.stderr), (0, "hello\nworld", ""))
        self.assertTrue(r.ok)

    def test_no_output_marker_is_not_output(self):
        r = parse_exec("exit code: 1  (0.01s)\n--- stdout ---\n(no output)")
        self.assertEqual((r.exit_code, r.stdout), (1, ""))

    def test_timeout_kill_and_signal_follow_shell_conventions(self):
        self.assertEqual(parse_exec("TIMED OUT after 5s; killed").returncode, 124)
        self.assertTrue(parse_exec("TIMED OUT after 5s; killed").timed_out)
        self.assertEqual(parse_exec("KILLED: out of memory").returncode, 137)
        sig = parse_exec("terminated by signal 9 (SIGKILL)")
        self.assertEqual((sig.signal_number, sig.signal_name, sig.returncode), (9, "SIGKILL", 137))

    def test_session_and_truncation_notes_are_kept_apart_from_output(self):
        r = parse_exec("[session: s1]\nexit code: 0  (1.0s)\n--- stdout ---\nx\n[output truncated at 20000 chars]")
        self.assertEqual(r.stdout, "x")
        self.assertEqual(r.notes, ("[session: s1]", "[output truncated at 20000 chars]"))


class TestTypes(unittest.TestCase):
    def test_runtime_state_wins_over_registry_state(self):
        box = Sandbox.from_dict({"name": "x", "state": "running", "runtime_state": "stopped"})
        self.assertEqual(box.status, "stopped")
        self.assertFalse(box.running)

    def test_unknown_fields_are_kept_in_extra(self):
        box = Sandbox.from_dict({"name": "x", "state": "running", "ip": "10.0.0.2"})
        self.assertEqual(box.extra, {"ip": "10.0.0.2"})

    def test_a_sandbox_without_a_name_is_a_remote_error(self):
        with self.assertRaises(RemoteError):
            Sandbox.from_dict({"state": "running"})

    def test_token_record_state(self):
        now = time.time()
        self.assertEqual(TokenRecord(id="a", expires=int(now) + 100).state(now), "active")
        self.assertEqual(TokenRecord(id="a", expires=int(now) - 1).state(now), "expired")
        self.assertEqual(TokenRecord(id="a", expires=int(now) + 100, revoked=True).state(now), "revoked")

    def test_a_connection_that_only_signed_in_has_no_settings_and_a_time(self):
        seen = ConnectionNode.from_dict("claude", {"stored": False, "grants": None, "profile": None, "disabled": False,
                                                   "first_seen": 1900000000, "last_seen": 1900003600})
        self.assertEqual((seen.stored, seen.grants, seen.profile, seen.first_seen, seen.last_seen),
                         (False, None, None, 1900000000, 1900003600))
        stored = ConnectionNode.from_dict("ci", {"stored": True, "grants": ["sandbox.*"], "profile": "lean",
                                                 "disabled": True, "first_seen": None, "last_seen": None})
        self.assertEqual((stored.stored, stored.grants, stored.profile, stored.disabled, stored.last_seen),
                         (True, ("sandbox.*",), "lean", True, None))

    def test_a_connection_with_odd_fields_does_not_crash_the_tree(self):
        odd = ConnectionNode.from_dict("x", {"grants": "all", "first_seen": True, "last_seen": "yesterday"})
        self.assertEqual((odd.grants, odd.first_seen, odd.last_seen), (None, None, None))
        self.assertEqual(ConnectionNode.from_dict("y", None), ConnectionNode(name="y"))

    def test_a_connection_that_allows_nothing_is_not_one_that_does_not_narrow(self):
        # the router keeps the two apart: no grants key = the identity's grants apply, grants [] = nothing is allowed
        for cls, name in ((ConnectionNode, "claude"), (Connection, "claude")):
            with self.subTest(cls=cls.__name__):
                if cls is ConnectionNode:
                    unset, nothing, some = (cls.from_dict(name, d) for d in ({"stored": True}, {"stored": True, "grants": []},
                                                                              {"stored": True, "grants": ["sandbox.*"]}))
                else:
                    unset, nothing, some = (cls.from_dict(name, d) for d in ({}, {"grants": []}, {"grants": ["sandbox.*"]}))
                self.assertIsNone(unset.grants)
                self.assertEqual(nothing.grants, ())
                self.assertEqual(some.grants, ("sandbox.*",))

    def test_a_catalog_server_keeps_its_tools_and_its_error(self):
        ok = CatalogServer.from_dict("sandbox", {"description": "Sandboxes", "loaded": True, "error": None,
                                                 "tools": [{"name": "run_command", "description": "Run."},
                                                           {"description": "no name"}, "junk", {"name": "b"}]})
        self.assertEqual([(t.name, t.description) for t in ok.tools], [("run_command", "Run."), ("b", "")])
        self.assertEqual((ok.loaded, ok.disabled, ok.error), (True, False, None))
        bad = CatalogServer.from_dict("demo", {"disabled": False, "loaded": False, "error": "refused", "tools": None})
        self.assertEqual((bad.tools, bad.error), ((), "refused"))

    def test_a_router_setting_keeps_what_the_router_says_and_none_for_the_rest(self):
        s = Setting.from_dict({"key": "oauth_grant_days", "value": None, "default": None, "explicit": False,
                               "unit": "days", "minimum": 1, "maximum": 3650, "restart": True, "about": "x"})
        self.assertEqual((s.key, s.value, s.default, s.explicit, s.unit, s.minimum, s.maximum, s.restart, s.about),
                         ("oauth_grant_days", None, None, False, "days", 1, 3650, True, "x"))
        odd = Setting.from_dict({"key": "max_ttl_days", "value": True, "minimum": "1"})  # a bool or a text is no number
        self.assertEqual((odd.value, odd.minimum, odd.restart, odd.about), (None, None, False, ""))

    def test_a_router_setting_without_a_key_is_a_remote_error(self):
        for bad in ({}, {"value": 3}, "max_ttl_days", None):
            with self.subTest(bad=bad), self.assertRaises(RemoteError):
                Setting.from_dict(bad)

    def test_an_issued_token_never_appears_in_repr(self):
        issued = IssuedToken(token="mcpr_supersecret", record=TokenRecord(id="j"))
        self.assertNotIn("supersecret", repr(issued))

    def test_to_jsonable_flattens_dataclasses_and_tuples(self):
        box = Sandbox.from_dict({"name": "x", "mounts": [{"name": "p", "guest": "/w/p"}]})
        out = to_jsonable(box)
        self.assertEqual(out["mounts"], [{"name": "p", "guest": "/w/p", "mode": "rw"}])


class TestSettings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = ConfigStore(Path(tmp.name) / "cfg" / "config.json", env={})
        self.tmp = Path(tmp.name)

    def test_url_forms(self):
        self.assertEqual(normalize_url("host:1234"), "http://host:1234/mcp")
        self.assertEqual(normalize_url("https://h.example/custom/"), "https://h.example/custom")
        self.assertEqual(normalize_url("http://h"), "http://h/mcp")
        for bad in ("", "ftp://x", "http://user:pw@h/mcp"):
            with self.assertRaises(ConfigError, msg=bad):
                normalize_url(bad)

    def test_base_url_drops_the_mcp_endpoint(self):
        self.assertEqual(Settings(url="http://h:1/mcp").base_url, "http://h:1")

    def test_token_checks_and_masking(self):
        self.assertEqual(check_token("  mcpr_abc  "), "mcpr_abc")
        for bad in ("", "has space", "tab\there", "caf\u00e9"):
            with self.assertRaises(ConfigError, msg=repr(bad)):
                check_token(bad)
        self.assertNotIn("abcdefghij", mask("mcpr_abcdefghij"))
        self.assertEqual(mask(None), "(none)")

    def test_precedence_flag_then_env_then_profile_then_default(self):
        self.assertEqual(resolve({}, {}, self.store).url, normalize_url("http://172.17.0.1:10443/mcp"))
        self.store.save_profile("home", url="http://prof:1/mcp", token="mcpr_prof")
        s = resolve({}, {}, self.store)
        self.assertEqual((s.url, s.token, s.token_source, s.profile), ("http://prof:1/mcp", "mcpr_prof", "profile home", "home"))
        s = resolve({}, {"ROUTERCTL_URL": "envhost:2", "ROUTERCTL_TOKEN": "mcpr_env"}, self.store)
        self.assertEqual((s.url, s.token, s.token_source), ("http://envhost:2/mcp", "mcpr_env", "$ROUTERCTL_TOKEN"))
        tf = self.tmp / "tok"
        tf.write_text("mcpr_file\nignored second line\n")
        s = resolve({"url": "flaghost:3", "token_file": str(tf)}, {"ROUTERCTL_TOKEN": "mcpr_env"}, self.store)
        self.assertEqual((s.url, s.token, s.token_source), ("http://flaghost:3/mcp", "mcpr_file", "--token-file"))

    def test_asking_for_a_missing_profile_is_an_error(self):
        with self.assertRaises(ConfigError) as ctx:
            resolve({"profile": "nope"}, {}, self.store)
        self.assertIn("login", ctx.exception.hint)

    def test_settings_repr_hides_the_token(self):
        self.store.save_profile("home", url="http://p:1/mcp", token="mcpr_topsecret")
        self.assertNotIn("topsecret", repr(resolve({}, {}, self.store)))

    @unittest.skipUnless(os.name == "posix", "file modes")
    def test_config_file_is_private_and_a_loose_one_is_reported(self):
        self.store.save_profile("home", url="http://p:1/mcp", token="mcpr_x")
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)
        self.assertFalse(self.store.insecure())
        self.store.path.chmod(0o644)
        self.assertTrue(self.store.insecure())

    def test_first_profile_becomes_default_and_removal_clears_it(self):
        self.store.save_profile("a", url="http://a:1/mcp")
        self.store.save_profile("b", url="http://b:1/mcp")
        self.assertEqual(self.store.default_profile(), "a")
        self.store.save_profile("b", url="http://b:1/mcp", make_default=True)
        self.assertEqual(self.store.default_profile(), "b")
        self.assertTrue(self.store.remove_profile("b"))
        self.assertIsNone(self.store.default_profile())
        self.assertFalse(self.store.remove_profile("b"))

    def test_a_corrupt_config_file_is_a_config_error(self):
        self.store.path.parent.mkdir(parents=True)
        self.store.path.write_text("{not json")
        with self.assertRaises(ConfigError):
            self.store.profiles()


# -- against the fake router ----------------------------------------------------------------------------------
class WithRouter(unittest.TestCase):
    sse = False

    def setUp(self):
        self.fake = FakeRouter(sse=self.sse)
        self.url = self.fake.start()
        self.addCleanup(self.fake.stop)

    def client(self, token="mcpr_user", timeout=5.0, **kw) -> McpHttpClient:
        c = McpHttpClient(kw.pop("url", self.url), token, timeout=timeout, **kw)
        self.addCleanup(c.close)
        return c

    def router(self, *, handle=None, **kw) -> RouterGateway:
        return RouterGateway(self.client(**kw), handle=handle)

    def sandbox(self, *, with_handle=True, **kw) -> SandboxGateway:
        r = self.router(**kw)
        if with_handle:
            r.handle = r.open_handle()
        return SandboxGateway(r)


def accept(_message, _schema):
    return {"action": "accept", "content": {}}


def decline(_message, _schema):
    return {"action": "decline"}


class Core:
    """Run once with JSON replies and once with SSE replies (see the two classes below)."""

    # -- transport
    def test_connect_gives_a_session_and_server_info(self):
        c = self.client()
        c.connect()
        self.assertTrue(c.session_id)
        self.assertEqual(c.server_info["name"], "fake-router")
        self.assertEqual(c.protocol, "2025-06-18")

    def test_close_ends_the_session(self):
        c = self.client()
        c.connect()
        sid = c.session_id
        c.close()
        self.assertIsNone(c.session_id)
        self.assertNotIn(sid, self.fake.sessions)

    def test_a_bad_token_is_an_auth_error_that_never_echoes_the_token(self):
        with self.assertRaises(AuthError) as ctx:
            self.client(token="mcpr_wrongsecret").connect()
        self.assertEqual(ctx.exception.exit_code, 3)
        self.assertNotIn("wrongsecret", str(ctx.exception) + ctx.exception.hint)
        self.assertIn("login", ctx.exception.hint)

    def test_no_token_says_how_to_get_one(self):
        with self.assertRaises(AuthError) as ctx:
            self.client(token=None).connect()
        self.assertIn("no token is configured", ctx.exception.hint)

    def test_a_redirect_is_reported_and_never_followed(self):
        with self.assertRaises(TransportError) as ctx:
            self.client(url=self.url.replace("/mcp", "/redirect")).connect()
        self.assertIn("redirects", str(ctx.exception))
        self.assertEqual([p for _m, p in self.fake.requests if p.startswith("/redirect")], ["/redirect"])

    def test_a_slow_call_times_out_with_a_hint(self):
        self.fake.slow_seconds = 1.0
        c = self.client(timeout=0.3)
        c.connect()
        with self.assertRaises(TransportError) as ctx:
            c.call_tool("slow")
        self.assertIn("--net-timeout", ctx.exception.hint)

    def test_read_timeout_can_be_raised_for_one_call(self):
        self.fake.slow_seconds = 0.5
        c = self.client(timeout=0.2)
        c.connect()
        self.assertEqual(c.call_tool("slow", read_timeout=3).text, "finally")

    def test_nothing_listening_is_a_transport_error(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaises(TransportError) as ctx:
            self.client(url=f"http://127.0.0.1:{port}/mcp").connect()
        self.assertIn("cannot reach", str(ctx.exception))

    # -- the router's own tools
    def test_open_handle_and_list_servers_unwrap_fastmcp_results(self):
        r = self.router()
        self.assertRegex(r.open_handle(), r"^rh_[0-9a-f]{20}$")
        servers = r.servers()
        self.assertEqual([s.name for s in servers], ["sandbox", "github"])
        self.assertTrue(servers[0].connected and servers[1].disabled)
        self.assertEqual(servers[0].callable_count, 31)

    def test_server_tools_lists_advertised_before_callable(self):
        tools = self.router().server_tools("sandbox")
        self.assertEqual([(t.name, t.advertised) for t in tools], [("run_command", True), ("sandbox_list", False)])

    def test_describe_read_skill_and_restart(self):
        r = self.router()
        self.assertEqual(r.describe_tool("sandbox", "run_command")["name"], "run_command")
        self.assertIn("sandbox-collab", r.read_skill())
        self.assertEqual(r.read_skill("router"), "# Skill\nbody")
        self.assertEqual(r.restart_server("sandbox"), "restarted sandbox")

    def test_a_tool_error_becomes_a_remote_error(self):
        with self.assertRaises(RemoteError):
            self.router().server_tools("nope")

    def test_the_handle_rides_along_on_every_call(self):
        r = self.router()
        r.handle = r.open_handle()
        r.call("sandbox_list", server="sandbox")
        self.assertEqual(self.fake.inner[-1]["handle"], r.handle)

    def test_an_unknown_handle_or_server_is_refused(self):
        with self.assertRaises(RemoteError):
            self.router(handle="rh_bogus").call("sandbox_list", server="sandbox")
        with self.assertRaises(RemoteError):
            self.router().call("sandbox_list", server="elsewhere")

    # -- sandboxes
    def test_list_info_start_stop_destroy(self):
        sbx = self.sandbox()
        boxes = sbx.list()
        self.assertEqual([b.name for b in boxes], ["work", "old"])
        self.assertEqual([b.running for b in boxes], [True, False])
        self.assertEqual(sbx.info("work").mounts[0].guest, "/workspace/proj")
        self.assertTrue(sbx.start("old").running)
        self.assertEqual(sbx.stop("work"), "stopped work")
        self.assertEqual(sbx.destroy("old"), "destroyed old")
        self.assertEqual([b.name for b in sbx.list()], ["work"])
        with self.assertRaises(RemoteError):
            sbx.info("old")

    def test_create_without_network_needs_no_approval(self):
        box = self.sandbox().create(name="plain", image="python:3.12-slim")
        self.assertEqual((box.name, box.network), ("plain", "none"))
        self.assertEqual(self.fake.inner[-1]["arguments"], {"name": "plain", "image": "python:3.12-slim"})

    def test_network_goes_through_the_human_and_accept_creates_it(self):
        seen = []

        def elicit(message, schema):
            seen.append(message)
            return {"action": "accept", "content": {}}

        box = self.sandbox(elicit=elicit).create(name="net", network="outbound")
        self.assertEqual(box.network, "outbound")
        self.assertIn("network", seen[0].lower())

    def test_a_declined_approval_is_a_remote_error(self):
        with self.assertRaises(RemoteError) as ctx:
            self.sandbox(elicit=decline).create(name="net", network="outbound")
        self.assertIn("declined", str(ctx.exception))
        self.assertNotIn("net", self.fake.sandboxes)

    def test_without_an_elicit_callback_the_request_is_refused(self):
        with self.assertRaises(RemoteError):
            self.sandbox().create(name="net", network="outbound")

    # -- commands
    def test_run_success_failure_timeout_and_no_output(self):
        sbx = self.sandbox()
        ok = sbx.run("echo hi")
        self.assertEqual((ok.ok, ok.stdout), (True, "ran: echo hi"))
        bad = sbx.run("fail")
        self.assertEqual((bad.exit_code, bad.stdout, bad.stderr, bad.returncode), (2, "out line", "err line", 2))
        self.assertEqual(sbx.run("false").stdout, "")
        slow = sbx.run("sleep")
        self.assertTrue(slow.timed_out)
        self.assertEqual(slow.returncode, 124)

    def test_update_sends_only_the_limits_given_and_reads_the_answer_as_a_sandbox(self):
        box = self.sandbox().update("work", memory_mb=2048, ttl_seconds=0)
        self.assertEqual(self.fake.inner[-1]["arguments"], {"name": "work", "memory_mb": 2048, "ttl_seconds": 0})
        self.assertEqual((box.name, box.memory_mb, box.extra["applied"]), ("work", 2048, {"memory_mb": "live", "ttl_seconds": "applied"}))
        with self.assertRaises(RemoteError):
            self.sandbox().update("nope", cpus=1)

    def test_arguments_left_as_none_are_not_sent(self):
        self.sandbox().run("echo hi")
        self.assertEqual(self.fake.inner[-1]["arguments"], {"command": "echo hi"})

    def test_a_blocked_command_and_a_missing_sandbox_raise(self):
        sbx = self.sandbox()
        with self.assertRaises(RemoteError):
            sbx.run("rm -rf /")
        with self.assertRaises(RemoteError):
            sbx.run("echo hi", sandbox="ghost")

    def test_a_background_command_needs_the_human(self):
        self.assertTrue(self.sandbox(elicit=accept).run("sleep 1 &").ok)
        with self.assertRaises(RemoteError):
            self.sandbox(elicit=decline).run("sleep 1 &")

    # -- files
    def test_file_round_trip_overwrite_and_delete(self):
        sbx = self.sandbox()
        sbx.write_file("a.txt", "one")
        self.assertEqual(sbx.read_file("a.txt"), "one")
        with self.assertRaises(RemoteError):
            sbx.write_file("a.txt", "two")
        sbx.write_file("a.txt", "two", overwrite=True)
        sbx.append_file("a.txt", "+more")
        self.assertEqual(sbx.read_file("a.txt"), "two+more")
        self.assertIn("a.txt", sbx.list_directory())
        sbx.delete("a.txt")
        with self.assertRaises(RemoteError):
            sbx.read_file("a.txt")

    def test_overwrite_is_only_sent_when_asked_for(self):
        sbx = self.sandbox()
        sbx.write_file("b.txt", "x")
        self.assertNotIn("overwrite", self.fake.inner[-1]["arguments"])
        sbx.write_file("b.txt", "y", overwrite=True)
        self.assertIs(self.fake.inner[-1]["arguments"]["overwrite"], True)


class TestJsonReplies(Core, WithRouter):
    sse = False


class TestSseReplies(Core, WithRouter):
    sse = True


class TestAdmin(WithRouter):
    def admin(self, token="mcpr_admin") -> AdminGateway:
        return AdminGateway(self.url[: -len("/mcp")], token, timeout=5)

    def test_identities_come_back_as_dataclasses(self):
        [alice] = self.admin().identities()
        self.assertEqual((alice.name, alice.grants, alice.accounts), ("alice", ("*",), ("github:alice",)))
        self.assertEqual([c.name for c in alice.connections], ["claude"])

    def test_connections_are_keyed_by_identity_and_merge_stored_with_seen(self):
        out = self.admin().connections()
        self.assertEqual(list(out), ["alice"])
        by = {c.name: c for c in out["alice"]}
        self.assertEqual(sorted(by), ["chatgpt", "claude"])
        self.assertEqual((by["claude"].stored, by["chatgpt"].stored, by["chatgpt"].first_seen), (True, False, 1_900_000_000))

    def test_an_old_router_has_no_connections_route(self):
        self.fake.connections_route = False
        with self.assertRaises(CtlError):
            self.admin().connections()

    def test_the_catalog_asks_for_a_load_only_when_told_to(self):
        a = self.admin()
        self.assertEqual([s.name for s in a.catalog()], ["demo", "files", "sandbox"])
        self.assertEqual(self.fake.catalog_queries, [""])
        self.assertEqual([t.name for s in a.catalog(load=True) if s.name == "demo" for t in s.tools], ["add"])
        self.assertEqual(self.fake.catalog_queries, ["", "load=1"])

    def test_set_identity_keeps_what_was_not_given(self):
        a = self.admin()
        a.set_identity("bob", grants=["sandbox.*"], accounts=["github:bob"])
        a.set_identity("bob", disabled=True)
        bob = {i.name: i for i in a.identities()}["bob"]
        self.assertEqual((bob.grants, bob.accounts, bob.disabled), (("sandbox.*",), ("github:bob",), True))

    def test_router_validation_errors_become_remote_errors_with_its_message(self):
        a = self.admin()
        with self.assertRaises(RemoteError) as ctx:
            a.set_identity("bad name!")
        self.assertIn("bad identity name", str(ctx.exception))
        with self.assertRaises(RemoteError):
            a.set_connection("alice", "codex", profile="no-such-profile")

    def test_connections_and_removal(self):
        a = self.admin()
        conn = a.set_connection("alice", "codex", profile="lean", grants=["sandbox.*"])
        self.assertEqual((conn.name, conn.profile, conn.grants), ("codex", "lean", ("sandbox.*",)))
        self.assertEqual(a.remove_identity("alice"), "alice")
        with self.assertRaises(RemoteError):
            a.remove_identity("alice")

    def test_profiles_and_the_reserved_alias_check(self):
        a = self.admin()
        self.assertEqual([p.name for p in a.profiles()], ["lean"])
        made = a.set_profile("wide", expose=["call", "describe"], alias={"sb": "sandbox.run_command"})
        self.assertEqual((made.expose, made.alias), (("call", "describe"), {"sb": "sandbox.run_command"}))
        with self.assertRaises(RemoteError):
            a.set_profile("bad", alias={"call": "sandbox.run_command"})

    def test_issue_list_revoke(self):
        a = self.admin()
        issued = a.issue_token("alice", "codex", ttl_seconds=3600, label="ci")
        self.assertTrue(issued.token.startswith("mcpr_"))
        self.assertNotIn(issued.token, repr(issued))
        self.assertEqual((issued.record.identity, issued.record.connection, issued.record.use, issued.record.label),
                         ("alice", "codex", "mcp", "ci"))
        self.assertAlmostEqual(issued.record.expires - time.time(), 3600, delta=10)
        [rec] = a.tokens()
        self.assertEqual((rec.id, rec.state()), (issued.record.id, "active"))
        self.assertEqual(a.revoke_token(rec.id), rec.id)
        self.assertEqual(a.tokens()[0].state(), "revoked")
        self.assertEqual(a.revocations(), [rec.id])
        with self.assertRaises(RemoteError):
            a.revoke_token("nope")

    def test_token_requests_the_router_would_refuse(self):
        a = self.admin()
        with self.assertRaises(RemoteError) as ctx:
            a.issue_token("ghost", "x")
        self.assertIn("unknown identity", str(ctx.exception))
        with self.assertRaises(RemoteError):
            a.issue_token("alice", "x", ttl_seconds=10 * 365 * 86400)

    def test_a_bad_use_is_caught_before_anything_is_sent(self):
        with self.assertRaises(RemoteError):
            self.admin().issue_token("alice", "x", use="root")
        self.assertEqual([r for r in self.fake.requests if r[1] == "/admin/tokens"], [])

    def test_settings_are_listed_with_what_is_in_effect(self):
        listed = {s.key: s for s in self.admin().settings()}
        self.assertEqual(sorted(listed), ["default_ttl_days", "max_ttl_days", "oauth_access_ttl_seconds",
                                          "oauth_grant_days", "oauth_registration_days"])
        longest = listed["max_ttl_days"]
        self.assertEqual((longest.value, longest.default, longest.explicit, longest.unit, longest.restart),
                         (365, 365, False, "days", False))
        grant = listed["oauth_grant_days"]
        self.assertEqual((grant.value, grant.default, grant.restart), (None, None, True))  # None: the library's own

    def test_settings_change_in_one_call_and_go_back_with_none(self):
        a = self.admin()
        saved, restart = a.set_settings({"max_ttl_days": 90, "default_ttl_days": 14})
        by_key = {s.key: s for s in saved}
        self.assertEqual((by_key["max_ttl_days"].value, by_key["max_ttl_days"].explicit, restart), (90, True, []))
        self.assertEqual(self.fake.settings_set, {"max_ttl_days": 90, "default_ttl_days": 14})
        saved, restart = a.set_settings({"max_ttl_days": None})  # None is how the router is told "back to the default"
        self.assertEqual(({s.key: s.value for s in saved}["max_ttl_days"], restart), (365, []))
        self.assertEqual(self.fake.settings_set, {"default_ttl_days": 14})

    def test_a_setting_read_at_start_up_comes_with_the_restart_it_needs(self):
        a = self.admin()
        self.assertEqual(a.set_settings({"oauth_access_ttl_seconds": 21600, "max_ttl_days": 90})[1],
                         ["oauth_access_ttl_seconds"])
        self.assertEqual(a.set_settings({"oauth_access_ttl_seconds": 21600})[1], [])  # unchanged: nothing to restart
        self.assertEqual(a.set_settings({"oauth_access_ttl_seconds": None})[1], ["oauth_access_ttl_seconds"])

    def test_the_router_refuses_settings_it_cannot_keep_and_changes_nothing(self):
        a = self.admin()
        for changes, words in (({"max_ttl_days": 0}, "between 1 and 3650 days"),
                               ({"nope": 1}, "unknown setting 'nope'"),
                               ({"max_ttl_days": "90d"}, "whole number of days"),
                               ({"default_ttl_days": 400}, "cannot be above max_ttl_days"),
                               ({}, "at least one setting")):
            with self.subTest(changes=changes), self.assertRaises(RemoteError) as ctx:
                a.set_settings(changes)
            self.assertIn(words, str(ctx.exception))
        with self.assertRaises(RemoteError):
            a.set_settings({"max_ttl_days": 90, "oauth_grant_days": 99999})  # one bad value stops the good one too
        self.assertEqual(self.fake.settings_set, {})

    def test_settings_need_an_admin_token(self):
        user = self.admin(token="mcpr_user")
        with self.assertRaises(AuthError) as ctx:
            user.settings()
        self.assertEqual(ctx.exception.exit_code, 3)
        with self.assertRaises(AuthError):
            user.set_settings({"max_ttl_days": 90})
        self.assertEqual(self.fake.settings_set, {})

    def test_servers_are_an_object_on_the_wire_and_a_sorted_list_here(self):
        a = self.admin()
        servers = a.servers()
        self.assertEqual([(s.name, s.transport, s.disabled, s.skills) for s in servers],
                         [("broken", "http", False, False), ("files", "stdio", True, False), ("sandbox", "http", False, True)])
        self.assertEqual(a.manifest("sandbox"), {"name": "sandbox"})
        self.assertIsNone(a.manifest("files"))
        with self.assertRaises(RemoteError):
            a.manifest("nope")

    def test_the_public_key_needs_no_token(self):
        self.assertIn("BEGIN PUBLIC KEY", self.admin(token=None).public_key())

    def test_no_token_and_a_non_admin_token_are_both_auth_errors(self):
        with self.assertRaises(AuthError) as ctx:
            self.admin(token=None).identities()
        self.assertIn("login", ctx.exception.hint)
        with self.assertRaises(AuthError) as ctx:
            self.admin(token="mcpr_user").identities()
        self.assertEqual(ctx.exception.exit_code, 3)
        self.assertIn("admin", str(ctx.exception))
        self.assertNotIn("mcpr_user", str(ctx.exception) + ctx.exception.hint)

    def test_a_missing_route_suggests_an_older_router(self):
        with self.assertRaises(TransportError) as ctx:
            self.admin()._send("GET", "/admin/nope")
        self.assertIn("predate", ctx.exception.hint)

    def test_redirects_are_not_followed(self):
        with self.assertRaises(TransportError) as ctx:
            AdminGateway(self.url[: -len("/mcp")] + "/redirect", "mcpr_admin", timeout=5).identities()
        self.assertIn("redirects", str(ctx.exception))

    def test_names_are_escaped_in_the_path(self):
        with self.assertRaises(RemoteError):
            self.admin().remove_identity("a/b c")
        self.assertIn(("DELETE", "/admin/identities/a%2Fb%20c"), self.fake.requests)

    def test_nothing_listening_is_a_transport_error(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaises(TransportError):
            AdminGateway(f"http://127.0.0.1:{port}", "mcpr_admin", timeout=2).identities()


if __name__ == "__main__":
    unittest.main()
