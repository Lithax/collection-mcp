"""Sandboxes: their lifecycle and images, running commands, and shell sessions."""
from __future__ import annotations

import argparse

from ....controllers import Controllers, Result
from ..args import add_sandbox, duration, lifetime, positive_float, positive_int, shell_words
from ..registry import Registry
from ..terminal import Terminal

COMMANDS = Registry()


# -- lifecycle ---------------------------------------------------------------------------------------------
def _running(p: argparse.ArgumentParser) -> None:
    p.add_argument("--running", action="store_true", help="only the running ones")


@COMMANDS.add("sandbox ls", "list the sandboxes you can see", configure=_running)
def sandbox_ls(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.list(running_only=a.running)


def _optional_name(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", nargs="?", help="a sandbox (default: the default sandbox)")


@COMMANDS.add("sandbox show", "show one sandbox in full", configure=_optional_name, layout="detail")
def sandbox_show(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.show(a.name)


def _create_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", nargs="?", help="a-z, 0-9 and - (the server picks one when left out)")
    p.add_argument("--image", metavar="IMAGE", help="an image on the server's allow-list (see: sandbox images)")
    p.add_argument("--backend", metavar="NAME", help="docker, lxc or qemu (default: the server's)")
    p.add_argument("--cpus", type=positive_float, metavar="N", help="CPU limit, for example 0.5 or 2")
    p.add_argument("--memory", dest="memory_mb", type=positive_int, metavar="MB", help="memory limit in MiB")
    p.add_argument("--disk", dest="disk_mb", type=positive_int, metavar="MB", help="disk size in MiB")
    p.add_argument("--pids", type=positive_int, metavar="N", help="maximum number of processes")
    p.add_argument("--network", metavar="MODE", help="none (default), local or outbound; the last two may need approval")
    p.add_argument("--port", dest="ports", action="append", metavar="[HOST:]GUEST[/tcp|udp]",
                   help="publish a guest port on 127.0.0.1 (repeatable; may need approval)")
    p.add_argument("--preset", metavar="NAME", help="a named preset from the server configuration")
    p.add_argument("--env", action="append", metavar="NAME=value", help="an environment variable (repeatable; no secrets)")
    p.add_argument("--ttl", dest="ttl_seconds", type=duration, metavar="DURATION",
                   help="destroy it automatically after this long, for example 4h")
    p.add_argument("--workdir", metavar="DIR", help="working directory inside the sandbox (default /workspace)")
    p.add_argument("--mount", dest="mounts", action="append", metavar="NAME",
                   help="attach an administrator-declared host folder (repeatable; a human is asked to approve)")
    p.add_argument("--no-start", action="store_true", help="create it stopped")


@COMMANDS.add(
    "sandbox create", "create a sandbox", configure=_create_args, layout="detail",
    description="Create a sandbox. Network access is off unless asked for, and the administrator's ceilings apply.\n"
                "Network, ports and extra mounts may need a human to approve: you are asked at the keyboard.",
    epilog="example:\n  routerctl sandbox create work --image python:3.12-slim --memory 1024 --ttl 4h")
def sandbox_create(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.create(
        a.name, image=a.image, backend=a.backend, cpus=a.cpus, memory_mb=a.memory_mb, disk_mb=a.disk_mb, pids=a.pids,
        network=a.network, ports=a.ports, profile=a.preset, env=a.env, ttl_seconds=a.ttl_seconds, workdir=a.workdir,
        mounts=a.mounts, start=False if a.no_start else None)


@COMMANDS.add("sandbox start", "start a stopped sandbox", configure=_optional_name, layout="detail")
def sandbox_start(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.start(a.name)


@COMMANDS.add("sandbox stop", "stop a sandbox (its files stay)", configure=_optional_name)
def sandbox_stop(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.stop(a.name)


def _destroy_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", help="the sandbox to destroy (always named: there is no default)")


@COMMANDS.add("sandbox destroy", "destroy a sandbox", configure=_destroy_args)
def sandbox_destroy(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.destroy(a.name)


def _extend_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("by", type=duration, metavar="DURATION", help="how much longer it may live, for example 2h")
    p.add_argument("name", nargs="?", help="a sandbox (default: the default sandbox)")


@COMMANDS.add("sandbox extend", "give a sandbox with a lifetime more time", configure=_extend_args)
def sandbox_extend(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.extend(a.by, a.name)


def _edit_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", nargs="?", help="a sandbox (default: the default sandbox)")
    p.add_argument("--cpus", type=positive_float, metavar="N", help="new CPU limit, for example 0.5 or 2")
    p.add_argument("--memory", dest="memory_mb", type=positive_int, metavar="MB", help="new memory limit in MiB")
    p.add_argument("--pids", type=positive_int, metavar="N", help="new maximum number of processes")
    p.add_argument("--ttl", dest="ttl_seconds", type=lifetime, metavar="DURATION",
                   help="new lifetime counted from now, for example 4h; 'none' for no time limit if the server allows it")


@COMMANDS.add(
    "sandbox edit", "change the cpus, memory, processes or lifetime of a sandbox", configure=_edit_args, layout="detail",
    description="Change the limits of a sandbox that exists, inside the server's ceilings. docker applies cpus, memory and\n"
                "pids at once; qemu at the next start (the answer says 'saved'); lxc cannot. The disk, network, ports,\n"
                "folder mappings and image are fixed when a sandbox is created. Needs a sandbox server that has the\n"
                "sandbox_update tool.",
    epilog="examples:\n  routerctl sandbox edit work --memory 2048 --cpus 2\n  routerctl sandbox edit work --ttl 8h")
def sandbox_edit(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.update(a.name, cpus=a.cpus, memory_mb=a.memory_mb, pids=a.pids, ttl_seconds=a.ttl_seconds)


@COMMANDS.add("sandbox backends", "show the backends, ceilings and mounts your identity may use")
def sandbox_backends(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.backends()


def _backend_only(p: argparse.ArgumentParser) -> None:
    p.add_argument("--backend", metavar="NAME", help="docker, lxc or qemu (default: the server's)")


def _image_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("image", help="an image reference")
    _backend_only(p)


@COMMANDS.add("sandbox images", "list the images the server has", configure=_backend_only)
def sandbox_images(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.images(a.backend)


@COMMANDS.add("sandbox pull", "pull an image (it must be on the server's allow-list)", configure=_image_args)
def sandbox_pull(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.pull_image(a.image, a.backend)


@COMMANDS.add("sandbox rmi", "remove an image", configure=_image_args)
def sandbox_rmi(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.sandboxes.remove_image(a.image, a.backend)


def _defaults_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--sandbox", metavar="NAME", help="make this the default sandbox of the chat handle")
    p.add_argument("--lean", action="store_true",
                   help="shorter command output for the chat handle (no status line unless it failed, no labels)")


@COMMANDS.add(
    "sandbox defaults", "show or set the defaults of the chat handle", configure=_defaults_args,
    description="Without options: show the defaults of the chat handle. With --sandbox and/or --lean: set them.\n"
                "Defaults belong to a handle, so --handle or $ROUTERCTL_HANDLE is needed (see: routerctl handle open).")
def sandbox_defaults(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    if a.sandbox or a.lean:
        return ctl.sandboxes.set_defaults(sandbox=a.sandbox, lean=a.lean)
    return ctl.sandboxes.show_defaults()


# -- running commands --------------------------------------------------------------------------------------
def _exec_args(p: argparse.ArgumentParser) -> None:
    add_sandbox(p)
    p.add_argument("--cwd", metavar="DIR", help="working directory inside the sandbox")
    p.add_argument("--timeout", metavar="DURATION", type=duration, help="stop the command after this long, for example 90 or 15m")
    p.add_argument("--session", metavar="NAME", help="a shell session: it keeps its directory and exported variables")
    p.add_argument("--stdin", action="store_true", help="send this program's standard input to the command")
    p.add_argument("words", nargs=argparse.REMAINDER, metavar="COMMAND", help="the command (put -- before it)")


@COMMANDS.add(
    "exec", "run a command in a sandbox", configure=_exec_args,
    description="Run a command in a sandbox. Its output arrives on the matching streams and this program exits with\n"
                "its status, so it works in shell scripts. One quoted word is a shell command line (pipes and && work);\n"
                "several words are passed on as they are. A command that needs a human's approval asks you here.",
    epilog="examples:\n"
           "  routerctl exec -- make test\n"
           "  routerctl exec --cwd /workspace/app -- 'git status --short | head'\n"
           "  routerctl exec --sandbox work --timeout 5m -- pytest -q")
def exec_(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    command = shell_words(a.words)
    stdin = term.read_text("the command's input") if a.stdin else None
    return ctl.commands.run(command, sandbox=a.sandbox, cwd=a.cwd, timeout=a.timeout, stdin=stdin, session=a.session)


def _check_args(p: argparse.ArgumentParser) -> None:
    add_sandbox(p)
    p.add_argument("--cwd", metavar="DIR", help="working directory inside the sandbox")
    p.add_argument("words", nargs=argparse.REMAINDER, metavar="COMMAND", help="the command (put -- before it)")


@COMMANDS.add("check", "say whether a command would run, need approval or be blocked (nothing is run)",
              configure=_check_args, epilog="example:\n  routerctl check -- 'rm -rf build'")
def check(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.commands.check(shell_words(a.words, "routerctl check -- COMMAND"), cwd=a.cwd, sandbox=a.sandbox)


@COMMANDS.add("shell info", "show how commands run in a sandbox (limits, sessions)", configure=add_sandbox)
def shell_info(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.commands.shell_info(a.sandbox)


def _reset_args(p: argparse.ArgumentParser) -> None:
    add_sandbox(p)
    p.add_argument("--session", metavar="NAME", help="the session to reset (default: the handle's own)")


@COMMANDS.add("shell reset", "forget a shell session's directory and exported variables", configure=_reset_args)
def shell_reset(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.commands.reset_session(session=a.session, sandbox=a.sandbox)
