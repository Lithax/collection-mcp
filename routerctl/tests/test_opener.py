"""The browser opener of `routerctl web`: where it looks, what it runs and what it says. Nothing is opened for real."""
from __future__ import annotations

import subprocess
import unittest
import webbrowser
from unittest import mock

from routerctl.settings import ConfigStore
from routerctl.views.web import make_server
from routerctl.views.web.opener import GRACE, _launch, candidates, in_wsl, open_browser, why_not
from routerctl.views.web.server import announce
from tests.support import CliCase

URL = "http://127.0.0.1:8787/?key=abc_DEF-123"
WSL_KERNEL = "Linux version 5.15.153.1-microsoft-standard-WSL2 (root@1234) (gcc (GCC) 11.2.0)"
WSL1_KERNEL = "Linux version 4.4.0-19041-Microsoft (Microsoft@Microsoft.com) (gcc version 5.4.0)"
PLAIN_KERNEL = "Linux version 6.8.0-45-generic (buildd@lcy02-amd64-103) (gcc (Ubuntu 13.2.0))"


def which_of(*names: str):
    """A `which` that knows only these programs."""
    return lambda name: f"/usr/bin/{name}" if name in names else None


class TestWsl(unittest.TestCase):
    def test_the_environment_or_the_kernel_says_it_is_wsl(self):
        for env, kernel in (({"WSL_DISTRO_NAME": "Debian"}, ""), ({"WSL_INTEROP": "/run/WSL/1_interop"}, ""),
                            ({}, WSL_KERNEL), ({}, WSL1_KERNEL)):
            with self.subTest(env=env, kernel=kernel[:30]):
                self.assertTrue(in_wsl(env, "linux", kernel))

    def test_a_plain_linux_and_other_systems_are_not(self):
        self.assertFalse(in_wsl({}, "linux", PLAIN_KERNEL))
        self.assertFalse(in_wsl({"WSL_DISTRO_NAME": "Debian"}, "darwin", ""))  # the variable alone does not make a Mac WSL
        self.assertFalse(in_wsl({"WSL_DISTRO_NAME": "Debian"}, "win32", ""))


class TestCandidates(unittest.TestCase):
    def test_wsl_tries_wslview_then_explorer_then_powershell_and_never_xdg_open(self):
        found = candidates(URL, platform="linux", env={"DISPLAY": ":0"}, wsl=True,
                           which=which_of("wslview", "explorer.exe", "powershell.exe", "xdg-open", "gio"))
        self.assertEqual([c[1][0] for c in found], ["wslview", "explorer.exe", "powershell.exe"])
        self.assertEqual({c[0] for c in found}, {"Windows browser"})
        self.assertEqual([c[2] for c in found], [False, True, False])  # explorer.exe exits 1 when it worked
        self.assertEqual(found[0][1], ["wslview", URL])
        self.assertEqual(found[2][1][-1], f"Start-Process '{URL}'")

    def test_wsl_without_a_windows_program_has_nothing_to_run(self):
        self.assertEqual(candidates(URL, platform="linux", env={"DISPLAY": ":0"}, wsl=True,
                                    which=which_of("xdg-open", "gio")), [])

    def test_an_address_with_a_quote_is_never_put_inside_powershell_quotes(self):
        self.assertEqual(candidates("http://x/?k=a'b", platform="linux", env={}, wsl=True,
                                    which=which_of("powershell.exe")), [])

    def test_linux_needs_a_display_before_it_tries_anything(self):
        both = which_of("xdg-open", "gio")
        self.assertEqual(candidates(URL, platform="linux", env={}, wsl=False, which=both), [])
        shown = candidates(URL, platform="linux", env={"DISPLAY": ":0"}, wsl=False, which=both)
        self.assertEqual([c[1] for c in shown], [["xdg-open", URL], ["gio", "open", URL]])
        wayland = candidates(URL, platform="linux", env={"WAYLAND_DISPLAY": "wayland-0"}, wsl=False, which=which_of("gio"))
        self.assertEqual([c[1] for c in wayland], [["gio", "open", URL]])

    def test_a_mac_uses_open(self):
        self.assertEqual(candidates(URL, platform="darwin", env={}, wsl=False, which=which_of("open")),
                         [("browser", ["open", URL], False)])


class TestOpenBrowser(unittest.TestCase):
    def opener(self, works: set[str], **kw):
        calls: list[tuple[list[str], bool]] = []

        def launch(argv, any_exit):
            calls.append((list(argv), any_exit))
            return argv[0] in works

        kw.setdefault("which", which_of("wslview", "explorer.exe", "powershell.exe"))
        kw.setdefault("env", {})
        kw.setdefault("platform", "linux")
        kw.setdefault("wsl", True)
        return open_browser(URL, launch=launch, **kw), calls

    def test_the_first_opener_that_works_names_itself_and_the_rest_are_not_tried(self):
        used, calls = self.opener({"explorer.exe"})
        self.assertEqual(used, "Windows browser")
        self.assertEqual([c[0][0] for c in calls], ["wslview", "explorer.exe"])

    def test_nothing_that_works_is_none_and_every_candidate_was_tried(self):
        used, calls = self.opener(set())
        self.assertIsNone(used)
        self.assertEqual([c[0][0] for c in calls], ["wslview", "explorer.exe", "powershell.exe"])

    def test_no_program_at_all_launches_nothing(self):
        used, calls = self.opener({"wslview"}, which=which_of())
        self.assertEqual((used, calls), (None, []))

    def test_wsl_is_found_from_the_environment_when_it_is_not_told(self):
        used, _ = self.opener({"wslview"}, wsl=None, env={"WSL_DISTRO_NAME": "Debian"})
        self.assertEqual(used, "Windows browser")

    def test_windows_itself_uses_the_default_browser(self):
        self.assertEqual(open_browser(URL, platform="win32", fallback=lambda url: True), "browser")
        self.assertIsNone(open_browser(URL, platform="win32", fallback=lambda url: False))

        def broken(url):
            raise webbrowser.Error("no browser")

        self.assertIsNone(open_browser(URL, platform="win32", fallback=broken))


class TestLaunch(unittest.TestCase):
    """The real launcher, with a Popen that records how it was called (and one run with real programs)."""

    def patched(self, wait):
        popen = mock.patch("routerctl.views.web.opener.subprocess.Popen")
        started = popen.start()
        self.addCleanup(popen.stop)
        started.return_value.wait.side_effect = wait
        return started

    def test_all_the_output_of_an_opener_is_thrown_away(self):
        started = self.patched(lambda timeout: 0)
        self.assertTrue(_launch(["xdg-open", URL], False))
        kwargs = started.call_args.kwargs
        self.assertEqual((kwargs["stdin"], kwargs["stdout"], kwargs["stderr"]),
                         (subprocess.DEVNULL, subprocess.DEVNULL, subprocess.DEVNULL))
        self.assertTrue(kwargs["start_new_session"])

    def test_an_opener_that_fails_does_not_count_unless_any_exit_does(self):
        self.patched(lambda timeout: 1)
        self.assertFalse(_launch(["xdg-open", URL], False))
        self.assertTrue(_launch(["explorer.exe", URL], True))

    def test_an_opener_still_running_after_a_moment_is_a_browser_that_took_the_address(self):
        def slow(timeout):
            self.assertEqual(timeout, GRACE)
            raise subprocess.TimeoutExpired("browser", timeout)

        self.patched(slow)
        self.assertTrue(_launch(["xdg-open", URL], False))

    def test_a_program_that_is_not_there_is_a_failure_not_an_error(self):
        self.assertFalse(_launch(["no-such-program-routerctl-test", URL], False))

    def test_with_real_programs(self):
        self.assertTrue(_launch(["true"], False))
        self.assertFalse(_launch(["false"], False))
        self.assertTrue(_launch(["false"], True))


class TestWhyNot(unittest.TestCase):
    def test_wsl_is_told_to_paste_the_address_into_the_windows_browser(self):
        text = why_not({}, "linux", wsl=True)
        self.assertIn("browser on Windows", text)
        self.assertIn("paste the address above", text)

    def test_a_linux_without_a_display_says_so(self):
        self.assertIn("no display", why_not({}, "linux", wsl=False))
        self.assertNotIn("no display", why_not({"DISPLAY": ":0"}, "linux", wsl=False))

    def test_anything_else_is_asked_to_paste_the_address(self):
        self.assertEqual(why_not({"DISPLAY": ":0"}, "linux", wsl=False), "could not open a browser: paste the address above into one")


class TestAnnounce(CliCase):
    def setUp(self) -> None:
        super().setUp()
        self.server = make_server(ConfigStore(self.config, env={}), self.env(), {}, port=0, key="k1")
        self.addCleanup(self.server.server_close)
        self.said: list[str] = []

    def test_the_address_and_what_to_do_are_said_in_plain_lines(self):
        thread = announce(self.server, self.said.append, host="127.0.0.1", open_browser=False)
        self.assertIsNone(thread)
        self.assertEqual(self.said[0], f"routerctl web is running at http://127.0.0.1:{self.server.port}/")
        self.assertIn("?key=k1", self.said[2])
        self.assertIn(f":{self.server.port}/", self.said[2])
        self.assertIn("leave this window open", self.said[3])
        self.assertIn("Ctrl-C", self.said[3])
        self.assertEqual(len(self.said), 4)  # nothing about browsers when told not to open one

    def test_a_browser_that_opened_is_said_after_the_lines(self):
        seen: list[str] = []

        def opener(url):
            seen.append(url)
            return "Windows browser"

        thread = announce(self.server, self.said.append, host="127.0.0.1", opener=opener)
        thread.join(10)
        self.assertEqual(seen, [self.server.url])
        self.assertEqual(self.said[-1], "opened it in your Windows browser.")
        self.assertEqual(len(self.said), 5)

    def test_a_browser_that_did_not_open_says_what_to_do_instead(self):
        thread = announce(self.server, self.said.append, host="127.0.0.1", opener=lambda url: None,
                          advice=lambda: "paste the address above into a browser")
        thread.join(10)
        self.assertEqual(self.said[-1], "paste the address above into a browser")

    def test_an_opener_that_raises_does_not_take_the_server_down(self):
        def broken(url):
            raise RuntimeError("boom")

        thread = announce(self.server, self.said.append, host="127.0.0.1", opener=broken, advice=lambda: "paste it")
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.said[-1], "paste it")


class TestCommandHelp(CliCase):
    def test_the_help_says_where_the_page_opens_and_that_the_command_keeps_running(self):
        text = self.run_cli("web", "--help").out
        self.assertIn("WSL", text)
        self.assertIn("Leave this command running", text)


if __name__ == "__main__":
    unittest.main()
