"""`python router.py auth ...`: manage identities, connections, profiles and tokens (the store in rauth.py).

This and the admin API are the only ways to change who may do what: agents get no tool for it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time

import rauth


def parse_ttl(text: str) -> int:
    m = re.fullmatch(r"(\d+)\s*([smhdw]?)", text.strip().lower())
    if not m:
        raise rauth.AuthError(f"invalid duration {text!r}: use e.g. 90s, 30m, 12h, 30d, 8w")
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[m.group(2)]


def _when(ts: int | None) -> str:
    return time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(ts)) if ts else "-"


def parse_setting(key: str, text: str) -> int | None:
    """A value typed for `auth settings set`: 'default' resets; a bare number is in the setting's own unit; 90d, 12h work too."""
    spec = next((s for s in rauth.EDITABLE if s.key == key), None)
    if spec is None:
        raise rauth.AuthError(f"unknown setting '{key}'; the editable ones are: {', '.join(rauth.EDITABLE_KEYS)}")
    text = text.strip().lower()
    if text in ("default", "reset", "none"):
        return None
    if text.isdigit():
        return int(text)
    seconds = parse_ttl(text)
    if spec.unit == "days":
        if seconds % 86400:
            raise rauth.AuthError(f"{key} is in whole days: use a number of days or something like 90d")
        return seconds // 86400
    return seconds


def _show_settings(store: rauth.AuthStore) -> None:
    for s in store.settings_view():
        value = "default" if not s["explicit"] else str(s["value"])
        effective = "the library's own" if s["value"] is None else f"{s['value']} {s['unit']}"
        restart = "  (needs a router restart)" if s["restart"] else ""
        print(f"{s['key']} = {value}  [{effective}; {s['minimum']} to {s['maximum']} {s['unit']}]{restart}")
        print(f"    {s['about']}")


def _set_settings(args: argparse.Namespace, store: rauth.AuthStore) -> None:
    changes: dict[str, int | None] = {}
    for pair in args.pairs:
        key, sep, text = pair.partition("=")
        if not (sep and key.strip() and text.strip()):
            raise rauth.AuthError(f"not KEY=VALUE: {pair!r}")
        changes[key.strip()] = parse_setting(key.strip(), text)
    restart = store.set_settings(changes)
    _show_settings(store)
    if restart:
        print(f"note: {', '.join(restart)} is read at start-up: restart the router for it to apply", file=sys.stderr)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="router.py auth", description="identities, tokens and grants of the router")
    area = ap.add_subparsers(dest="area", required=True)

    ident = area.add_parser("identity").add_subparsers(dest="cmd", required=True)
    ident.add_parser("list")
    for cmd in ("add", "set"):
        p = ident.add_parser(cmd)
        p.add_argument("name")
        p.add_argument("--grant", action="append", help="server.tool glob, '-' denies; repeatable")
        p.add_argument("--account", action="append", help="sign-in account, e.g. github:12345; repeatable")
    for cmd in ("remove", "disable", "enable"):
        ident.add_parser(cmd).add_argument("name")

    conn = area.add_parser("connection").add_subparsers(dest="cmd", required=True)
    p = conn.add_parser("set", help="create or change one app of an identity")
    p.add_argument("identity")
    p.add_argument("name")
    p.add_argument("--grant", action="append", help="narrows the identity's grants; repeatable")
    p.add_argument("--profile")
    p.add_argument("--disable", action="store_true")
    p.add_argument("--enable", action="store_true")

    prof = area.add_parser("profile").add_subparsers(dest="cmd", required=True)
    prof.add_parser("list")
    p = prof.add_parser("set")
    p.add_argument("name")
    p.add_argument("--expose", action="append", help="server.tool glob listed for the connection; repeatable")
    p.add_argument("--exposable", action="append", help="server.tool glob the agent may forward; repeatable")
    p.add_argument("--alias", action="append", metavar="SHORT=server.tool")
    p.add_argument("--auto-expose", choices=("on", "off"))
    p.add_argument("--alias-expose", choices=("on", "off"))

    st = area.add_parser("settings", help="token and sign-in lifetimes").add_subparsers(dest="cmd", required=True)
    st.add_parser("show", help="the editable settings and their values")
    p = st.add_parser("set", help="change settings: KEY=VALUE ... (a number, a duration such as 90d, or 'default')")
    p.add_argument("pairs", nargs="+", metavar="KEY=VALUE")

    tok = area.add_parser("token").add_subparsers(dest="cmd", required=True)
    tok.add_parser("list")
    p = tok.add_parser("issue", help="print a new token (shown once)")
    p.add_argument("identity")
    p.add_argument("connection")
    p.add_argument("--ttl", default=None, help="e.g. 12h, 30d, 8w (default: the default_ttl_days setting)")
    p.add_argument("--grant", action="append", help="narrows further; repeatable")
    p.add_argument("--use", choices=rauth.USES, default="mcp")
    p.add_argument("--label", default="")
    tok.add_parser("revoke").add_argument("id")

    area.add_parser("public-key", help="what upstream servers need to verify the router's assertions")
    return ap


def main(argv: list[str], store: rauth.AuthStore | None = None) -> int:
    args = parser().parse_args(argv)
    store = store or rauth.AuthStore()
    try:
        return _run(args, store)
    except rauth.AuthError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace, store: rauth.AuthStore) -> int:
    if args.area == "public-key":
        print(store.public_key(), end="")
    elif args.area == "identity":
        if args.cmd == "list":
            for name, item in sorted(store.data()["identities"].items()):
                state = " (disabled)" if item.get("disabled") else ""
                print(f"{name}{state}  grants={item.get('grants', [])}  accounts={item.get('accounts', [])}")
                for conn, c in sorted(item.get("connections", {}).items()):
                    print(f"  {conn}  {json.dumps(c, sort_keys=True)}")
        elif args.cmd == "add":
            if args.name in store.data()["identities"]:
                raise rauth.AuthError(f"identity '{args.name}' exists; use `identity set`")
            store.set_identity(args.name, grants=args.grant or [], accounts=args.account or [])
            if not args.grant:
                print("note: no --grant given, so this identity can call nothing yet")
        elif args.cmd == "set":
            if args.name not in store.data()["identities"]:
                raise rauth.AuthError(f"unknown identity '{args.name}'")
            store.set_identity(args.name, grants=args.grant, accounts=args.account)
        elif args.cmd == "remove":
            store.remove_identity(args.name)
        else:
            if args.name not in store.data()["identities"]:
                raise rauth.AuthError(f"unknown identity '{args.name}'")
            store.set_identity(args.name, disabled=args.cmd == "disable")
    elif args.area == "connection":
        disabled = True if args.disable else False if args.enable else None
        store.set_connection(args.identity, args.name, grants=args.grant, profile=args.profile, disabled=disabled)
    elif args.area == "profile":
        if args.cmd == "list":
            print(json.dumps(store.data()["profiles"], indent=2, sort_keys=True))
        else:
            alias = None
            if args.alias:
                alias = dict(a.partition("=")[::2] for a in args.alias)
            auto = None if args.auto_expose is None else args.auto_expose == "on"
            alias_exp = None if args.alias_expose is None else args.alias_expose == "on"
            store.set_profile(
                args.name, expose=args.expose, exposable=args.exposable, alias=alias, auto_expose=auto, alias_expose=alias_exp
            )
    elif args.area == "settings":
        if args.cmd == "show":
            _show_settings(store)
        else:
            _set_settings(args, store)
    elif args.cmd == "list":
        for t in store.tokens():
            state = "revoked" if t.get("revoked") else "expired" if t["expires"] <= time.time() else "active"
            print(
                f"{t['id']}  {state:7}  {t['identity']}/{t['connection']}  use={t['use']}  expires={_when(t['expires'])}"
                f"  last_used={_when(t['last_used'])}  grants={t.get('grants') or 'all of the identity'}  {t.get('label', '')}"
            )
    elif args.cmd == "issue":
        ask = {} if args.ttl is None else {"ttl": parse_ttl(args.ttl)}  # no --ttl: the default_ttl_days setting
        token, record = store.issue(
            args.identity,
            args.connection,
            grants=args.grant,
            use=args.use,
            label=args.label,
            **ask,
        )
        print(token)
        print(f"id {record['id']}, expires {_when(record['expires'])}; this is the only time the token is shown",
              file=sys.stderr)
    else:
        store.revoke(args.id)
    return 0
