"""Administration through the router's admin API. Every command here needs a token issued with --use admin."""
from __future__ import annotations

import argparse

from ....controllers import Controllers, Result
from ....errors import UsageError
from ....models.admin import TOKEN_USES
from ..args import duration, list_choice, split_list, switch
from ..registry import Registry
from ..terminal import Terminal

COMMANDS = Registry()


def _disabled(a: argparse.Namespace) -> bool | None:
    return switch(a.disable, a.enable, "--disable", "--enable")


def _grants_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--grant", action="append", metavar="PATTERN",
                   help="a grant such as 'sandbox.*' or 'demo.add' (repeatable, or comma separated); replaces the current ones")
    p.add_argument("--no-grants", action="store_true", help="set the grants to an empty list")


def _disable_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--disable", action="store_true", help="switch it off without deleting it")
    p.add_argument("--enable", action="store_true", help="switch it back on")


# -- identities and connections ----------------------------------------------------------------------------
@COMMANDS.add("admin tree", "show identities, their connections and each one's tokens as a tree",
              description="Every identity with its connections and, under each connection, the tokens issued for it. A\n"
                          "connection that only signed in (the worker, the bridge or the sign-in named it: claude, chatgpt)\n"
                          "is listed too, marked 'not stored', with when it was last seen.")
def admin_tree(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.tree()


@COMMANDS.add("admin identities", "list identities with their connections")
def admin_identities(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.identities()


def _identity_set_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name")
    _grants_options(p)
    p.add_argument("--account", action="append", metavar="ACCOUNT",
                   help="a sign-in account that maps to this identity, for example github:alice (repeatable)")
    p.add_argument("--no-accounts", action="store_true", help="set the accounts to an empty list")
    _disable_options(p)


@COMMANDS.add("admin identity set", "create an identity or change one", configure=_identity_set_args,
              description="Create or update an identity. What you leave out keeps its current value.",
              epilog="example:\n  routerctl admin identity set alice --grant 'sandbox.*' --account github:alice")
def admin_identity_set(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.set_identity(
        a.name, grants=list_choice(a.grant, a.no_grants, "--grant", "--no-grants"),
        accounts=list_choice(a.account, a.no_accounts, "--account", "--no-accounts"), disabled=_disabled(a))


def _identity_rm_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name")


@COMMANDS.add("admin identity rm", "delete an identity", configure=_identity_rm_args)
def admin_identity_rm(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.remove_identity(a.name)


def _connection_set_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("identity", help="an existing identity")
    p.add_argument("name", help="the connection, for example claude or chatgpt")
    _grants_options(p)
    p.add_argument("--tool-profile", metavar="NAME", help="a router profile (what this connection sees; see: admin profiles)")
    p.add_argument("--no-tool-profile", action="store_true", help="remove the connection's router profile")
    _disable_options(p)


@COMMANDS.add("admin connection set", "create a connection of an identity or change one", configure=_connection_set_args,
              description="Create or update one connection. A connection can only narrow what its identity may do.",
              epilog="example:\n  routerctl admin connection set alice claude --tool-profile minimal")
def admin_connection_set(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    if a.tool_profile and a.no_tool_profile:
        raise UsageError("--tool-profile and --no-tool-profile contradict each other")
    return ctl.admin.set_connection(
        a.identity, a.name, grants=list_choice(a.grant, a.no_grants, "--grant", "--no-grants"),
        profile="" if a.no_tool_profile else a.tool_profile, disabled=_disabled(a))


# -- router profiles ---------------------------------------------------------------------------------------
@COMMANDS.add("admin profiles", "list router profiles (what a connection sees; never a grant)")
def admin_profiles(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.profiles()


def _aliases(values: list[str] | None, clear: bool) -> dict[str, str] | None:
    if clear and values:
        raise UsageError("--alias and --no-alias contradict each other")
    if clear:
        return {}
    if not values:
        return None
    out: dict[str, str] = {}
    for item in values:
        short, sep, target = item.partition("=")
        if not (sep and short.strip() and target.strip()):
            raise UsageError(f"not an alias: {item!r}", hint="write SHORT=server.tool")
        out[short.strip()] = target.strip()
    return out


def _profile_set_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("name")
    p.add_argument("--expose", action="append", metavar="PATTERN", help="tools listed natively (repeatable, or comma separated)")
    p.add_argument("--no-expose", action="store_true", help="list no tools natively")
    p.add_argument("--exposable", action="append", metavar="PATTERN", help="tools an agent may expose on demand (repeatable)")
    p.add_argument("--no-exposable", action="store_true", help="allow no on-demand exposure")
    p.add_argument("--alias", action="append", metavar="SHORT=server.tool", help="a short name for a tool (repeatable)")
    p.add_argument("--no-alias", action="store_true", help="remove all aliases")
    p.add_argument("--auto-expose", choices=("on", "off"), help="expose tools automatically when a client can be told")
    p.add_argument("--alias-expose", choices=("on", "off"), help="expose the aliases natively too")


@COMMANDS.add("admin profile set", "create a router profile or change one", configure=_profile_set_args,
              description="Create or update a router profile. What you leave out keeps its current value.")
def admin_profile_set(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    onoff = {"on": True, "off": False, None: None}
    return ctl.admin.set_profile(
        a.name, expose=list_choice(a.expose, a.no_expose, "--expose", "--no-expose"),
        exposable=list_choice(a.exposable, a.no_exposable, "--exposable", "--no-exposable"),
        alias=_aliases(a.alias, a.no_alias), auto_expose=onoff[a.auto_expose], alias_expose=onoff[a.alias_expose])


# -- tokens ------------------------------------------------------------------------------------------------
def _tokens_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--identity", metavar="NAME", help="only this identity's tokens")
    p.add_argument("--active", action="store_true", help="only tokens that are neither expired nor revoked")


@COMMANDS.add("admin tokens", "list issued tokens (the router keeps records, never the secrets)", configure=_tokens_args)
def admin_tokens(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.tokens(identity=a.identity, active_only=a.active)


def _issue_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("identity", help="an existing identity")
    p.add_argument("connection", help="the connection it is for, for example claude")
    p.add_argument("--ttl", dest="ttl_seconds", type=duration, metavar="DURATION",
                   help="how long it works, for example 30d (the router sets the default and the maximum)")
    p.add_argument("--use", default="mcp", choices=TOKEN_USES, help="what it may be used for (default: mcp)")
    p.add_argument("--grant", action="append", metavar="PATTERN",
                   help="narrow what this token may do (repeatable, or comma separated; default: all the identity may)")
    p.add_argument("--label", default="", metavar="TEXT", help="a note to recognise it by in `admin tokens`")


@COMMANDS.add(
    "admin token issue", "issue a token", configure=_issue_args,
    description="Issue a token. It is printed once, on standard output and nothing else, so it can be captured:\n"
                "the router keeps only a record. Details and warnings go to standard error.",
    epilog="examples:\n"
           "  routerctl admin token issue alice claude --ttl 30d --label laptop\n"
           "  routerctl admin token issue alice claude --use admin --ttl 1d > admin.token")
def admin_token_issue(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.issue_token(a.identity, a.connection, ttl_seconds=a.ttl_seconds, grants=split_list(a.grant) or None,
                                 use=a.use, label=a.label)


def _revoke_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("id", help="the token id (see: admin tokens)")


@COMMANDS.add("admin token revoke", "revoke a token", configure=_revoke_args)
def admin_token_revoke(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.revoke_token(a.id)


@COMMANDS.add("admin revocations", "list the ids of revoked tokens")
def admin_revocations(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.revocations()


# -- settings (token and sign-in lifetimes) -----------------------------------------------------------------
@COMMANDS.add(
    "admin settings", "show the router's token and sign-in lifetimes",
    description="The lifetimes an admin token may change: the longest and the default expiry of a token, and how long the\n"
                "router's own sign-in keeps an app connected. The table goes to standard output; what each means to\n"
                "standard error.")
def admin_settings(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.settings()


def _setting_set_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("pairs", nargs="+", metavar="KEY=VALUE",
                   help="a number in the setting's own unit, a duration such as 90d or 6h, or 'default' to reset it")


@COMMANDS.add(
    "admin setting set", "change one or more settings (all or nothing)", configure=_setting_set_args,
    description="Change settings on the router. max_ttl_days and default_ttl_days apply at once; the three oauth_*\n"
                "settings are read when the router starts, so it must be restarted for them. Tokens that already exist\n"
                "keep their expiry. See the keys with: routerctl admin settings",
    epilog="examples:\n"
           "  routerctl admin setting set max_ttl_days=90d default_ttl_days=14d\n"
           "  routerctl admin setting set oauth_access_ttl_seconds=6h oauth_grant_days=60d\n"
           "  routerctl admin setting set oauth_access_ttl_seconds=default")
def admin_setting_set(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    changes: dict[str, str] = {}
    for item in a.pairs:
        key, sep, value = item.partition("=")
        if not (sep and key.strip() and value.strip()):
            raise UsageError(f"not KEY=VALUE: {item!r}", hint="for example max_ttl_days=90d")
        changes[key.strip()] = value.strip()
    return ctl.admin.set_settings(changes)


# -- servers and keys --------------------------------------------------------------------------------------
def _catalog_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("server", nargs="?", help="only this server")
    p.add_argument("--load", action="store_true",
                   help="make the router read the tools of servers it has not read yet (it starts a stopped server)")


@COMMANDS.add("admin catalog", "list every server with the tools it offers", configure=_catalog_args,
              description="What the router's servers offer, with no grants applied (an admin token sees everything): the\n"
                          "list to choose grants, aliases and expose patterns from. A server the router has not read yet\n"
                          "shows no tools until you add --load.",
              epilog="example:\n  routerctl admin catalog sandbox --load")
def admin_catalog(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.catalog(load=a.load, server=a.server)


@COMMANDS.add("admin servers", "list the servers as servers.json configures them")
def admin_servers(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.servers()


def _manifest_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("server")


@COMMANDS.add("admin manifest", "show a server's manifest", configure=_manifest_args)
def admin_manifest(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.manifest(a.server)


@COMMANDS.add("admin public-key", "print the key that verifies the router's tokens (needs no token)")
def admin_public_key(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.admin.public_key()
