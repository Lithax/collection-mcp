"""The upstream pool key is (server, identity, connection, chat scope): who gets which upstream session.

Run from the router directory:   python -m pytest tests/test_pool_key.py -q
Upstream is demo_upstream.py over streamable HTTP (fixtures come from test_proxy_behaviour.py).
"""
import asyncio
import sys
from pathlib import Path

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))

import router  # noqa: E402
from test_proxy_behaviour import cfg, http_upstream  # noqa: E402,F401  (fixtures)


def run(coro):
    return asyncio.run(coro)


async def _get(server, chat="chat-1", identity="alice", connection="claude-work"):
    entry, _ = await router.pool.get(server, chat, None, identity=identity, connection=connection)
    return entry


def test_callers_never_share_an_upstream_session(http_upstream, cfg):
    cfg(demo={"url": http_upstream})

    async def go():
        a = await _get("demo")
        assert await _get("demo") is a  # the same caller keeps its session
        assert await _get("demo", identity="bob") is not a  # another identity
        assert await _get("demo", connection="chatgpt") is not a  # same identity, another connection
        assert await _get("demo", chat="chat-2") is not a  # same connection, another chat
        # the key is a tuple, so values that look alike once joined with a separator stay apart
        x = await _get("demo", identity="a", connection="b|c")
        y = await _get("demo", identity="a|b", connection="c")
        z = await _get("demo", identity="a", connection="b", chat="c")
        w = await _get("demo", identity="a", connection="b/c", chat=None)
        assert len({id(e) for e in (x, y, z, w)}) == 4

    try:
        run(go())
    finally:
        run(router.pool.shutdown())


def test_a_shared_server_has_one_session_for_everybody(http_upstream, cfg):
    cfg(demo={"url": http_upstream, "sessions": "shared"})

    async def go():
        a = await _get("demo")
        for who in (dict(identity="bob"), dict(connection="chatgpt"), dict(chat="chat-2")):
            assert await _get("demo", **who) is a

    try:
        run(go())
    finally:
        run(router.pool.shutdown())


def test_dropping_one_callers_session_leaves_the_others(http_upstream, cfg):
    cfg(demo={"url": http_upstream})

    async def go():
        a, b = await _get("demo"), await _get("demo", identity="bob")
        assert await router.pool.drop("demo", a.scope)
        assert not any(k[1] == "alice" for k in router.pool._clients)
        assert await _get("demo", identity="bob") is b  # untouched, still connected
        assert await _get("demo") is not a  # alice gets a fresh one

    try:
        run(go())
    finally:
        run(router.pool.shutdown())
