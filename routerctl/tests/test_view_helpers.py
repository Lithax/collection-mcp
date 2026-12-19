"""View helpers that need no router: argument parsing, tables, the terminal, the renderers and the approval prompt."""
from __future__ import annotations

import argparse
import json
import shlex
import unittest
from pathlib import Path
import tempfile

from routerctl.controllers import Result
from routerctl.errors import AuthError, UsageError
from routerctl.models.types import IssuedToken, TokenRecord, parse_exec
from routerctl.views.cli.app import _elicitor, _printable, _tree
from routerctl.views.cli.args import (call_arguments, content_from, duration, list_choice, positive_float,
                                      positive_int, read_local, shell_words, split_list, switch)
from routerctl.views.cli.registry import Command
from routerctl.views.cli.render import _RENDERERS, payload, render
from routerctl.views.cli.tables import cell, clip, joined, pairs, table, when
from tests.support import terminal


class TestArgumentTypes(unittest.TestCase):
    def test_duration_takes_units_and_explains_a_mistake(self):
        self.assertEqual((duration("90"), duration("15m"), duration("1h30m"), duration("30d")), (90, 900, 5400, 2592000))
        with self.assertRaises(argparse.ArgumentTypeError) as ctx:
            duration("soon")
        self.assertIn("not a duration", str(ctx.exception))
        self.assertIn("for example", str(ctx.exception))

    def test_numbers_must_be_positive(self):
        self.assertEqual((positive_int("3"), positive_float("0.5")), (3, 0.5))
        for bad, what in (("0", "at least 1"), ("-2", "at least 1"), ("x", "whole number")):
            with self.assertRaisesRegex(argparse.ArgumentTypeError, what):
                positive_int(bad)
        for bad in ("0", "-1", "x"):
            with self.assertRaises(argparse.ArgumentTypeError):
                positive_float(bad)


class TestListsAndSwitches(unittest.TestCase):
    def test_a_repeated_option_and_a_comma_list_both_work(self):
        self.assertEqual(split_list(["a,b", "c", " d ,"]), ["a", "b", "c", "d"])
        self.assertEqual(split_list(None), [])

    def test_none_keeps_empty_clears_and_a_list_replaces(self):
        self.assertIsNone(list_choice(None, False, "--grant", "--no-grants"))
        self.assertEqual(list_choice(None, True, "--grant", "--no-grants"), [])
        self.assertEqual(list_choice(["a,b"], False, "--grant", "--no-grants"), ["a", "b"])

    def test_clearing_and_setting_at_once_is_a_usage_error(self):
        with self.assertRaisesRegex(UsageError, "contradict"):
            list_choice(["a"], True, "--grant", "--no-grants")

    def test_two_flags_for_one_setting(self):
        self.assertIs(switch(True, False, "--disable", "--enable"), True)
        self.assertIs(switch(False, True, "--disable", "--enable"), False)
        self.assertIsNone(switch(False, False, "--disable", "--enable"))
        with self.assertRaisesRegex(UsageError, "contradict"):
            switch(True, True, "--disable", "--enable")


class TestShellWords(unittest.TestCase):
    def test_the_separator_is_dropped(self):
        self.assertEqual(shell_words(["--", "make", "test"]), "make test")

    def test_one_word_is_a_shell_line_as_typed(self):
        self.assertEqual(shell_words(["--", "ls | wc -l && echo done"]), "ls | wc -l && echo done")

    def test_several_words_are_quoted_so_they_arrive_as_typed(self):
        line = shell_words(["echo", "a b", "it's", "$HOME"])
        self.assertEqual(shlex.split(line), ["echo", "a b", "it's", "$HOME"])

    def test_no_command_says_how_to_write_one(self):
        for words in ([], ["--"]):
            with self.assertRaises(UsageError) as ctx:
                shell_words(words)
            self.assertIn("routerctl exec", ctx.exception.hint)


class TestCallArguments(unittest.TestCase):
    def test_nothing_given_is_none(self):
        self.assertIsNone(call_arguments(None, None, None, terminal()))

    def test_text_pairs_and_json_pairs(self):
        got = call_arguments(["a=1", "b:=2", "c:=true", "d:=[1,2]", "e=x=y", "f:=null"], None, None, terminal())
        self.assertEqual(got, {"a": "1", "b": 2, "c": True, "d": [1, 2], "e": "x=y", "f": None})

    def test_pairs_go_on_top_of_a_whole_object(self):
        got = call_arguments(["a=1"], '{"a": 0, "z": 9}', None, terminal())
        self.assertEqual(got, {"a": "1", "z": 9})

    def test_the_object_can_come_from_standard_input_or_a_file(self):
        self.assertEqual(call_arguments(None, None, "-", terminal('{"n": 1}')), {"n": 1})
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "args.json"
            path.write_text('{"m": 2}', encoding="utf-8")
            self.assertEqual(call_arguments(None, None, str(path), terminal()), {"m": 2})

    def test_mistakes_say_what_to_write_instead(self):
        for pairs_, args_json, needle in ((["nonsense"], None, "NAME=text"), (["a:=notjson"], None, "needs JSON"),
                                          (None, "[1]", "JSON object"), (None, "{bad", "not valid JSON")):
            with self.subTest(pairs=pairs_, args=args_json), self.assertRaises(UsageError) as ctx:
                call_arguments(pairs_, args_json, None, terminal())
            self.assertIn(needle, str(ctx.exception) + ctx.exception.hint)

    def test_a_missing_file_is_a_usage_error(self):
        with self.assertRaisesRegex(UsageError, "cannot read"):
            call_arguments(None, None, "/nonexistent/args.json", terminal())


class TestContentFrom(unittest.TestCase):
    def test_text_wins_and_may_be_empty(self):
        self.assertEqual(content_from("hi", None, terminal()), "hi")
        self.assertEqual(content_from("", None, terminal()), "")

    def test_a_local_file_or_standard_input(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "f.txt"
            path.write_text("from file", encoding="utf-8")
            self.assertEqual(content_from(None, str(path), terminal()), "from file")
        self.assertEqual(content_from(None, "-", terminal("piped")), "piped")
        self.assertEqual(content_from(None, None, terminal("piped")), "piped")

    def test_both_sources_are_refused(self):
        with self.assertRaisesRegex(UsageError, "not both"):
            content_from("a", "b", terminal())

    def test_a_keyboard_is_never_waited_on(self):
        with self.assertRaisesRegex(UsageError, "standard input is a terminal"):
            content_from(None, None, terminal("typed", tty=True))

    def test_a_file_that_is_not_text_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "blob"
            path.write_bytes(b"\xff\xfe\x00bad")
            with self.assertRaisesRegex(UsageError, "not UTF-8"):
                read_local(str(path))


class TestTerminal(unittest.TestCase):
    def test_lines_end_with_exactly_one_newline(self):
        term = terminal()
        term.say("a")
        term.say("b\n")
        term.note("c")
        self.assertEqual((term.stdout.getvalue(), term.stderr.getvalue()), ("a\nb\n", "c\n"))

    def test_yes_is_the_only_yes(self):
        for typed, expected in (("y\n", True), ("YES\n", True), ("n\n", False), ("\n", False), ("sure\n", False), ("", False)):
            with self.subTest(typed=typed):
                self.assertIs(terminal(typed).confirm("ok?"), expected)

    def test_a_piped_secret_is_its_first_line_trimmed(self):
        self.assertEqual(terminal("  mcpr_x  \nsecond\n").read_secret("Token: "), "mcpr_x")

    def test_an_empty_secret_says_how_to_give_one(self):
        with self.assertRaises(UsageError) as ctx:
            terminal("\n").read_secret("Token: ")
        self.assertIn("--token-file", ctx.exception.hint)


class TestTables(unittest.TestCase):
    def test_cell_values(self):
        self.assertEqual([cell(None), cell(True), cell(False), cell("a\n  b"), cell(""), cell(3)],
                         ["-", "yes", "no", "a b", "-", "3"])

    def test_clip_keeps_the_first_line_and_marks_the_cut(self):
        self.assertEqual(clip("line one\nline two", 10), "line one")
        self.assertEqual(clip("abcdefghijklmnop", 10), "abcdefg...")
        self.assertEqual(clip("", 10), "")

    def test_a_table_is_aligned_and_has_no_trailing_spaces(self):
        self.assertEqual(table(("A", "BB"), [("x", "y"), ("long", None)]), ["A     BB", "x     y", "long  -"])

    def test_pairs_line_up_the_values(self):
        self.assertEqual(pairs([("a", 1), ("long", None)]), ["a:    1", "long: -"])
        self.assertEqual(pairs([("a", 1)], "  "), ["  a: 1"])

    def test_joined_is_none_when_empty(self):
        self.assertEqual(joined(["a", "b"]), "a, b")
        self.assertIsNone(joined([]))

    def test_when_says_how_far_away_a_time_is(self):
        t = 1_000_000_000  # 2001-09-09 01:46:40 UTC
        self.assertEqual(when(t, now=t + 30 * 86400), "2001-09-09 01:46Z (30d ago)")
        self.assertEqual(when(t + 90, now=t), "2001-09-09 01:48Z (in 1m30s)")
        self.assertEqual((when(None), when(None, never="never")), ("-", "never"))


class TestRender(unittest.TestCase):
    def shown(self, result: Result, **kw):
        term = terminal()
        render(result, term, **kw)
        return term.stdout.getvalue(), term.stderr.getvalue()

    def test_a_failure_is_on_standard_error_only(self):
        self.assertEqual(self.shown(Result.failure(UsageError("bad", hint="try x"))), ("", "error: bad\nhint: try x\n"))

    def test_a_message_without_data_is_the_answer(self):
        self.assertEqual(self.shown(Result.info("done")), ("done\n", ""))

    def test_a_message_beside_data_is_about_the_run_so_it_goes_to_standard_error(self):
        self.assertEqual(self.shown(Result.success("text", "body", message="note")), ("body\n", "note\n"))

    def test_json_is_one_document_and_nothing_else(self):
        out, err = self.shown(Result.success("handle", "rh_x", message="m", notes=("n",)), as_json=True)
        self.assertEqual(json.loads(out), {"ok": True, "kind": "handle", "exit_code": 0, "message": "m",
                                           "data": "rh_x", "notes": ["n"]})
        self.assertEqual(err, "")

    def test_json_carries_a_failure_with_its_hint_and_exit_code(self):
        out, err = self.shown(Result.failure(AuthError("refused", hint="log in")), as_json=True)
        self.assertEqual(json.loads(out), {"ok": False, "kind": "error", "exit_code": 3, "message": "refused",
                                           "hint": "log in", "data": None})
        self.assertEqual(err, "")

    def test_a_command_output_keeps_its_two_streams(self):
        res = parse_exec("exit code: 2  (0.02s)\n--- stdout ---\nout line\n--- stderr ---\nerr line")
        self.assertEqual(self.shown(Result.success("exec", res, exit_code=2)), ("out line\n", "err line\n"))

    def test_a_timed_out_command_is_said_in_words(self):
        res = parse_exec("TIMED OUT after 5s; the command was killed")
        out, err = self.shown(Result.success("exec", res, exit_code=124))
        self.assertEqual(out, "")
        self.assertIn("timed out", err)

    def test_an_issued_token_is_alone_on_standard_output(self):
        issued = IssuedToken("mcpr_secret", TokenRecord(id="abc", identity="alice", connection="claude", use="mcp",
                                                        label="laptop", expires=2_000_000_000))
        out, err = self.shown(Result.success("token", issued, message="issued token abc"))
        self.assertEqual(out, "mcpr_secret\n")
        self.assertIn("for alice/claude, use mcp", err)
        self.assertIn("'laptop'", err)

    def test_no_token_is_just_none(self):
        data = {"url": "http://x/mcp", "profile": "default", "token": "(none)", "token_source": "none",
                "sandbox_server": "sandbox", "handle": None, "server": None, "protocol": None, "servers": None,
                "admin": None}
        out, _ = self.shown(Result(ok=False, kind="status", data=data, message="down", exit_code=4))
        self.assertIn("(none)", out)
        self.assertNotIn("from none", out)

    def test_payload_has_the_fields_a_web_view_would_read(self):
        self.assertEqual(set(payload(Result.success("text", "x"))), {"ok", "kind", "exit_code", "data"})

    def test_every_documented_kind_has_a_renderer(self):
        kinds = {"status", "config", "handle", "servers", "configured", "tools", "tool", "skills", "sandboxes",
                 "backends", "exec", "check", "text", "identities", "profiles", "tokens", "token", "revocations",
                 "manifest", "key"}
        self.assertEqual(kinds - set(_RENDERERS), set())


class TestApprovalPrompt(unittest.TestCase):
    YES_NO = {"properties": {"approve": {"type": "boolean"}}}

    def test_nobody_is_asked_when_input_is_piped(self):
        self.assertIsNone(_elicitor(terminal("y\n", tty=False)))

    def test_yes_approves_and_the_question_is_shown_on_standard_error(self):
        term = terminal("y\n", tty=True)
        answer = _elicitor(term)("Run rm?", self.YES_NO)
        self.assertEqual(answer, {"action": "accept", "content": {"approve": True}})
        self.assertIn("Run rm?", term.stderr.getvalue())
        self.assertIn("Approve?", term.stderr.getvalue())
        self.assertEqual(term.stdout.getvalue(), "")

    def test_anything_but_yes_declines(self):
        for typed in ("n\n", "\n", "maybe\n", ""):
            with self.subTest(typed=typed):
                self.assertEqual(_elicitor(terminal(typed, tty=True))("q", self.YES_NO), {"action": "decline"})

    def test_a_question_that_is_not_yes_or_no_is_declined_without_asking(self):
        term = terminal("y\n", tty=True)
        answer = _elicitor(term)("Pick a colour", {"properties": {"colour": {"type": "string"}}})
        self.assertEqual(answer, {"action": "decline"})
        self.assertNotIn("Approve?", term.stderr.getvalue())

    def test_a_question_without_fields_is_a_plain_yes_or_no(self):
        self.assertEqual(_elicitor(terminal("y\n", tty=True))("ok?", {}), {"action": "accept", "content": {}})

    def test_escape_sequences_in_the_question_cannot_redraw_the_screen(self):
        term = terminal("n\n", tty=True)
        _elicitor(term)("run \x1b[2J\x1b]0;evil\x07 now\tok\n", {})
        shown = term.stderr.getvalue()
        self.assertNotIn("\x1b", shown)
        self.assertNotIn("\x07", shown)
        self.assertIn("now\tok", shown)

    def test_printable_keeps_text_and_replaces_controls(self):
        self.assertEqual(_printable("ok\x1b[31mred\x07\n\tfine \u00e9"), "ok?[31mred?\n\tfine \u00e9")
        self.assertEqual(_printable("c1\x9bcontrol"), "c1?control")


def _cmd(path: str) -> Command:
    return Command(tuple(path.split()), "help", lambda ctl, a, term: Result.info("x"))


class TestCommandTree(unittest.TestCase):
    def test_a_word_cannot_be_both_a_command_and_a_group(self):
        with self.assertRaisesRegex(ValueError, "command and also a group"):
            _tree([_cmd("sandbox"), _cmd("sandbox ls")], {})
        with self.assertRaisesRegex(ValueError, "command and also a group"):
            _tree([_cmd("sandbox ls"), _cmd("sandbox")], {})

    def test_a_command_cannot_be_defined_twice(self):
        with self.assertRaisesRegex(ValueError, "defined twice"):
            _tree([_cmd("a b"), _cmd("a b")], {})

    def test_group_help_comes_from_the_table_and_order_is_kept(self):
        root = _tree([_cmd("z one"), _cmd("a two"), _cmd("z three")], {("z",): "the z group"})
        self.assertEqual(list(root.children), ["z", "a"])
        self.assertEqual(root.children["z"].help, "the z group")
        self.assertEqual(list(root.children["z"].children), ["one", "three"])


if __name__ == "__main__":
    unittest.main()
