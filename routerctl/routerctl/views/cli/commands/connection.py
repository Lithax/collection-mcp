"""Connecting: which router, which token, and who answers."""
from __future__ import annotations

import argparse

from ....controllers import Controllers, Result
from ..registry import Registry
from ..terminal import Terminal

COMMANDS = Registry()


@COMMANDS.add("status", "check the connection: who answers, which servers this token reaches, whether it may administer")
def status(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.status()


@COMMANDS.add("config", "show the settings in effect and the saved profiles (needs no network)")
def config(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.config.show()


def _login_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--name", metavar="PROFILE", help="the profile to save (default: the one in use)")
    p.add_argument("--default", dest="make_default", action="store_true", help="make it the default profile")
    p.add_argument("--admin", action="store_true",
                   help="the token is for administration (issued with --use admin): check it against the admin API")
    p.add_argument("--no-verify", action="store_true", help="save without asking the router to accept the token first")


@COMMANDS.add(
    "login", "save a router URL and token as a profile", configure=_login_args,
    description="Save a profile. The router is asked to accept the token first, and nothing is saved when it refuses.\n"
                "The token is never a flag (it would land in shell history): type or paste it when asked, pipe it in,\n"
                "or point at a file with --token-file, which saves only the path.\n"
                "A token has one use. An admin token (issued with --use admin) works for the admin commands only, and\n"
                "the router refuses it on its MCP endpoint: save it with --admin, as a profile of its own, and use it\n"
                "with --profile. Without --admin an admin token is recognised and reported, not saved.",
    epilog="examples:\n"
           "  routerctl login --url http://172.17.0.1:10443\n"
           "  routerctl login --name admin --admin --token-file ~/.router-admin-token\n"
           "  routerctl --profile admin admin tokens\n"
           "  cat my-token.txt | routerctl login --default")
def login(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    token = None if a.token_file else term.read_secret("Token (input is hidden): ")
    return ctl.config.login(a.name or ctl.settings.profile, token=token, token_file=a.token_file,
                            make_default=a.make_default, verify=not a.no_verify, admin=a.admin)


def _logout_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", nargs="?", help="the profile to forget (default: the one in use)")


@COMMANDS.add("logout", "forget a saved profile (the token itself stays valid until it expires)", configure=_logout_args)
def logout(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.config.logout(a.name)


def _use_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", help="a saved profile")


@COMMANDS.add("use", "make a saved profile the default", configure=_use_args)
def use(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.config.use(a.name)


@COMMANDS.add(
    "handle open", "mint a chat handle: it keeps defaults and shell sessions apart from other chats",
    description="Print a new chat handle. Hand it to later commands with --handle or $ROUTERCTL_HANDLE.",
    epilog="example:\n  export ROUTERCTL_HANDLE=$(routerctl handle open)")
def handle_open(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.router.open_handle()
