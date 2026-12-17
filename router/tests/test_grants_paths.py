"""Grants are checked on EVERY path that reaches an upstream, and a tool's own `handle` argument is left alone.

Run from the router directory:   python -m pytest tests/test_grants_paths.py -q
The router is driven in-memory with auth required; the caller is switched with _as_principal.
"""
import asyncio
import json
import sys
from pathlib import Path

from fastmcp import Client

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))

import router  # noqa: E402
from test_router_v3 import _as_principal, isolated_router  # noqa: E402,F401  (fixture + helper)

DEMO = {"command": sys.executable, "args": [str(ROUTER_DIR / "demo_upstream.py")]}


def run(coro):
    return asyncio.run(coro)


def names(tools):
    return {t.name for t in tools}


def text(result):
    return result.content[0].text


def test_every_path_to_an_upstream_checks_the_callers_grants(isolated_router, monkeypatch):
    iso = isolated_router
    store = iso["store"]
    iso["set_auth"]("required")
    iso["set_servers"](demo=DEMO)
    store.set_profile("wide", expose=["demo.shout"], exposable=["demo.*"])
    store.set_identity("alice", grants=["demo.add"])
    store.set_connection("alice", "c1")
    store.set_identity("bob", grants=["demo.*", "-demo.delete_everything"])
    store.set_connection("bob", "c1", profile="wide")
    alice, bob = store.principal("alice", "c1"), store.principal("bob", "c1")

    async def go():
        async with Client(router.mcp) as c:
            # bob advertises `shout`: the direct tool now exists on the router for everybody's session
            _as_principal(monkeypatch, bob)
            assert "shout" in names(await c.list_tools())
            assert text(await c.call_tool("shout", {"text": "hi"})) == "HI"
            assert (await c.call_tool("call", {"tool": "demo.delete_everything"}, raise_on_error=False)).is_error

            # alice may call demo.add and nothing else on demo, whichever way she asks
            _as_principal(monkeypatch, alice)
            assert "shout" not in names(await c.list_tools())
            assert "5" in text(await c.call_tool("call", {"tool": "demo.add", "arguments": {"a": 2, "b": 3}}))
            assert "2" in text(await c.call_tool("call_tool", {"server": "demo", "tool": "add", "arguments": {"a": 1, "b": 1}}))
            denied = [
                ("call", {"tool": "demo.shout", "arguments": {"text": "x"}}),
                ("call", {"tool": "shout", "arguments": {"text": "x"}}),
                ("call_tool", {"server": "demo", "tool": "shout", "arguments": {"text": "x"}}),
                ("describe_tool", {"server": "demo", "tool": "shout"}),
                ("describe", {"server": "demo", "tool": "shout"}),
                ("shout", {"text": "x"}),  # bob's direct tool, called by name from alice's session
            ]
            for name, args in denied:
                res = await c.call_tool(name, args, raise_on_error=False)
                assert res.is_error, f"{name} {args} must be refused for alice"
            listed = (await c.call_tool("list_tools", {"server": "demo"})).data
            assert [t["name"] for t in listed] == ["add"]
            await c.call_tool("expose", {"server": "demo", "tools": ["shout"]}, raise_on_error=False)
            assert "shout" not in names(await c.list_tools())

            # a connection that sees nothing gets nothing, and a disabled identity is no caller at all
            store.set_identity("alice", disabled=True)
            assert store.principal("alice", "c1") is None

    run(go())


def test_an_upstream_tool_with_its_own_handle_argument_keeps_it(isolated_router, monkeypatch, tmp_path):
    iso = isolated_router
    store = iso["store"]
    iso["set_auth"]("required")
    script = tmp_path / "social.py"
    script.write_text(
        "from fastmcp import FastMCP\n"
        "m = FastMCP('social')\n"
        "@m.tool\n"
        "def lookup(handle: str) -> str:\n"
        "    return 'user:' + handle\n"
        "m.run()\n"
    )
    iso["set_servers"](social={"command": sys.executable, "args": [str(script)]})
    store.set_profile("p", expose=["social.lookup"], exposable=["social.*"])
    store.set_identity("alice", grants=["social.*"])
    store.set_connection("alice", "c1", profile="p")
    _as_principal(monkeypatch, store.principal("alice", "c1"))

    async def go():
        async with Client(router.mcp) as c:
            assert "lookup" in names(await c.list_tools())
            assert text(await c.call_tool("lookup", {"handle": "@bob"})) == "user:@bob"
            assert "user:@bob" in text(await c.call_tool("call", {"tool": "social.lookup", "arguments": {"handle": "@bob"}}))

    run(go())
