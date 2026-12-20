"""Open the web view's address in a browser quietly, and say what happened.

`webbrowser.open` hands the address to xdg-open, and xdg-open prints a line for every browser it cannot find. On a headless
WSL2 (a Linux with no browser next to a Windows that has one) that is a screenful of noise and no page. Here the opener is
chosen for where this runs, its output is thrown away, and the answer is a short name for what opened the page, or None
(then the caller tells the person to open the address themselves).

  WSL      wslview, explorer.exe, powershell.exe: the browser on Windows, which reaches this server on localhost
  macOS    open
  Windows  the default browser
  Linux    xdg-open or gio open, and only when there is a display
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Callable, Mapping, Sequence

GRACE = 3.0  # seconds an opener may take to finish; one still running after that is a browser that took the address

# What to run (label for the person, argv, whether any exit status counts as success: explorer.exe exits 1 when it worked)
Candidate = tuple[str, list[str], bool]
Launch = Callable[[Sequence[str], bool], bool]
Which = Callable[[str], "str | None"]


def in_wsl(env: Mapping[str, str] | None = None, platform: str | None = None, version: str | None = None) -> bool:
    """True when this Linux is the Linux of WSL, the Windows Subsystem for Linux (`version` is /proc/version's text)."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if not platform.startswith("linux"):
        return False
    if env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP"):
        return True
    if version is None:
        try:
            version = Path("/proc/version").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
    return "microsoft" in version.lower()


def _has_display(env: Mapping[str, str]) -> bool:
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def candidates(url: str, *, platform: str, env: Mapping[str, str], which: Which, wsl: bool) -> list[Candidate]:
    """The ways to open `url` here, best first. Only programs that exist are listed."""
    found: list[Candidate] = []

    def add(label: str, argv: list[str], any_exit: bool = False) -> None:
        if which(argv[0]):
            found.append((label, argv, any_exit))

    if wsl:
        add("Windows browser", ["wslview", url])
        add("Windows browser", ["explorer.exe", url], any_exit=True)
        if "'" not in url:  # the address goes inside quotes for PowerShell
            add("Windows browser", ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", f"Start-Process '{url}'"])
    elif platform == "darwin":
        add("browser", ["open", url])
    elif platform.startswith("linux") and _has_display(env):
        add("browser", ["xdg-open", url])
        add("browser", ["gio", "open", url])
    return found


def _launch(argv: Sequence[str], any_exit: bool) -> bool:
    """Run an opener with its output thrown away. True when it started and did not fail.

    One that is still running after GRACE seconds is a browser that took the address, and is left alone."""
    try:
        proc = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    try:
        code = proc.wait(timeout=GRACE)
    except subprocess.TimeoutExpired:
        return True
    return any_exit or code == 0


def open_browser(url: str, *, env: Mapping[str, str] | None = None, platform: str | None = None,
                 which: Which = shutil.which, launch: Launch = _launch, wsl: bool | None = None,
                 fallback: Callable[[str], bool] = webbrowser.open) -> str | None:
    """Open `url` without a word on the terminal. Returns what opened it ("browser", "Windows browser") or None.

    Everything that touches the machine is a parameter, so the choice of opener can be tested without opening anything."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if platform in ("win32", "cygwin"):
        try:
            return "browser" if fallback(url) else None
        except (webbrowser.Error, OSError):
            return None
    on_wsl = in_wsl(env, platform) if wsl is None else wsl
    for label, argv, any_exit in candidates(url, platform=platform, env=env, which=which, wsl=on_wsl):
        if launch(argv, any_exit):
            return label
    return None


def why_not(env: Mapping[str, str] | None = None, platform: str | None = None, wsl: bool | None = None) -> str:
    """What to tell a person when no browser could be opened from here."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    on_wsl = in_wsl(env, platform) if wsl is None else wsl
    if on_wsl:
        return ("could not open the browser on Windows from here: paste the address above into it "
                "(Windows reaches this server on localhost)")
    if platform.startswith("linux") and not _has_display(env):
        return "there is no display here: paste the address above into a browser on this machine (or forward the port over ssh)"
    return "could not open a browser: paste the address above into one"
