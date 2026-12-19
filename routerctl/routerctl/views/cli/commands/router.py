"""The router itself: its servers, their tools and skills, and raw tool calls."""
from __future__ import annotations

import argparse

from ....controllers import Controllers, Result
from ..args import call_arguments
from ..registry import Registry
from ..terminal import Terminal

COMMANDS = Registry()


@COMMANDS.add("servers", "list the servers this token may reach")
def servers(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.servers()


def _tools_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("server", help="a server name (see: routerctl servers)")


@COMMANDS.add("tools", "list the tools of one server", configure=_tools_args,
              description="List a server's tools. `listed` ones are in this connection's own tool list; `call` ones\n"
                          "are reachable only through `routerctl call`.")
def tools(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.tools(a.server)


def _tool_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("server", help="a server name")
    p.add_argument("tool", help="a tool name")


@COMMANDS.add("tool", "show one tool's description and argument schema", configure=_tool_args)
def tool(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.tool(a.server, a.tool)


def _skills_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", nargs="?", help="a skill (without it: list the skills the router serves)")
    p.add_argument("file", nargs="?", help="a supporting file of that skill")


@COMMANDS.add("skills", "list the skills the router serves, or read one", configure=_skills_args,
              epilog="examples:\n  routerctl skills\n  routerctl skills sandbox-collab")
def skills(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.skills(a.name, a.file)


def _restart_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("server", help="a server name")


@COMMANDS.add("restart", "drop this connection's cached sessions to a server (it reconnects on the next call)",
              configure=_restart_args)
def restart(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.restart(a.server)


def _call_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("tool", help="a tool name, or server.tool")
    p.add_argument("pairs", nargs="*", metavar="NAME=VALUE", help="an argument: NAME=text, or NAME:=JSON")
    p.add_argument("--server", metavar="NAME", help="which server, when the tool name alone is ambiguous")
    p.add_argument("--args", metavar="JSON", help="all arguments as one JSON object")
    p.add_argument("--args-file", metavar="PATH", help="all arguments as a JSON object in a file ('-' is standard input)")


@COMMANDS.add(
    "call", "call any tool the router can reach and print its reply", configure=_call_args,
    description="Call a tool through the router's `call`. NAME=text arguments are always text; NAME:=JSON gives\n"
                "numbers, true/false, lists and objects. --args and --args-file take a whole object, and NAME=value\n"
                "arguments are added on top.",
    epilog="examples:\n"
           "  routerctl call sandbox_list\n"
           "  routerctl call run_command command='ls -la' timeout_seconds:=30\n"
           "  routerctl call --server sandbox read_file path=/workspace/README.md max_lines:=20")
def call(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.call(a.tool, call_arguments(a.pairs, a.args, a.args_file, term), server=a.server)
