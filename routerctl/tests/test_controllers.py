"""Controller tests: plain arguments in, a Result out, against the fake router. No terminal and no argument parser here."""
from __future__ import annotations

import json
import os
import unittest

from routerctl.controllers import Controllers, Result
from routerctl.controllers.config import Config
from routerctl.controllers.result import Controller
from routerctl.errors import AuthError, RemoteError, TransportError, UsageError
from routerctl.settings import ConfigStore, Settings
from tests.support import RouterCase, closed_port


def accept(_message, _schema):
    return {"action": "accept", "content": {}}


def decline(_message, _schema):
    return {"action": "decline"}


class ControllerCase(RouterCase):
    def controllers(self, *, token="mcpr_user", handle=None, url=None, elicit=None) -> Controllers:
        settings = Settings(url=url or self.url, token=token, token_source="test", handle=handle, timeout=5.0)
        ctl = Controllers(settings, ConfigStore(self.config, env={}), elicit=elicit)
        self.addCleanup(ctl.close)
        return ctl

    def admin(self):
        return self.controllers(token=self.ADMIN)

    def failed(self, result: Result, code: int) -> Result:
        self.assertFalse(result.ok, result)
        self.assertEqual((result.kind, result.exit_code), ("error", code), result)
        return result


class TestResultAndGuard(unittest.TestCase):
    def test_a_ctl_error_comes_back_as_a_failed_result(self):
        class C(Controller):
            def boom(self):
                raise UsageError("nope", hint="try this")

        r = C().boom()
        self.assertEqual((r.ok, r.kind, r.message, r.hint, r.exit_code), (False, "error", "nope", "try this", 2))

    def test_a_bug_is_not_hidden(self):
        class C(Controller):
            def bug(self):
                raise KeyError("oops")

        with self.assertRaises(KeyError):
            C().bug()

    def test_helpers_with_an_underscore_are_left_alone(self):
        class C(Controller):
            def _helper(self):
                raise UsageError("raw")

        with self.assertRaises(UsageError):
            C()._helper()

    def test_exit_codes(self):
        self.assertEqual(Result.failure("plain").exit_code, 1)
        self.assertEqual(Result.failure(AuthError("x")).exit_code, 3)
        self.assertEqual(Result.failure(AuthError("x"), exit_code=9).exit_code, 9)
        self.assertEqual(Result.success("exec", exit_code=7).exit_code, 7)
        self.assertEqual(Result.info("hi").kind, "message")


class TestLifecycle(ControllerCase):
    def test_nothing_is_opened_until_a_controller_needs_the_router(self):
        ctl = self.controllers()
        ctl.config.show()
        self.assertEqual((self.fake.requests, self.fake.sessions), ([], set()))

    def test_the_session_opens_on_first_use_and_closes_with_the_bundle(self):
        ctl = self.controllers()
        ctl.router.servers()
        self.assertEqual(len(self.fake.sessions), 1)
        ctl.close()
        self.assertEqual(self.fake.sessions, set())

    def test_as_a_context_manager(self):
        with self.controllers() as ctl:
            ctl.router.open_handle()
            self.assertEqual(len(self.fake.sessions), 1)
        self.assertEqual(self.fake.sessions, set())

    def test_all_controllers_share_one_session(self):
        ctl = self.controllers()
        ctl.router.servers()
        ctl.sandboxes.list()
        ctl.commands.run("echo x")
        self.assertEqual(len(self.fake.sessions), 1)  # each initialize would have added a session of its own


class TestRouterController(ControllerCase):
    def test_status_when_all_is_well(self):
        r = self.controllers().router.status()
        self.assertEqual((r.ok, r.kind, r.exit_code), (True, "status", 0))
        self.assertEqual(r.data["server"]["name"], "fake-router")
        self.assertEqual([s.name for s in r.data["servers"]], ["sandbox", "github"])
        self.assertIs(r.data["admin"], False)
        self.assertIs(r.data["admin_only"], False)
        self.assertEqual(r.data["token"], "mcpr_... (9 chars)")

    def test_status_with_an_admin_token_says_what_it_is_instead_of_unreachable(self):
        r = self.admin().router.status()  # the MCP door answers an admin token with a plain 401
        self.assertEqual((r.ok, r.kind, r.exit_code), (True, "status", 0))
        self.assertIs(r.data["admin"], True)
        self.assertIs(r.data["admin_only"], True)
        self.assertIsNone(r.data["server"])
        self.assertIn("admin token", r.notes[0])

    def test_status_keeps_what_is_known_when_the_router_is_down(self):
        r = self.controllers(url=f"http://127.0.0.1:{closed_port()}/mcp").router.status()
        self.assertEqual((r.ok, r.kind, r.exit_code), (False, "status", 4))
        self.assertIsNone(r.data["server"])
        self.assertEqual(r.data["token_source"], "test")
        self.assertTrue(r.message)

    def test_status_with_a_refused_token_is_an_auth_failure_with_a_hint(self):
        r = self.controllers(token="mcpr_wrong").router.status()
        self.assertEqual((r.ok, r.exit_code), (False, 3))
        self.assertIs(r.data["admin_only"], False)  # neither door opens: still a refused token
        self.assertIn("routerctl login", r.hint)

    def test_open_handle_is_a_handle(self):
        r = self.controllers().router.open_handle()
        self.assertEqual(r.kind, "handle")
        self.assertIn(r.data, self.fake.handles)

    def test_questions_without_the_needed_words_are_usage_errors(self):
        ctl = self.controllers()
        for result in (ctl.router.tools(""), ctl.router.tool("sandbox", ""), ctl.router.restart(""),
                       ctl.router.skills(file="x.md"), ctl.router.call(""), ctl.router.call("x", ["not", "a", "dict"])):
            self.failed(result, 2)
        self.assertEqual(self.fake.calls, [])

    def test_call_returns_the_tools_own_text(self):
        r = self.controllers().router.call("run_command", {"command": "echo hi"}, server="sandbox")
        self.assertEqual((r.ok, r.kind), (True, "text"))
        self.assertIn("ran: echo hi", r.data)


class TestSandboxController(ControllerCase):
    def test_running_only(self):
        ctl = self.controllers()
        self.assertEqual([b.name for b in ctl.sandboxes.list().data], ["work", "old"])
        self.assertEqual([b.name for b in ctl.sandboxes.list(running_only=True).data], ["work"])

    def test_create_turns_environment_settings_into_a_mapping(self):
        r = self.controllers().sandboxes.create("b1", env=["A=1", "B=two words", "C="])
        self.assertTrue(r.ok, r)
        self.assertEqual(self.fake.inner[-1]["arguments"]["env"], {"A": "1", "B": "two words", "C": ""})

    def test_a_bad_environment_setting_is_refused_before_anything_is_sent(self):
        r = self.failed(self.controllers().sandboxes.create("b1", env=["1BAD=x"]), 2)
        self.assertIn("NAME=value", r.hint)
        self.assertEqual(self.fake.inner, [])

    def test_destroy_is_always_explicit_and_extend_must_be_positive(self):
        ctl = self.controllers()
        self.failed(ctl.sandboxes.destroy(""), 2)
        self.failed(ctl.sandboxes.extend(0), 2)
        self.assertEqual(self.fake.inner, [])

    def test_defaults_need_a_handle_and_something_to_set(self):
        self.failed(self.controllers().sandboxes.set_defaults(), 2)
        for result in (self.controllers().sandboxes.set_defaults(sandbox="work"), self.controllers().sandboxes.show_defaults()):
            self.assertIn("handle open", self.failed(result, 2).hint)

    def test_approval_is_asked_through_the_callback(self):
        yes = self.controllers(elicit=accept).sandboxes.create("n1", network="outbound")
        self.assertTrue(yes.ok, yes)
        no = self.controllers(elicit=decline).sandboxes.create("n2", network="outbound")
        self.assertFalse(no.ok)
        self.assertIn("declined", no.message)
        none = self.controllers().sandboxes.create("n3", network="outbound")
        self.assertFalse(none.ok)
        self.assertEqual(sorted(self.fake.sandboxes), ["n1", "old", "work"])

    def test_update_changes_limits_and_says_what_happened_to_each(self):
        r = self.controllers().sandboxes.update("work", cpus=2, memory_mb=2048)
        self.assertEqual((r.ok, r.kind), (True, "sandboxes"))
        box = r.data[0]
        self.assertEqual((box.cpus, box.memory_mb), (2.0, 2048))
        self.assertEqual(box.extra["applied"], {"cpus": "live", "memory_mb": "live"})
        self.assertEqual((r.message, r.notes), ("updated work (cpus live, memory_mb live)", ()))
        self.assertEqual(self.fake.inner[-1]["arguments"], {"name": "work", "cpus": 2.0, "memory_mb": 2048})

    def test_a_stopped_sandbox_keeps_the_limits_for_its_next_start_and_says_so(self):
        r = self.controllers().sandboxes.update("old", memory_mb=512)
        self.assertEqual(r.data[0].extra["applied"], {"memory_mb": "saved"})
        self.assertEqual(len(r.notes), 1)
        self.assertIn("next time", r.notes[0])

    def test_a_lifetime_of_zero_means_no_limit_and_a_negative_one_is_refused(self):
        ctl = self.controllers()
        self.assertTrue(ctl.sandboxes.update("work", ttl_seconds=0).ok)
        self.assertEqual(self.fake.inner[-1]["arguments"]["ttl_seconds"], 0)
        sent = len(self.fake.inner)
        self.failed(ctl.sandboxes.update("work", ttl_seconds=-5), 2)
        self.assertEqual(len(self.fake.inner), sent)

    def test_update_refuses_nothing_to_change_and_bad_numbers_before_anything_is_sent(self):
        ctl = self.controllers()
        self.assertIn("cpus", self.failed(ctl.sandboxes.update("work"), 2).hint)
        for bad in ({"cpus": 0}, {"memory_mb": -1}, {"pids": 0}, {"memory_mb": 1.5}, {"pids": True}, {"cpus": "2"}):
            self.failed(ctl.sandboxes.update("work", **bad), 2)
        self.assertEqual(self.fake.inner, [])

    def test_the_servers_own_refusal_is_kept(self):
        ctl = self.controllers()
        self.assertIn("memory_mb must be between", self.failed(ctl.sandboxes.update("work", memory_mb=9999), 1).message)
        self.assertIn("no sandbox named", self.failed(ctl.sandboxes.update("nope", cpus=1), 1).message)
        self.fake.sandboxes["work"]["backend"] = "lxc"
        self.assertIn("lxc cannot", self.failed(ctl.sandboxes.update("work", cpus=2), 1).message)


class TestCommandController(ControllerCase):
    def test_the_commands_own_exit_code_rides_on_a_successful_result(self):
        r = self.controllers().commands.run("fail")
        self.assertEqual((r.ok, r.kind, r.exit_code), (True, "exec", 2))
        self.assertEqual((r.data.stdout, r.data.stderr, r.data.exit_code), ("out line", "err line", 2))

    def test_success_and_a_timeout(self):
        ctl = self.controllers()
        self.assertEqual((ctl.commands.run("echo hi").exit_code, ctl.commands.run("sleep").exit_code), (0, 124))
        self.assertTrue(ctl.commands.run("sleep").data.timed_out)

    def test_a_refused_command_is_a_failed_result_not_a_command_exit_code(self):
        self.assertIn("catastrophic", self.failed(self.controllers().commands.run("rm -rf /x"), 1).message)

    def test_nothing_to_run_and_a_bad_timeout_are_usage_errors(self):
        ctl = self.controllers()
        self.failed(ctl.commands.run("   "), 2)
        self.failed(ctl.commands.run("echo", timeout=0), 2)
        self.failed(ctl.commands.check(""), 2)
        self.assertEqual(self.fake.inner, [])

    def test_a_background_command_needs_a_person(self):
        self.assertTrue(self.controllers(elicit=accept).commands.run("sleep 1 &").ok)
        self.assertFalse(self.controllers(elicit=decline).commands.run("sleep 1 &").ok)
        self.assertFalse(self.controllers().commands.run("sleep 1 &").ok)

    def test_the_arguments_that_were_not_given_are_not_sent(self):
        self.controllers().commands.run("echo hi")
        self.assertEqual(self.fake.inner[-1]["arguments"], {"command": "echo hi"})


class TestFileController(ControllerCase):
    def test_arguments_that_make_no_sense_are_refused_before_anything_is_sent(self):
        ctl = self.controllers()
        for result in (ctl.files.read("x", start_line=0), ctl.files.read("x", max_lines=0), ctl.files.edit("x", "", "y"),
                       ctl.files.grep("")):
            self.failed(result, 2)
        self.assertEqual(self.fake.inner, [])

    def test_a_round_trip(self):
        ctl = self.controllers()
        self.assertTrue(ctl.files.write("a.txt", "one").ok)
        self.assertEqual(ctl.files.read("a.txt").data, "one")
        self.assertFalse(ctl.files.write("a.txt", "two").ok)
        self.assertTrue(ctl.files.write("a.txt", "two", overwrite=True).ok)
        self.assertEqual(ctl.files.read("a.txt").data, "two")
        self.assertTrue(ctl.files.delete("a.txt").ok)


class TestAdminController(ControllerCase):
    def test_an_issued_token_comes_with_its_record_and_the_only_time_warning(self):
        r = self.admin().admin.issue_token("alice", "claude", ttl_seconds=3600, label="t")
        self.assertEqual((r.ok, r.kind), (True, "token"))
        self.assertTrue(r.data.token.startswith("mcpr_issued_"))
        self.assertEqual((r.data.record.identity, r.data.record.connection, r.data.record.label), ("alice", "claude", "t"))
        self.assertEqual(r.message, f"issued token {r.data.record.id}")
        self.assertEqual(len(r.notes), 1)
        self.assertNotIn(r.data.token, repr(r))

    def test_an_admin_token_adds_a_second_warning(self):
        self.assertEqual(len(self.admin().admin.issue_token("alice", "claude", use="admin").notes), 2)

    def test_a_use_or_lifetime_the_router_would_refuse_is_caught_first(self):
        ctl = self.admin()
        self.assertIn("mcp", self.failed(ctl.admin.issue_token("alice", "claude", use="root"), 2).hint)
        self.failed(ctl.admin.issue_token("alice", "claude", ttl_seconds=0), 2)
        self.assertEqual(self.fake.token_records, {})

    def test_blank_names_are_refused(self):
        ctl = self.admin()
        for result in (ctl.admin.set_identity(" "), ctl.admin.remove_identity(""), ctl.admin.set_connection("", "c"),
                       ctl.admin.set_connection("alice", ""), ctl.admin.set_profile(""), ctl.admin.revoke_token(""),
                       ctl.admin.manifest(""), ctl.admin.issue_token("", "c"), ctl.admin.issue_token("alice", "")):
            self.failed(result, 2)
        self.assertEqual(self.fake.requests, [])

    def test_tokens_can_be_filtered(self):
        ctl = self.admin()
        ctl.admin.issue_token("alice", "claude")
        ctl.admin.issue_token("alice", "chatgpt")
        every = ctl.admin.tokens().data
        self.assertEqual(len(every), 2)
        self.assertEqual(ctl.admin.tokens(identity="bob").data, [])
        ctl.admin.revoke_token(every[0].id)
        self.assertEqual([t.id for t in ctl.admin.tokens(active_only=True).data], [every[1].id])
        self.assertEqual(ctl.admin.revocations().data, [every[0].id])

    def test_settings_are_listed_with_what_is_in_effect(self):
        r = self.admin().admin.settings()
        self.assertEqual((r.ok, r.kind), (True, "settings"))
        self.assertEqual([s.key for s in r.data][:2], ["max_ttl_days", "default_ttl_days"])
        self.assertEqual({s.key: s.value for s in r.data}["max_ttl_days"], 365)

    def test_a_setting_may_be_a_number_or_a_duration_and_lands_in_its_own_unit(self):
        r = self.admin().admin.set_settings({"max_ttl_days": "90d", "default_ttl_days": 14,
                                             "oauth_access_ttl_seconds": "6h", "oauth_grant_days": "2w",
                                             "oauth_registration_days": "45"})
        self.assertTrue(r.ok, r)
        self.assertEqual(self.fake.settings_set, {"max_ttl_days": 90, "default_ttl_days": 14,
                                                  "oauth_access_ttl_seconds": 21600, "oauth_grant_days": 14,
                                                  "oauth_registration_days": 45})
        self.assertEqual((r.kind, {s.key: s.value for s in r.data}["oauth_access_ttl_seconds"]), ("settings", 21600))
        self.assertEqual(r.message, "saved max_ttl_days, default_ttl_days, oauth_access_ttl_seconds, oauth_grant_days, "
                                    "oauth_registration_days")

    def test_default_and_none_put_a_setting_back(self):
        ctl = self.admin()
        ctl.admin.set_settings({"max_ttl_days": 90, "oauth_grant_days": 60})
        r = ctl.admin.set_settings({"max_ttl_days": "default", "oauth_grant_days": None})
        self.assertTrue(r.ok, r)
        self.assertEqual(self.fake.settings_set, {})
        self.assertTrue(ctl.admin.set_settings({"max_ttl_days": 90}).ok)
        self.assertTrue(ctl.admin.set_settings({"max_ttl_days": " Reset "}).ok)
        self.assertEqual(self.fake.settings_set, {})

    def test_only_the_settings_read_at_start_up_ask_for_a_restart(self):
        ctl = self.admin()
        self.assertEqual(ctl.admin.set_settings({"max_ttl_days": 90}).notes, ())
        one = ctl.admin.set_settings({"oauth_access_ttl_seconds": "1h"})
        self.assertEqual(one.notes, ("oauth_access_ttl_seconds is read when the router starts: restart the router for it "
                                     "to apply.",))
        two = ctl.admin.set_settings({"oauth_grant_days": 30, "oauth_registration_days": 30})
        self.assertEqual(two.notes, ("oauth_grant_days, oauth_registration_days are read when the router starts: restart "
                                     "the router for them to apply.",))

    def test_a_mistake_in_a_setting_is_caught_before_anything_is_changed(self):
        ctl = self.admin()
        for changes in ({}, {"nope": 1}, {"max_ttl_days": "soon"}, {"max_ttl_days": "36h"}, {"max_ttl_days": True},
                        {"max_ttl_days": 90, "oauth_grant_days": "2.5d"}):
            with self.subTest(changes=changes):
                self.failed(ctl.admin.set_settings(changes), 2)
        self.assertIn("max_ttl_days", self.failed(ctl.admin.set_settings({"nope": 1}), 2).hint)
        self.assertIn("whole days", self.failed(ctl.admin.set_settings({"max_ttl_days": "36h"}), 2).message)
        self.assertEqual(self.fake.settings_set, {})
        self.assertNotIn(("PUT", "/admin/settings"), self.fake.requests)

    def test_the_routers_own_reason_is_kept_when_it_refuses_a_setting(self):
        ctl = self.admin()
        self.assertIn("cannot be above max_ttl_days", self.failed(ctl.admin.set_settings({"default_ttl_days": 400}), 1).message)
        self.assertIn("between 1 and 3650 days", self.failed(ctl.admin.set_settings({"oauth_grant_days": 99999}), 1).message)
        self.assertEqual(self.fake.settings_set, {})

    def test_settings_need_an_admin_token(self):
        ctl = self.controllers(token="mcpr_user")
        for r in (ctl.admin.settings(), ctl.admin.set_settings({"max_ttl_days": 90})):
            self.assertEqual((r.ok, r.exit_code), (False, 3))
        self.assertEqual(self.fake.settings_set, {})

    def test_a_server_without_a_manifest_is_a_message_with_no_data(self):
        r = self.admin().admin.manifest("files")
        self.assertEqual((r.ok, r.kind, r.data, r.message), (True, "manifest", None, "files has no manifest"))

    def test_a_token_that_may_not_administer_is_exit_3(self):
        r = self.controllers(token="mcpr_user").admin.identities()
        self.assertEqual((r.ok, r.exit_code), (False, 3))

    def test_the_tree_puts_stored_seen_and_token_connections_under_their_identity(self):
        ctl = self.admin()
        ctl.admin.issue_token("alice", "ci", label="build")
        ctl.admin.issue_token("alice", "claude", label="first")
        r = ctl.admin.tree()
        self.assertEqual((r.ok, r.kind, r.notes), (True, "tree", ()))
        self.assertEqual([i.name for i in r.data], ["alice"])
        alice = r.data[0]
        self.assertEqual((alice.known, alice.grants, alice.accounts), (True, ("*",), ("github:alice",)))
        conns = {c.name: c for c in alice.connections}
        self.assertEqual(list(conns), ["chatgpt", "ci", "claude"])
        self.assertEqual((conns["claude"].stored, conns["chatgpt"].stored, conns["ci"].stored), (True, False, False))
        self.assertEqual((conns["chatgpt"].first_seen, conns["chatgpt"].last_seen), (1_900_000_000, 1_900_003_600))
        self.assertIsNone(conns["claude"].last_seen)
        self.assertEqual([t.label for t in conns["ci"].tokens], ["build"])
        self.assertEqual([t.label for t in conns["claude"].tokens], ["first"])
        self.assertEqual(conns["chatgpt"].tokens, ())

    def test_a_revoked_token_is_listed_after_the_active_ones(self):
        ctl = self.admin()
        old = ctl.admin.issue_token("alice", "claude", label="old").data.record.id
        ctl.admin.issue_token("alice", "claude", label="new")
        ctl.admin.revoke_token(old)
        claude = next(c for c in ctl.admin.tree().data[0].connections if c.name == "claude")
        self.assertEqual([(t.label, t.state()) for t in claude.tokens], [("new", "active"), ("old", "revoked")])

    def test_a_token_of_an_identity_the_router_no_longer_has_still_shows_so_it_can_be_revoked(self):
        self.fake.token_records["ghost0000001"] = {"identity": "gone", "connection": "old", "use": "mcp", "label": "",
                                                    "created": 1, "expires": 2_000_000_000, "grants": None,
                                                    "revoked": False}
        node = next(i for i in self.admin().admin.tree().data if i.name == "gone")
        self.assertEqual((node.known, [c.name for c in node.connections]), (False, ["old"]))
        self.assertEqual([t.id for t in node.connections[0].tokens], ["ghost0000001"])

    def test_a_router_without_the_connections_route_still_gives_a_tree_and_says_what_is_missing(self):
        self.fake.connections_route = False
        r = self.admin().admin.tree()
        self.assertTrue(r.ok, r)
        self.assertEqual([c.name for c in r.data[0].connections], ["claude"])
        self.assertEqual(len(r.notes), 1)
        self.assertIn("update and restart", r.notes[0])

    def test_the_catalog_lists_every_server_and_reads_the_unread_ones_only_when_asked(self):
        ctl = self.admin()
        r = ctl.admin.catalog()
        self.assertEqual((r.ok, r.kind), (True, "catalog"))
        by = {s.name: s for s in r.data}
        self.assertEqual(sorted(by), ["demo", "files", "sandbox"])
        self.assertEqual([t.name for t in by["sandbox"].tools], ["sandbox_list", "run_command"])
        self.assertEqual((by["demo"].loaded, by["demo"].tools), (False, ()))
        self.assertTrue(by["files"].disabled)
        self.assertEqual(self.fake.catalog_queries, [""])
        loaded = {s.name: s for s in ctl.admin.catalog(load=True).data}
        self.assertEqual((loaded["demo"].loaded, [t.name for t in loaded["demo"].tools]), (True, ["add"]))
        self.assertEqual(self.fake.catalog_queries, ["", "load=1"])

    def test_the_catalog_can_be_narrowed_to_one_server(self):
        ctl = self.admin()
        self.assertEqual([s.name for s in ctl.admin.catalog(server="sandbox").data], ["sandbox"])
        self.assertIn("admin servers", self.failed(ctl.admin.catalog(server="nope"), 2).hint)

    def test_the_tree_and_the_catalog_need_an_admin_token(self):
        ctl = self.controllers(token="mcpr_user")
        for r in (ctl.admin.tree(), ctl.admin.catalog()):
            self.assertEqual((r.ok, r.exit_code), (False, 3))


class TestConfigController(ControllerCase):
    def test_login_needs_exactly_one_secret(self):
        ctl = self.controllers()
        self.failed(ctl.config.login("p"), 2)
        self.failed(ctl.config.login("p", token="mcpr_user", token_file="/some/file"), 2)
        self.assertFalse(self.config.exists())
        self.assertEqual(self.fake.requests, [])

    def test_login_without_checking_never_contacts_the_router(self):
        r = self.controllers().config.login("p", token="mcpr_user", verify=False, make_default=True)
        self.assertTrue(r.ok, r)
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(ConfigStore(self.config, env={}).default_profile(), "p")

    def test_login_checks_with_the_new_credentials_and_not_the_current_ones(self):
        r = self.controllers(token="mcpr_something_else").config.login("p", token="mcpr_user")
        self.assertTrue(r.ok, r)
        self.assertIn("accepted the token", r.message)

    def test_a_refused_token_saves_nothing(self):
        r = self.controllers().config.login("p", token="mcpr_wrong")
        self.assertEqual((r.ok, r.exit_code), (False, 3))
        self.assertFalse(self.config.exists())

    def test_an_admin_token_is_reported_as_one_and_not_saved(self):
        r = self.controllers().config.login("p", token=self.ADMIN)
        self.failed(r, 3)
        self.assertIn("admin token", r.message)
        self.assertIn("login --name admin --admin", r.hint)
        self.assertFalse(self.config.exists())
        self.assertEqual(self.fake.requests[-1], ("GET", "/admin/servers"))  # the admin door was tried after the MCP door

    def test_a_token_neither_door_accepts_is_just_refused(self):
        r = self.failed(self.controllers().config.login("p", token="mcpr_wrong"), 3)
        self.assertNotIn("admin token", r.message)
        self.assertIn("expired, revoked or meant for another router", r.hint)
        self.assertIn(("GET", "/admin/servers"), self.fake.requests)

    def test_any_failure_of_the_admin_door_only_means_no(self):
        class Down:
            def __init__(self, error):
                self.error = error

            def servers(self):
                raise self.error

        class Probe:
            def __init__(self, error):
                self.admin = Down(error)

        for error in (TransportError("unreachable"), RemoteError("not JSON"), AuthError("403")):
            with self.subTest(error=type(error).__name__):
                self.assertFalse(Config._opens_admin_door(Probe(error)))

    def test_admin_login_asks_the_admin_api_and_not_the_mcp_endpoint(self):
        r = self.controllers().config.login("adm", token=self.ADMIN, admin=True)
        self.assertTrue(r.ok, r)
        self.assertIn("accepted an admin token", r.message)
        self.assertIn("routerctl --profile adm admin tokens", " ".join(r.notes))
        self.assertEqual(self.fake.requests, [("GET", "/admin/servers")])
        saved = ConfigStore(self.config, env={}).profiles()["adm"]
        self.assertEqual(saved["token"], self.ADMIN)

    def test_admin_login_refuses_a_token_that_may_not_administer(self):
        r = self.failed(self.controllers().config.login("adm", token="mcpr_user", admin=True), 3)
        self.assertIn("does not accept this token as an admin token", r.message)
        self.assertIn("--use admin", r.hint)
        self.assertFalse(self.config.exists())

    def test_admin_login_without_checking_saves_without_contacting_the_router(self):
        r = self.controllers().config.login("adm", token=self.ADMIN, admin=True, verify=False)
        self.assertTrue(r.ok, r)
        self.assertNotIn("accepted", r.message)
        self.assertEqual(self.fake.requests, [])

    def test_show_masks_the_tokens_it_lists(self):
        ctl = self.controllers()
        ctl.config.login("p", token="mcpr_user", verify=False)
        data = ctl.config.show().data
        self.assertEqual(data["profiles"]["p"]["token"], "mcpr_... (9 chars)")
        self.assertNotIn("mcpr_user", json.dumps(data))

    @unittest.skipUnless(os.name == "posix", "file modes")
    def test_a_config_file_other_users_can_read_is_reported(self):
        ctl = self.controllers()
        ctl.config.login("p", token="mcpr_user", verify=False)
        self.assertEqual(ctl.config.show().notes, ())
        os.chmod(self.config, 0o644)
        self.assertIn("chmod 600", ctl.config.show().notes[0])

    def test_logout_and_use_of_an_unknown_profile(self):
        ctl = self.controllers()
        self.failed(ctl.config.logout("nope"), 2)
        self.failed(ctl.config.use("nope"), 2)


if __name__ == "__main__":
    unittest.main()
