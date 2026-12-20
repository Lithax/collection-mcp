"""The command line end to end: arguments in, an exit code and two streams out, against a fake router."""
from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from routerctl import __version__
from routerctl.views.cli.app import _token_option, _tree, _wants_json, run
from routerctl.views.cli.commands import ALL, GROUP_HELP
from tests.fakes import FakeRouter
from tests.support import CliCase, RouterCase, Stream, closed_port

PROJECT = Path(__file__).resolve().parents[1]


class TestParser(CliCase):
    def test_version(self):
        r = self.run_cli("--version")
        self.assertEqual((r.code, r.out, r.err), (0, f"routerctl {__version__}\n", ""))

    def test_nothing_typed_shows_what_to_type(self):
        r = self.run_cli()
        self.assertEqual(r.code, 0)
        self.assertIn("getting started", r.out)

    def test_a_group_alone_lists_its_commands(self):
        r = self.run_cli("admin", "token")
        self.assertEqual((r.code, r.err), (0, ""))
        self.assertIn("issue", r.out)
        self.assertIn("revoke", r.out)

    def test_every_group_and_every_command_has_help_that_renders(self):
        for path in GROUP_HELP:
            for extra in ((), ("--help",)):
                with self.subTest(group=" ".join(path), extra=extra):
                    r = self.run_cli(*path, *extra)
                    self.assertEqual((r.code, r.err), (0, ""))
                    self.assertTrue(r.out.startswith("usage: routerctl " + " ".join(path)), r.out[:60])
        for cmd in ALL:
            with self.subTest(command=" ".join(cmd.path)):
                r = self.run_cli(*cmd.path, "--help")
                self.assertEqual((r.code, r.err), (0, ""))
                self.assertTrue(r.out.startswith("usage: routerctl " + " ".join(cmd.path)), r.out[:60])

    def test_every_group_is_described(self):
        def walk(node, path):
            for word, child in node.children.items():
                if child.children:
                    self.assertTrue(child.help, f"the group {' '.join(path + (word,))} has no help text")
                    walk(child, path + (word,))

        walk(_tree(ALL, GROUP_HELP), ())

    def test_an_unknown_command_is_a_usage_error_with_a_hint(self):
        r = self.run_cli("sandbxo", "ls")
        self.assertEqual((r.code, r.out), (2, ""))
        self.assertIn("invalid choice", r.err)
        self.assertIn("hint: see: routerctl --help", r.err)

    def test_a_bad_value_names_the_option_and_the_command(self):
        r = self.run_cli("sandbox", "create", "--cpus", "0")
        self.assertEqual((r.code, r.out), (2, ""))
        self.assertIn("routerctl sandbox create: error: argument --cpus: must be more than 0", r.err)
        self.assertIn("usage: routerctl sandbox create", r.err)

    def test_a_missing_argument_is_a_usage_error(self):
        r = self.run_cli("sandbox", "destroy")
        self.assertEqual((r.code, r.out), (2, ""))
        self.assertIn("required", r.err)

    def test_a_usage_error_is_json_when_json_was_asked_for(self):
        r = self.run_cli("sandbox", "create", "--cpus", "0", "--json")
        self.assertEqual((r.code, r.err), (2, ""))
        doc = r.json()
        self.assertEqual((doc["ok"], doc["kind"], doc["exit_code"]), (False, "error", 2))
        self.assertIn("--cpus", doc["message"])
        self.assertIn("routerctl sandbox create --help", doc["hint"])

    def test_json_after_the_separator_belongs_to_the_command(self):
        self.assertTrue(_wants_json(["sandbox", "ls", "--json"]))
        self.assertFalse(_wants_json(["exec", "--", "ls", "--json"]))
        self.assertTrue(_wants_json(["exec", "--json", "--", "ls"]))

    def test_a_token_is_never_an_option_and_is_never_repeated_back(self):
        for argv in (("--token", "mcpr_secret", "config"), ("--token=mcpr_secret", "config"),
                     ("config", "--token", "mcpr_secret")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv)
                self.assertEqual((r.code, r.out), (2, ""))
                self.assertIn("never an option", r.err)
                self.assertIn("routerctl login", r.err)
                self.assertNotIn("mcpr_secret", r.out + r.err)
        as_json = self.run_cli("--token", "mcpr_secret", "config", "--json")
        self.assertEqual((as_json.code, as_json.err), (2, ""))
        self.assertNotIn("mcpr_secret", as_json.out)
        self.assertFalse(as_json.json()["ok"])

    def test_token_file_is_an_option_and_a_token_after_the_separator_is_the_commands(self):
        self.assertEqual(self.run_cli("config", "--token-file", str(self.folder / "t")).code, 2)  # unreadable: a config error
        self.assertFalse(_token_option(["exec", "--", "echo", "--token", "x"]))
        self.assertTrue(_token_option(["exec", "--token", "x"]))
        self.assertFalse(_token_option(["login", "--token-file", "p"]))

    def test_options_work_before_or_after_the_command(self):
        before, after = self.run_cli("--json", "config"), self.run_cli("config", "--json")
        self.assertEqual((before.code, after.code), (0, 0))
        self.assertEqual(before.json()["data"], after.json()["data"])
        self.assertEqual(before.json()["kind"], "config")

    def test_an_option_before_the_command_survives_the_commands_own_parser(self):
        self.assertEqual(self.run_cli("--handle", "rh_abc", "config", "--json").json()["data"]["handle"], "rh_abc")
        self.assertEqual(self.run_cli("config", "--handle", "rh_def", "--json").json()["data"]["handle"], "rh_def")
        later = self.run_cli("--handle", "rh_abc", "config", "--handle", "rh_def", "--json")
        self.assertEqual(later.json()["data"]["handle"], "rh_def")


class TestSettingsOnTheCommandLine(CliCase):
    def test_config_needs_no_network_and_never_shows_the_token(self):
        r = self.run_cli("config")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn(self.url, r.out)
        self.assertIn("mcpr_... (9 chars) from $ROUTERCTL_TOKEN", r.out)
        self.assertIn("no saved profiles", r.out)
        self.assertNotIn(self.TOKEN, r.out + r.err)

    def test_a_flag_beats_the_environment(self):
        r = self.run_cli("config", "--url", "http://example.invalid:1234/x", "--json")
        self.assertEqual(r.json()["data"]["url"], "http://example.invalid:1234/x")

    def test_the_environment_supplies_the_handle(self):
        self.assertEqual(self.run_cli("config", "--json", ROUTERCTL_HANDLE="rh_env").json()["data"]["handle"], "rh_env")

    def test_bad_settings_are_exit_2_and_a_message_not_a_traceback(self):
        for argv, env, needle in ((("config",), {"ROUTERCTL_TIMEOUT": "soon"}, "network timeout"),
                                  (("config", "--url", "ftp://x"), {}, "not a usable router URL"),
                                  (("config", "--profile", "nope"), {}, "no saved profile"),
                                  (("config", "--handle", "nonsense"), {}, "not a chat handle")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv, **env)
                self.assertEqual((r.code, r.out), (2, ""))
                self.assertIn(needle, r.err)

    def test_a_bad_setting_is_json_too(self):
        r = self.run_cli("config", "--url", "ftp://x", "--json")
        self.assertEqual((r.code, r.err), (2, ""))
        self.assertFalse(r.json()["ok"])

    def test_a_token_file_that_is_missing_is_a_config_error(self):
        r = self.run_cli("config", "--token-file", str(self.folder / "none.txt"))
        self.assertEqual(r.code, 2)
        self.assertIn("cannot read the token file", r.err)


class TestConnection(RouterCase):
    def test_status_says_who_answers_and_what_the_token_reaches(self):
        r = self.run_cli("status")
        self.assertEqual((r.code, r.err), (0, ""))
        self.assertIn("fake-router 3.0 (MCP 2025-06-18)", r.out)
        self.assertRegex(r.out, r"sandbox\s+http\s+connected\s+1\s+31")
        self.assertRegex(r.out, r"github\s+http\s+disabled")
        self.assertIn("no (this token cannot administer)", r.out)

    def test_status_knows_an_admin_token(self):
        both = FakeRouter(token="mcpr_both", admin_token="mcpr_both")
        url = both.start()
        self.addCleanup(both.stop)
        r = self.run_cli("status", ROUTERCTL_URL=url, ROUTERCTL_TOKEN="mcpr_both")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("may administer: yes", r.out)

    def test_status_with_an_admin_only_token_is_not_called_unreachable(self):
        r = self.run_cli("status", ROUTERCTL_TOKEN=self.ADMIN)
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("the admin API only", r.out)
        self.assertIn("may administer: yes", r.out)
        self.assertIn("sandboxes, files and tools need a profile with a normal token", r.err)  # a note goes to stderr

    def test_status_as_json(self):
        r = self.run_cli("status", "--json")
        doc = r.json()
        self.assertEqual((r.code, r.err, doc["ok"], doc["kind"]), (0, "", True, "status"))
        self.assertEqual([s["name"] for s in doc["data"]["servers"]], ["sandbox", "github"])
        self.assertIs(doc["data"]["admin"], False)
        self.assertNotIn(self.TOKEN, r.out)

    def test_a_refused_token_is_exit_3_and_is_never_echoed(self):
        r = self.run_cli("status", ROUTERCTL_TOKEN="mcpr_wrong")
        self.assertEqual(r.code, 3)
        self.assertIn("error:", r.err)
        self.assertIn("hint:", r.err)
        self.assertIn("routerctl login", r.err)
        self.assertNotIn("mcpr_wrong", r.out + r.err)

    def test_no_token_says_how_to_get_one(self):
        r = self.run_cli("status", ROUTERCTL_TOKEN=None)
        self.assertEqual(r.code, 3)
        self.assertIn("no token is configured", r.err)

    def test_nothing_listening_is_exit_4_and_the_known_facts_are_still_shown(self):
        r = self.run_cli("status", ROUTERCTL_URL=f"http://127.0.0.1:{closed_port()}/mcp")
        self.assertEqual(r.code, 4)
        self.assertIn("router:", r.out)
        self.assertIn("error:", r.err)

    def test_nothing_listening_as_json(self):
        r = self.run_cli("status", "--json", ROUTERCTL_URL=f"http://127.0.0.1:{closed_port()}/mcp")
        doc = r.json()
        self.assertEqual((r.code, r.err, doc["ok"], doc["exit_code"]), (4, "", False, 4))
        self.assertIsNone(doc["data"]["server"])

    def test_handle_open_prints_only_the_handle(self):
        r = self.run_cli("handle", "open")
        self.assertEqual(r.code, 0)
        self.assertRegex(r.out, r"^rh_[0-9a-f]{20}\n$")
        self.assertEqual(r.err, "")

    def test_a_handle_rides_along_wherever_it_is_given(self):
        handle = self.run_cli("handle", "open").out.strip()
        for argv, env in ((("--handle", handle, "sandbox", "ls"), {}), (("sandbox", "ls", "--handle", handle), {}),
                          (("sandbox", "ls"), {"ROUTERCTL_HANDLE": handle})):
            with self.subTest(argv=argv, env=env):
                self.assertEqual(self.run_cli(*argv, **env).code, 0)
                self.assertEqual(self.fake.inner[-1]["handle"], handle)
        self.run_cli("sandbox", "ls")
        self.assertIsNone(self.fake.inner[-1]["handle"])

    def test_an_unknown_handle_is_refused_by_the_router(self):
        r = self.run_cli("sandbox", "ls", "--handle", "rh_unknown")
        self.assertEqual(r.code, 1)
        self.assertIn("unknown chat handle", r.err)


class TestProfiles(RouterCase):
    def login(self, name="work", token="mcpr_user\n", *extra, **env):
        return self.run_cli("login", "--name", name, *extra, stdin=token, ROUTERCTL_TOKEN=None, **env)

    def test_login_checks_the_token_then_saves_it_privately(self):
        r = self.login("work", "mcpr_user\n", "--default")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("saved profile work", r.out)
        self.assertIn("accepted the token", r.out)
        self.assertIn("work is the default profile", r.err)
        saved = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual((saved["default"], saved["profiles"]["work"]["token"]), ("work", "mcpr_user"))
        self.assertTrue(saved["profiles"]["work"]["url"].endswith("/mcp"))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        self.assertNotIn("mcpr_user", r.out + r.err)

    def test_later_runs_need_nothing_but_the_profile(self):
        self.login()
        r = self.run_cli("status", ROUTERCTL_TOKEN=None, ROUTERCTL_URL=None)
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("from profile work", r.out)

    def test_config_lists_saved_profiles_with_the_token_masked(self):
        self.login()
        r = self.run_cli("config", ROUTERCTL_TOKEN=None, ROUTERCTL_URL=None)
        self.assertIn("saved profiles (* is the default):", r.out)
        self.assertRegex(r.out, r"\*\s+work\s+http://127\.0\.0\.1:\d+/mcp\s+mcpr_\.\.\. \(9 chars\)")
        self.assertNotIn("mcpr_user", r.out + r.err)

    def test_a_refused_token_is_not_saved(self):
        r = self.login("work", "wrong\n")
        self.assertEqual(r.code, 3)
        self.assertFalse(self.config.exists())
        self.assertNotIn("wrong", r.out + r.err)

    def test_login_says_when_the_token_is_an_admin_token(self):
        r = self.login("work", self.ADMIN + "\n")
        self.assertEqual(r.code, 3)
        self.assertIn("this is an admin token", r.err)
        self.assertIn("routerctl login --name admin --admin", r.err)
        self.assertFalse(self.config.exists())
        self.assertNotIn(self.ADMIN, r.out + r.err)

    def test_login_admin_checks_the_admin_api_and_the_profile_then_runs_admin_commands(self):
        r = self.login("admin", self.ADMIN + "\n", "--admin")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("saved profile admin", r.out)
        self.assertIn("accepted an admin token", r.out)
        self.assertIn("routerctl --profile admin admin tokens", r.err)
        self.assertEqual(self.fake.requests, [("GET", "/admin/servers")])
        later = self.run_cli("--profile", "admin", "admin", "servers", ROUTERCTL_TOKEN=None, ROUTERCTL_URL=None)
        self.assertEqual(later.code, 0, later.err)

    def test_login_admin_refuses_a_plain_token(self):
        r = self.login("admin", "mcpr_user\n", "--admin")
        self.assertEqual(r.code, 3)
        self.assertIn("does not accept this token as an admin token", r.err)
        self.assertFalse(self.config.exists())

    def test_login_can_skip_the_check(self):
        offline = f"http://127.0.0.1:{closed_port()}"
        r = self.login("offline", "mcpr_user\n", "--no-verify", "--url", offline)
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(json.loads(self.config.read_text())["profiles"]["offline"]["url"], offline + "/mcp")

    def test_a_token_file_is_remembered_by_path_and_never_copied(self):
        token_file = self.folder / "token.txt"
        token_file.write_text("mcpr_user\n", encoding="utf-8")
        r = self.run_cli("login", "--name", "f", "--token-file", str(token_file), ROUTERCTL_TOKEN=None)
        self.assertEqual(r.code, 0, r.err)
        entry = json.loads(self.config.read_text())["profiles"]["f"]
        self.assertEqual(entry["token_file"], str(token_file))
        self.assertNotIn("token", entry)
        self.assertEqual(self.run_cli("status", ROUTERCTL_TOKEN=None, ROUTERCTL_URL=None).code, 0)

    def test_login_without_a_token_is_a_usage_error(self):
        r = self.login("work", "")
        self.assertEqual(r.code, 2)
        self.assertIn("no token was given", r.err)

    def test_a_bad_profile_name_is_refused(self):
        r = self.login("bad name")
        self.assertEqual(r.code, 2)
        self.assertIn("bad profile name", r.err)
        self.assertFalse(self.config.exists())

    def test_use_and_logout(self):
        self.login("a")
        self.login("b")
        self.assertEqual(self.run_cli("config", "--json").json()["data"]["default"], "a")
        self.assertEqual(self.run_cli("use", "b").code, 0)
        self.assertEqual(self.run_cli("config", "--json").json()["data"]["default"], "b")
        r = self.run_cli("logout", "b")
        self.assertEqual(r.code, 0)
        self.assertIn("removed profile b", r.out)
        self.assertIn("stays valid", r.err)
        self.assertNotIn("b", json.loads(self.config.read_text())["profiles"])

    def test_unknown_profiles_are_usage_errors(self):
        for argv in (("use", "nope"), ("logout", "nope")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv)
                self.assertEqual(r.code, 2)
                self.assertIn("no saved profile named 'nope'", r.err)


class TestRouterCommands(RouterCase):
    def test_servers(self):
        r = self.run_cli("servers")
        self.assertEqual((r.code, r.err), (0, ""))
        self.assertRegex(r.out, r"SERVER\s+TRANSPORT\s+STATE")
        self.assertRegex(r.out, r"github\s+http\s+disabled")

    def test_tools_say_which_are_listed_and_which_need_call(self):
        r = self.run_cli("tools", "sandbox")
        self.assertEqual(r.code, 0)
        self.assertRegex(r.out, r"run_command\s+listed")
        self.assertRegex(r.out, r"sandbox_list\s+call")

    def test_tools_of_an_unknown_server(self):
        r = self.run_cli("tools", "nosuch")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("unknown server 'nosuch'", r.err)

    def test_one_tool_is_shown_as_json(self):
        r = self.run_cli("tool", "sandbox", "run_command")
        self.assertEqual(r.code, 0)
        self.assertEqual(r.json()["name"], "run_command")

    def test_skills_are_listed_and_read(self):
        self.assertEqual(self.run_cli("skills").out.split(), ["router", "sandbox", "sandbox-collab"])
        self.assertEqual(self.run_cli("skills", "sandbox").out, "# Skill\nbody\n")

    def test_restart(self):
        self.assertEqual(self.run_cli("restart", "sandbox").out, "restarted sandbox\n")

    def test_call_sends_text_and_json_arguments_as_typed(self):
        r = self.run_cli("call", "run_command", "command=echo hi", "timeout_seconds:=30")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("ran: echo hi", r.out)
        self.assertEqual(self.fake.inner[-1]["arguments"], {"command": "echo hi", "timeout_seconds": 30})
        self.assertIsNone(self.fake.inner[-1]["server"])

    def test_call_can_name_the_server_and_takes_a_whole_object(self):
        self.run_cli("call", "--server", "sandbox", "run_command", "--args", '{"command": "x", "cwd": "/w"}', "command=y")
        last = self.fake.inner[-1]
        self.assertEqual((last["server"], last["arguments"]), ("sandbox", {"command": "y", "cwd": "/w"}))

    def test_call_reads_its_arguments_from_standard_input(self):
        r = self.run_cli("call", "run_command", "--args-file", "-", stdin='{"command": "from stdin"}')
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("ran: from stdin", r.out)

    def test_call_mistakes_are_usage_errors(self):
        for argv in (("call", "run_command", "nonsense"), ("call", "run_command", "a:=notjson")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv)
                self.assertEqual((r.code, r.out), (2, ""))
                self.assertIn("hint:", r.err)
        self.assertEqual(self.fake.calls, [])

    def test_a_tool_that_does_not_exist_is_the_routers_error_in_words(self):
        r = self.run_cli("call", "nosuchtool")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("unknown or denied tool 'nosuchtool'", r.err)


class TestSandboxes(RouterCase):
    def test_list_and_only_the_running_ones(self):
        r = self.run_cli("sandbox", "ls")
        self.assertEqual((r.code, r.err), (0, ""))
        self.assertRegex(r.out, r"NAME\s+STATE\s+BACKEND\s+NETWORK")
        self.assertRegex(r.out, r"work\s+running\s+docker\s+none\s+1\s+1024 MB")
        self.assertRegex(r.out, r"old\s+stopped")
        only = self.run_cli("sandbox", "ls", "--running")
        self.assertIn("work", only.out)
        self.assertNotIn("old", only.out)

    def test_show_is_the_full_picture_of_one(self):
        r = self.run_cli("sandbox", "show", "old")
        self.assertEqual(r.code, 0)
        self.assertRegex(r.out, r"(?m)^name:\s+old$")
        self.assertRegex(r.out, r"(?m)^state:\s+stopped$")
        self.assertIn("proj: /workspace/proj (rw)", r.out)

    def test_show_without_a_name_is_the_default_sandbox(self):
        self.assertRegex(self.run_cli("sandbox", "show").out, r"(?m)^name:\s+work$")

    def test_an_unknown_sandbox_is_an_error_in_words(self):
        r = self.run_cli("sandbox", "show", "ghost")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("no sandbox named 'ghost'", r.err)

    def test_create_sends_only_what_was_asked_for(self):
        r = self.run_cli("sandbox", "create", "box1", "--image", "python:3.12-slim", "--memory", "512", "--cpus", "0.5",
                         "--ttl", "4h", "--no-start", "--env", "A=1")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("created sandbox box1", r.err)
        self.assertRegex(r.out, r"(?m)^name:\s+box1$")
        sent = self.fake.inner[-1]["arguments"]
        self.assertEqual(sent, {"name": "box1", "image": "python:3.12-slim", "memory_mb": 512, "cpus": 0.5,
                                "ttl_seconds": 14400, "start": False, "env": {"A": "1"}})

    def test_create_with_a_bad_environment_setting_is_refused_before_anything_is_sent(self):
        r = self.run_cli("sandbox", "create", "--env", "oops")
        self.assertEqual(r.code, 2)
        self.assertIn("NAME=value", r.err)
        self.assertEqual(self.fake.inner, [])

    def test_a_person_at_the_keyboard_approves_the_network(self):
        r = self.run_cli("sandbox", "create", "net1", "--network", "outbound", stdin="y\n", tty=True)
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("Allow outbound network for this sandbox?", r.err)
        self.assertIn("Approve? [y/N]", r.err)
        self.assertEqual(self.fake.sandboxes["net1"]["network"], "outbound")

    def test_a_person_can_decline_and_nothing_is_created(self):
        r = self.run_cli("sandbox", "create", "net2", "--network", "outbound", stdin="n\n", tty=True)
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("declined", r.err)
        self.assertNotIn("net2", self.fake.sandboxes)

    def test_without_a_keyboard_nobody_can_approve_and_the_router_refuses(self):
        r = self.run_cli("sandbox", "create", "net3", "--network", "outbound", stdin="y\n", tty=False)
        self.assertEqual(r.code, 1)
        self.assertNotIn("Approve?", r.err)
        self.assertNotIn("net3", self.fake.sandboxes)

    def test_start_stop_extend_destroy(self):
        started = self.run_cli("sandbox", "start", "old")
        self.assertEqual(started.code, 0, started.err)
        self.assertIn("started old", started.err)
        self.assertRegex(started.out, r"(?m)^state:\s+running$")
        self.assertEqual(self.run_cli("sandbox", "stop", "work").out, "stopped work\n")
        self.assertEqual(self.run_cli("sandbox", "extend", "2h", "work").out, "work extended by 7200s\n")
        self.assertEqual(self.run_cli("sandbox", "destroy", "old").out, "destroyed old\n")
        self.assertNotIn("old", self.fake.sandboxes)

    def test_edit_changes_limits_and_shows_the_sandbox_as_it_is_now(self):
        r = self.run_cli("sandbox", "edit", "work", "--memory", "2048", "--cpus", "2", "--pids", "100", "--ttl", "8h")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("updated work (cpus live, memory_mb live, pids live, ttl_seconds applied)", r.err)
        self.assertRegex(r.out, r"(?m)^name:\s+work$")
        self.assertRegex(r.out, r"(?m)^applied:\s+cpus live, memory_mb live, pids live, ttl_seconds applied$")
        self.assertEqual(self.fake.inner[-1]["arguments"],
                         {"name": "work", "cpus": 2.0, "memory_mb": 2048, "pids": 100, "ttl_seconds": 28800})
        self.assertEqual((self.fake.sandboxes["work"]["memory_mb"], self.fake.sandboxes["work"]["pids"]), (2048, 100))

    def test_edit_ttl_none_means_no_time_limit(self):
        self.assertEqual(self.run_cli("sandbox", "edit", "work", "--ttl", "none").code, 0)
        self.assertEqual(self.fake.inner[-1]["arguments"]["ttl_seconds"], 0)

    def test_edit_on_a_stopped_sandbox_says_the_limits_wait_for_the_next_start(self):
        r = self.run_cli("sandbox", "edit", "old", "--memory", "512")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("next time this sandbox starts", r.err)
        self.assertRegex(r.out, r"(?m)^applied:\s+memory_mb saved$")

    def test_edit_with_nothing_to_change_or_a_bad_value_is_exit_2_and_sends_nothing(self):
        for argv in (("sandbox", "edit", "work"), ("sandbox", "edit", "work", "--cpus", "0"),
                     ("sandbox", "edit", "work", "--memory", "lots"), ("sandbox", "edit", "work", "--ttl", "soon")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv)
                self.assertEqual((r.code, r.out), (2, ""))
        self.assertEqual(self.fake.inner, [])

    def test_edit_keeps_the_servers_refusal(self):
        r = self.run_cli("sandbox", "edit", "work", "--memory", "9999")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("memory_mb must be between", r.err)

    def test_defaults_belong_to_a_handle(self):
        for argv in (("sandbox", "defaults"), ("sandbox", "defaults", "--sandbox", "work")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv)
                self.assertEqual((r.code, r.out), (2, ""))
                self.assertIn("handle open", r.err)

    def test_json_for_a_list_is_one_document_and_nothing_else(self):
        r = self.run_cli("sandbox", "ls", "--json")
        doc = r.json()
        self.assertEqual((r.code, r.err, doc["ok"], doc["kind"]), (0, "", True, "sandboxes"))
        self.assertEqual([b["name"] for b in doc["data"]], ["work", "old"])


class TestExec(RouterCase):
    def test_a_command_prints_its_output_and_exits_zero(self):
        r = self.run_cli("exec", "--", "echo", "hi")
        self.assertEqual((r.code, r.out, r.err), (0, "ran: echo hi\n", ""))

    def test_words_are_quoted_so_they_arrive_as_typed(self):
        self.run_cli("exec", "--", "echo", "a b")
        self.assertEqual(self.fake.inner[-1]["arguments"]["command"], "echo 'a b'")

    def test_one_word_is_a_shell_line_as_typed(self):
        self.run_cli("exec", "--", "echo a | cat && echo b")
        self.assertEqual(self.fake.inner[-1]["arguments"]["command"], "echo a | cat && echo b")

    def test_the_separator_is_optional_when_nothing_looks_like_an_option(self):
        r = self.run_cli("exec", "echo", "hi")
        self.assertEqual((r.code, r.out), (0, "ran: echo hi\n"))

    def test_options_after_the_separator_belong_to_the_command(self):
        r = self.run_cli("exec", "--json", "--", "ls", "--json", "-v")
        self.assertEqual(self.fake.inner[-1]["arguments"]["command"], "ls --json -v")
        self.assertTrue(r.json()["ok"])

    def test_a_word_that_looks_like_our_token_option_after_the_separator_is_the_commands(self):
        r = self.run_cli("exec", "--", "echo", "--token", "x")
        self.assertEqual((r.code, r.out), (0, "ran: echo --token x\n"))

    def test_the_command_exit_code_is_ours(self):
        for command, code in (("false", 1), ("fail", 2)):
            with self.subTest(command=command):
                self.assertEqual(self.run_cli("exec", "--", command).code, code)

    def test_stdout_and_stderr_stay_on_their_own_streams(self):
        r = self.run_cli("exec", "--", "fail")
        self.assertEqual((r.code, r.out, r.err), (2, "out line\n", "err line\n"))

    def test_a_command_with_no_output_prints_nothing(self):
        r = self.run_cli("exec", "--", "false")
        self.assertEqual((r.code, r.out, r.err), (1, "", ""))

    def test_a_timeout_exits_124_like_timeout_does(self):
        r = self.run_cli("exec", "--", "sleep")
        self.assertEqual((r.code, r.out), (124, ""))
        self.assertIn("timed out", r.err)

    def test_a_refused_command_is_an_error_not_an_exit_code_of_the_command(self):
        r = self.run_cli("exec", "--", "rm -rf /x")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("error: blocked: catastrophic delete", r.err)

    def test_json_keeps_the_details_a_shell_code_cannot(self):
        r = self.run_cli("exec", "--json", "--", "fail")
        doc = r.json()
        self.assertEqual((r.code, r.err, doc["ok"], doc["kind"], doc["exit_code"]), (2, "", True, "exec", 2))
        self.assertEqual((doc["data"]["stdout"], doc["data"]["stderr"]), ("out line", "err line"))

    def test_the_options_reach_the_sandbox(self):
        self.run_cli("exec", "--sandbox", "work", "--cwd", "/workspace/p", "--timeout", "5m", "--session", "s1", "--",
                     "make")
        self.assertEqual(self.fake.inner[-1]["arguments"],
                         {"command": "make", "sandbox": "work", "cwd": "/workspace/p", "timeout_seconds": 300,
                          "session": "s1"})

    def test_standard_input_goes_to_the_command_only_when_asked(self):
        self.run_cli("exec", "--stdin", "--", "cat", stdin="data")
        self.assertEqual(self.fake.inner[-1]["arguments"]["stdin"], "data")
        self.run_cli("exec", "--", "cat", stdin="data")
        self.assertNotIn("stdin", self.fake.inner[-1]["arguments"])

    def test_a_keyboard_is_never_waited_on_for_stdin(self):
        r = self.run_cli("exec", "--stdin", "--", "cat", stdin="typed", tty=True)
        self.assertEqual(r.code, 2)
        self.assertIn("standard input is a terminal", r.err)

    def test_no_command_says_how_to_give_one(self):
        r = self.run_cli("exec")
        self.assertEqual(r.code, 2)
        self.assertIn("there is no command", r.err)
        self.assertIn("routerctl exec", r.err)
        self.assertEqual(self.fake.calls, [])

    def test_a_background_command_asks_a_person_and_runs_when_they_agree(self):
        r = self.run_cli("exec", "--", "sleep 1 &", stdin="y\n", tty=True)
        self.assertEqual((r.code, r.out), (0, "ran: sleep 1 &\n"))
        self.assertIn("Run in the background? sleep 1 &", r.err)

    def test_a_background_command_is_not_run_when_the_person_declines_or_nobody_is_there(self):
        asked = self.run_cli("exec", "--", "sleep 1 &", stdin="n\n", tty=True)
        piped = self.run_cli("exec", "--", "sleep 1 &", stdin="y\n", tty=False)
        for r in (asked, piped):
            self.assertEqual((r.code, r.out), (1, ""))
            self.assertIn("needs human approval", r.err)


class TestFiles(RouterCase):
    def test_write_read_append_list_delete(self):
        self.assertIn("wrote 2 bytes to notes.md", self.run_cli("file", "write", "notes.md", "--text", "hi").out)
        self.assertEqual(self.run_cli("file", "read", "notes.md").out, "hi\n")
        self.assertEqual(self.run_cli("file", "append", "notes.md", "--text", "!").code, 0)
        self.assertEqual(self.fake.files[("work", "notes.md")], "hi!")
        self.assertIn("[FILE] notes.md", self.run_cli("file", "ls").out)
        self.assertEqual(self.run_cli("file", "rm", "notes.md").out, "deleted notes.md\n")
        self.assertEqual(self.fake.files, {})

    def test_overwriting_must_be_asked_for(self):
        self.run_cli("file", "write", "a.txt", "--text", "one")
        refused = self.run_cli("file", "write", "a.txt", "--text", "two")
        self.assertEqual((refused.code, refused.out), (1, ""))
        self.assertIn("exists", refused.err)
        self.assertEqual(self.run_cli("file", "write", "a.txt", "--text", "two", "--overwrite").code, 0)
        self.assertEqual(self.fake.files[("work", "a.txt")], "two")

    def test_content_can_come_from_standard_input_or_a_local_file(self):
        self.run_cli("file", "write", "piped.txt", "--from", "-", stdin="from the pipe\n")
        self.assertEqual(self.fake.files[("work", "piped.txt")], "from the pipe\n")
        self.run_cli("file", "write", "implicit.txt", stdin="also piped")
        self.assertEqual(self.fake.files[("work", "implicit.txt")], "also piped")
        local = self.folder / "local.txt"
        local.write_text("from disk", encoding="utf-8")
        self.run_cli("file", "write", "disk.txt", "--from", str(local))
        self.assertEqual(self.fake.files[("work", "disk.txt")], "from disk")

    def test_content_mistakes_are_usage_errors(self):
        self.assertEqual(self.run_cli("file", "write", "x", "--text", "a", "--from", "b").code, 2)
        self.assertEqual(self.run_cli("file", "write", "x", stdin="typed", tty=True).code, 2)
        self.assertEqual(self.run_cli("file", "write", "x", "--from", str(self.folder / "none")).code, 2)
        self.assertEqual(self.fake.inner, [])

    def test_a_missing_file_is_an_error_in_words(self):
        r = self.run_cli("file", "read", "nope.txt")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("no such file: nope.txt", r.err)

    def test_the_sandbox_option_picks_the_sandbox(self):
        self.run_cli("file", "write", "p", "--text", "x", "--sandbox", "old")
        self.assertEqual(self.fake.files, {("old", "p"): "x"})

    def test_line_numbers_start_at_one(self):
        r = self.run_cli("file", "read", "x", "--start-line", "0")
        self.assertEqual(r.code, 2)
        self.assertIn("--start-line", r.err)


class TestAdmin(RouterCase):
    def test_a_token_that_may_not_administer_is_exit_3(self):
        r = self.run_cli("admin", "identities")
        self.assertEqual((r.code, r.out), (3, ""))
        self.assertIn("error:", r.err)

    def test_identities_and_their_connections(self):
        r = self.run_admin("admin", "identities")
        self.assertEqual((r.code, r.err), (0, ""))
        self.assertIn("alice", r.out)
        self.assertIn("github:alice", r.out)
        self.assertRegex(r.out, r"connections:\n\s+claude")

    def test_an_identity_is_made_changed_and_removed(self):
        made = self.run_admin("admin", "identity", "set", "bob", "--grant", "sandbox.*", "--account", "github:bob")
        self.assertEqual(made.code, 0, made.err)
        self.assertIn("saved identity bob", made.err)
        self.assertEqual((self.fake.identities["bob"]["grants"], self.fake.identities["bob"]["accounts"]),
                         (["sandbox.*"], ["github:bob"]))
        self.run_admin("admin", "identity", "set", "bob", "--disable")
        self.assertEqual((self.fake.identities["bob"]["grants"], self.fake.identities["bob"]["disabled"]),
                         (["sandbox.*"], True))
        self.run_admin("admin", "identity", "set", "bob", "--no-grants", "--enable")
        self.assertEqual((self.fake.identities["bob"]["grants"], self.fake.identities["bob"]["disabled"]), ([], False))
        self.assertEqual(self.run_admin("admin", "identity", "rm", "bob").out, "removed identity bob\n")
        self.assertNotIn("bob", self.fake.identities)

    def test_a_comma_list_and_a_repeated_option_are_the_same(self):
        self.run_admin("admin", "identity", "set", "carol", "--grant", "a,b", "--grant", "c")
        self.assertEqual(self.fake.identities["carol"]["grants"], ["a", "b", "c"])

    def test_options_that_contradict_each_other_are_usage_errors(self):
        for argv in (("admin", "identity", "set", "x", "--grant", "a", "--no-grants"),
                     ("admin", "identity", "set", "x", "--disable", "--enable"),
                     ("admin", "connection", "set", "alice", "c", "--tool-profile", "lean", "--no-tool-profile")):
            with self.subTest(argv=argv):
                r = self.run_admin(*argv)
                self.assertEqual((r.code, r.out), (2, ""))
                self.assertIn("contradict", r.err)
        self.assertEqual(self.fake.requests, [])

    def test_a_connection_with_a_router_profile(self):
        r = self.run_admin("admin", "connection", "set", "alice", "chatgpt", "--tool-profile", "lean")
        self.assertEqual((r.code, r.out), (0, "saved connection alice/chatgpt (profile lean)\n"))
        self.assertEqual(self.fake.identities["alice"]["connections"]["chatgpt"]["profile"], "lean")

    def test_the_routers_own_reason_is_shown_when_it_refuses(self):
        r = self.run_admin("admin", "connection", "set", "alice", "x", "--tool-profile", "nope")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("unknown profile 'nope'", r.err)

    def test_profiles_are_listed_and_set(self):
        self.assertIn("lean", self.run_admin("admin", "profiles").out)
        r = self.run_admin("admin", "profile", "set", "mine", "--expose", "call,sandbox.run_command", "--exposable",
                           "sandbox.*", "--alias", "ls=sandbox.list_directory", "--auto-expose", "on")
        self.assertEqual(r.code, 0, r.err)
        mine = self.fake.profiles["mine"]
        self.assertEqual((mine["expose"], mine["exposable"], mine["alias"], mine["auto_expose"]),
                         (["call", "sandbox.run_command"], ["sandbox.*"], {"ls": "sandbox.list_directory"}, True))
        self.run_admin("admin", "profile", "set", "mine", "--no-alias")
        self.assertEqual((self.fake.profiles["mine"]["alias"], self.fake.profiles["mine"]["expose"]),
                         ({}, ["call", "sandbox.run_command"]))

    def test_an_alias_must_be_short_equals_target(self):
        r = self.run_admin("admin", "profile", "set", "mine", "--alias", "nonsense")
        self.assertEqual(r.code, 2)
        self.assertIn("SHORT=server.tool", r.err)

    def test_an_issued_token_is_alone_on_standard_output(self):
        r = self.run_admin("admin", "token", "issue", "alice", "claude", "--ttl", "30d", "--label", "laptop")
        self.assertEqual(r.code, 0, r.err)
        self.assertRegex(r.out, r"^mcpr_issued_[0-9a-f]{12}\n$")
        self.assertIn("for alice/claude, use mcp", r.err)
        self.assertIn("only time the token is shown", r.err)
        record = next(iter(self.fake.token_records.values()))
        self.assertEqual(record["label"], "laptop")
        self.assertLess(abs(record["expires"] - (time.time() + 30 * 86400)), 120)

    def test_an_admin_token_comes_with_a_warning(self):
        r = self.run_admin("admin", "token", "issue", "alice", "claude", "--use", "admin")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("An admin token can change identities", r.err)
        self.assertEqual(next(iter(self.fake.token_records.values()))["use"], "admin")

    def test_an_issued_token_as_json_is_still_one_document(self):
        r = self.run_admin("admin", "token", "issue", "alice", "claude", "--json")
        doc = r.json()
        self.assertEqual((r.code, r.err, doc["kind"]), (0, "", "token"))
        self.assertTrue(doc["data"]["token"].startswith("mcpr_issued_"))
        self.assertEqual(doc["data"]["record"]["identity"], "alice")

    def test_token_mistakes(self):
        self.assertEqual(self.run_admin("admin", "token", "issue", "alice", "claude", "--ttl", "soon").code, 2)
        self.assertEqual(self.run_admin("admin", "token", "issue", "alice", "claude", "--use", "root").code, 2)
        ghost = self.run_admin("admin", "token", "issue", "ghost", "claude")
        self.assertEqual((ghost.code, ghost.out), (1, ""))
        self.assertIn("unknown identity", ghost.err)
        too_long = self.run_admin("admin", "token", "issue", "alice", "claude", "--ttl", "400d")
        self.assertEqual(too_long.code, 1)
        self.assertEqual(self.fake.token_records, {})

    def test_tokens_are_listed_filtered_and_revoked(self):
        self.assertEqual(self.run_admin("admin", "tokens").out, "")
        self.assertIn("no tokens", self.run_admin("admin", "tokens").err)
        first = self.run_admin("admin", "token", "issue", "alice", "claude", "--label", "one").out.strip()
        second = self.run_admin("admin", "token", "issue", "alice", "chatgpt", "--label", "two").out.strip()
        self.assertNotEqual(first, second)
        ids = sorted(self.fake.token_records)
        listing = self.run_admin("admin", "tokens")
        self.assertRegex(listing.out, r"ID\s+WHO\s+USE\s+STATE\s+EXPIRES\s+LAST USED\s+LABEL")
        for jti in ids:
            self.assertIn(jti, listing.out)
        self.assertRegex(listing.out, r"alice/claude\s+mcp\s+active\s+\S+ \S+ \(in 29d\S*\)\s+never\s+one")
        self.assertEqual(self.run_admin("admin", "tokens", "--identity", "bob").out, "")
        revoke = self.run_admin("admin", "token", "revoke", ids[0])
        self.assertEqual((revoke.code, revoke.out), (0, f"revoked token {ids[0]}\n"))
        active = self.run_admin("admin", "tokens", "--active")
        self.assertNotIn(ids[0], active.out)
        self.assertIn(ids[1], active.out)
        self.assertEqual(self.run_admin("admin", "revocations").out, ids[0] + "\n")

    def test_revoking_an_unknown_token(self):
        r = self.run_admin("admin", "token", "revoke", "nosuchid")
        self.assertEqual((r.code, r.out), (1, ""))
        self.assertIn("unknown token", r.err)

    def test_the_settings_are_shown_with_their_range_and_what_needs_a_restart(self):
        r = self.run_admin("admin", "settings")
        self.assertEqual(r.code, 0, r.err)
        self.assertRegex(r.out, r"SETTING\s+VALUE\s+STATE\s+RANGE\s+NOTE")
        self.assertRegex(r.out, r"max_ttl_days\s+365d\s+default\s+1d to 3650d")
        self.assertRegex(r.out, r"oauth_access_ttl_seconds\s+library default\s+default\s+1m to 366d\s+needs a router restart")
        self.assertIn("max_ttl_days: the longest expiry", r.err)

    def test_settings_as_json_are_one_document(self):
        r = self.run_admin("admin", "settings", "--json")
        doc = r.json()
        by_key = {s["key"]: s for s in doc["data"]}
        self.assertEqual((r.code, doc["kind"], by_key["max_ttl_days"]["value"], by_key["oauth_grant_days"]["restart"]),
                         (0, "settings", 365, True))

    def test_settings_are_changed_in_one_call_and_a_restart_is_announced(self):
        r = self.run_admin("admin", "setting", "set", "max_ttl_days=90d", "default_ttl_days=14d")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("saved max_ttl_days, default_ttl_days", r.err)
        self.assertNotIn("restart", r.err)
        self.assertRegex(r.out, r"max_ttl_days\s+90d\s+set")
        self.assertEqual(self.fake.settings_set, {"max_ttl_days": 90, "default_ttl_days": 14})
        later = self.run_admin("admin", "setting", "set", "oauth_access_ttl_seconds=6h", "oauth_grant_days=60d")
        self.assertEqual(later.code, 0, later.err)
        self.assertIn("restart the router", later.err)
        self.assertEqual((self.fake.settings_set["oauth_access_ttl_seconds"], self.fake.settings_set["oauth_grant_days"]),
                         (21600, 60))

    def test_default_puts_a_setting_back(self):
        self.run_admin("admin", "setting", "set", "max_ttl_days=90")
        r = self.run_admin("admin", "setting", "set", "max_ttl_days=default")
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(self.fake.settings_set, {})
        self.assertRegex(r.out, r"max_ttl_days\s+365d\s+default")

    def test_the_ceiling_can_be_lowered_from_here_and_the_router_then_holds_it(self):
        self.run_admin("admin", "setting", "set", "max_ttl_days=60d")
        refused = self.run_admin("admin", "token", "issue", "alice", "claude", "--ttl", "90d")
        self.assertEqual((refused.code, refused.out), (1, ""))
        self.assertIn("60 days", refused.err)
        self.assertEqual(self.fake.token_records, {})
        self.assertEqual(self.run_admin("admin", "token", "issue", "alice", "claude", "--ttl", "60d").code, 0)

    def test_a_token_without_an_expiry_gets_the_default_setting(self):
        self.run_admin("admin", "setting", "set", "default_ttl_days=7d")
        self.run_admin("admin", "token", "issue", "alice", "claude")
        record = next(iter(self.fake.token_records.values()))
        self.assertLess(abs(record["expires"] - (time.time() + 7 * 86400)), 120)

    def test_setting_mistakes_are_usage_errors_and_change_nothing(self):
        for argv in (("max_ttl_days",), ("=90",), ("max_ttl_days=",), ("max_ttl_days=soon",), ("max_ttl_days=36h",),
                     ("nope=1",)):
            with self.subTest(argv=argv):
                r = self.run_admin("admin", "setting", "set", *argv)
                self.assertEqual((r.code, r.out), (2, ""))
        self.assertEqual(self.run_admin("admin", "setting", "set").code, 2)  # nothing named
        self.assertEqual(self.fake.settings_set, {})
        self.assertNotIn(("PUT", "/admin/settings"), self.fake.requests)

    def test_a_token_that_may_not_administer_cannot_read_or_change_the_settings(self):
        for argv in (("admin", "settings"), ("admin", "setting", "set", "max_ttl_days=90")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv)
                self.assertEqual((r.code, r.out), (3, ""))
        self.assertEqual(self.fake.settings_set, {})

    def test_configured_servers_and_manifests(self):
        servers = self.run_admin("admin", "servers")
        self.assertRegex(servers.out, r"sandbox\s+http\s+skills")
        self.assertRegex(servers.out, r"files\s+stdio\s+disabled")
        self.assertEqual(self.run_admin("admin", "manifest", "sandbox").json(), {"name": "sandbox"})
        none = self.run_admin("admin", "manifest", "files")
        self.assertEqual((none.code, none.out), (0, "files has no manifest\n"))
        unknown = self.run_admin("admin", "manifest", "ghost")
        self.assertEqual(unknown.code, 1)

    def test_the_tree_shows_identities_connections_and_tokens(self):
        self.run_admin("admin", "token", "issue", "alice", "ci", "--label", "build")
        r = self.run_admin("admin", "tree")
        self.assertEqual((r.code, r.err), (0, ""))
        self.assertEqual(r.out.splitlines()[0], "alice  (grants *; accounts github:alice)")
        self.assertIn("|-- chatgpt  (not stored; last seen 2030-03-17 18:46Z", r.out)
        self.assertRegex(r.out, r"\|-- ci  \(not stored; never seen signing in\)\n"
                                r"\|   `-- token \w+  mcp  active  expires \S+ \S+ \(in 29d\S*\)  build")
        self.assertIn("`-- claude  (never seen signing in)", r.out)

    def test_the_tree_as_json(self):
        doc = self.run_admin("admin", "tree", "--json").json()
        self.assertEqual((doc["ok"], doc["kind"]), (True, "tree"))
        self.assertEqual([c["name"] for c in doc["data"][0]["connections"]], ["chatgpt", "claude"])

    def test_a_connection_that_allows_nothing_says_so_and_one_that_does_not_narrow_says_nothing(self):
        self.fake.identities["alice"]["connections"]["claude"]["grants"] = []
        r = self.run_admin("admin", "tree")
        self.assertEqual((r.code, r.err), (0, ""))
        self.assertIn("`-- claude  (grants none (allows nothing); never seen signing in)", r.out)
        self.assertIn("|-- chatgpt  (not stored; last seen", r.out)  # seen only: no grants word at all
        self.assertNotIn("chatgpt  (not stored; grants", r.out)
        listing = self.run_admin("admin", "identities")
        self.assertIn("claude  (grants none (allows nothing))", listing.out)

    def test_a_router_that_predates_the_connections_route_is_told_in_a_note(self):
        self.fake.connections_route = False
        r = self.run_admin("admin", "tree")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("update and restart it", r.err)
        self.assertIn("claude", r.out)
        self.assertNotIn("chatgpt", r.out)

    def test_the_catalog_lists_tools_and_reads_unread_servers_only_with_load(self):
        r = self.run_admin("admin", "catalog")
        self.assertEqual(r.code, 0, r.err)
        self.assertRegex(r.out, r"(?m)^sandbox  Sandboxes$")
        self.assertRegex(r.out, r"sandbox_list\s+List sandboxes\.")
        self.assertRegex(r.out, r"(?m)^files  \(disabled\)$")
        self.assertRegex(r.out, r"(?m)^demo  Demo\n  tools not read yet \(add --load to read them\)$")
        loaded = self.run_admin("admin", "catalog", "demo", "--load")
        self.assertRegex(loaded.out, r"add\s+Add numbers\.")
        self.assertNotIn("sandbox_list", loaded.out)
        self.assertEqual(self.run_admin("admin", "catalog", "ghost").code, 2)

    def test_the_public_key_needs_no_token_at_all(self):
        r = self.run_cli("admin", "public-key", ROUTERCTL_TOKEN=None)
        self.assertEqual(r.code, 0, r.err)
        self.assertTrue(r.out.startswith("-----BEGIN PUBLIC KEY-----"))
        self.assertTrue(r.out.rstrip().endswith("-----END PUBLIC KEY-----"))


class TestOutputContract(RouterCase):
    def test_a_successful_json_run_writes_one_document_and_nothing_to_standard_error(self):
        for argv in (("status",), ("servers",), ("sandbox", "ls"), ("sandbox", "show"), ("exec", "--", "echo", "x"),
                     ("handle", "open"), ("skills",), ("file", "ls"), ("config",)):
            with self.subTest(argv=argv):
                r = self.run_cli("--json", *argv)
                self.assertEqual(r.err, "")
                self.assertIs(r.json()["ok"], True)

    def test_a_failed_json_run_is_still_one_document(self):
        for argv, code in ((("sandbox", "show", "ghost"), 1), (("exec", "--", "rm -rf /x"), 1), (("tools", "nosuch"), 1)):
            with self.subTest(argv=argv):
                r = self.run_cli("--json", *argv)
                doc = r.json()
                self.assertEqual((r.code, r.err, doc["ok"], doc["exit_code"]), (code, "", False, code))
                self.assertTrue(doc["message"])

    def test_verbose_traces_requests_on_standard_error_and_never_the_token(self):
        r = self.run_cli("--verbose", "sandbox", "ls")
        self.assertEqual(r.code, 0)
        self.assertRegex(r.err, r"routerctl: -> tools/call #\d+")
        self.assertNotIn(self.TOKEN, r.out + r.err)
        self.assertEqual(self.run_cli("sandbox", "ls").err, "")

    def test_the_token_never_appears_in_anything_a_command_prints(self):
        for argv in (("status",), ("config",), ("sandbox", "ls"), ("exec", "--", "echo", "x"), ("--verbose", "status")):
            with self.subTest(argv=argv):
                r = self.run_cli(*argv)
                self.assertNotIn(self.TOKEN, r.out + r.err)


class TestEntryPoint(CliCase):
    def run_module(self, *argv: str) -> subprocess.CompletedProcess:
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "ROUTERCTL_CONFIG": str(self.config)}
        return subprocess.run([sys.executable, "-B", "-m", "routerctl", *argv], cwd=PROJECT, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_python_dash_m_runs_the_program(self):
        p = self.run_module("--version")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, f"routerctl {__version__}\n", ""))

    def test_the_exit_code_reaches_the_shell(self):
        p = self.run_module("sandbox", "create", "--cpus", "0")
        self.assertEqual(p.returncode, 2)
        self.assertIn("must be more than 0", p.stderr)

    def test_ctrl_c_ends_quietly_with_the_shell_convention_130(self):
        err = Stream()
        with mock.patch("routerctl.views.cli.app.main", side_effect=KeyboardInterrupt), contextlib.redirect_stderr(err):
            self.assertEqual(run([]), 130)
        self.assertIn("interrupted", err.getvalue())


if __name__ == "__main__":
    unittest.main()
