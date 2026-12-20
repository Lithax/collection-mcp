"""An upstream that forgets our MCP session (it restarted, or reaped an idle one) must not poison the pool.

Before the fix the pooled client kept saying it was connected, so every call failed with
`MCPError: Session not found` until the router restarted.

Run from the router directory:   python -m pytest tests/test_stale_session.py -q
Upstream is demo_upstream.py over streamable HTTP (fixtures come from test_proxy_behaviour.py).
"""
import asyncio
import sys
from pathlib import Path

import pytest

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))

from mcp.shared.exceptions import MCPError  # noqa: E402

import router  # noqa: E402
from test_proxy_behaviour import cfg, http_upstream  # noqa: E402,F401  (fixtures)


def run(coro):
    return asyncio.run(coro)


def test_a_lost_upstream_session_is_replaced_and_the_call_runs_again(http_upstream, cfg):
    cfg(demo={"url": http_upstream, "sessions": "shared"})
    seen = []

    async def fn(client, _cfg):
        seen.append(client)
        if len(seen) == 1:
            raise MCPError(-32600, "Session not found")
        return await client.list_tools()  # a real call: the replacement session works

    async def go():
        tools = await router.with_client("demo", fn, shared=True)
        assert tools
        assert len(seen) == 2 and seen[0] is not seen[1]
        # and later calls keep using the new session instead of the dead one
        await router.with_client("demo", fn, shared=True)
        assert seen[2] is seen[1]

    try:
        run(go())
    finally:
        run(router.pool.shutdown())


def test_a_session_that_keeps_getting_lost_gives_up_after_one_retry(http_upstream, cfg):
    cfg(demo={"url": http_upstream, "sessions": "shared"})
    calls = []

    async def fn(client, _cfg):
        calls.append(client)
        raise MCPError(-32600, "Session not found")

    async def go():
        with pytest.raises(MCPError):
            await router.with_client("demo", fn, shared=True)
        assert len(calls) == 2

    try:
        run(go())
    finally:
        run(router.pool.shutdown())


def test_other_errors_are_not_retried(http_upstream, cfg):
    cfg(demo={"url": http_upstream, "sessions": "shared"})
    calls = []

    async def fn(client, _cfg):
        calls.append(client)
        raise MCPError(-32602, "Invalid params")

    async def go():
        with pytest.raises(MCPError):
            await router.with_client("demo", fn, shared=True)
        assert len(calls) == 1

    try:
        run(go())
    finally:
        run(router.pool.shutdown())


def test_session_lost_looks_at_the_cause_chain_too():
    inner = MCPError(-32600, "Session not found")
    try:
        try:
            raise inner
        except MCPError as e:
            raise RuntimeError("wrapped") from e
    except RuntimeError as outer:
        assert router._session_lost(outer)
    assert router._session_lost(MCPError(404, "session NOT found"))
    assert not router._session_lost(MCPError(-32601, "Method not found"))
    assert not router._session_lost(ValueError("boom"))
