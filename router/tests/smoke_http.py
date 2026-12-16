"""End-to-end smoke test: start the real router over HTTP with an `expose` config and
check the forwarded tools are there right after startup (autostart -> sync path), and that the router
serves its own skill (read_skill, and over MCP when fastmcp can).

    python tests/smoke_http.py
"""
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from fastmcp import Client

ROUTER_DIR = Path(__file__).resolve().parent.parent
PORT = 18765


async def check_skills(c: Client) -> None:
    """The router serves its own guide: read_skill always, skills/list + skill:// resources with fastmcp >= 4.2.8.
    Failures leave through SystemExit so the retry loop in main() (which swallows Exception) can't hide them."""
    try:
        path = ROUTER_DIR / "skills" / "router" / "SKILL.md"
        guide = (await c.call_tool("read_skill", {"name": "router"})).content[0].text
        assert guide == path.read_text(encoding="utf-8"), "read_skill('router') is not the file"
        print("read_skill('router') ->", len(guide), "chars")
        try:
            from fastmcp.skills.provider import SkillsDirectoryProvider  # noqa: F401
        except ImportError:
            print("skills over MCP: skipped (fastmcp < 4.2.8)")
            return
        from fastmcp.skills.models import ListSkillsParams, ListSkillsRequest, ListSkillsResult

        assert "skill://router/SKILL.md" in {str(r.uri) for r in await c.list_resources()}
        assert (await c.read_resource("skill://router/SKILL.md"))[0].text == guide
        listed = await c.session.send_request(ListSkillsRequest(params=ListSkillsParams()), ListSkillsResult)
        entry = next(s for s in listed.skills if s.uri == "skill://router/SKILL.md")
        digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        assert entry.resources[0].digest == digest, "served digest differs from the file's"
        print("skills/list ->", entry.uri, entry.resources[0].digest[:19] + "...")
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"skills check failed: {e!r}") from None


async def main() -> None:
    with tempfile.TemporaryDirectory() as d:
        cfg = Path(d) / "servers.json"
        cfg.write_text(json.dumps({"mcpServers": {"demo": {
            "command": sys.executable,
            "args": [str(ROUTER_DIR / "demo_upstream.py")],
            "autostart": True,
            "expose": ["add", "shout"],
            "deny_tools": ["delete_*"],
        }}}))
        env = {**os.environ, "ROUTER_CONFIG": str(cfg), "ROUTER_HOST": "127.0.0.1", "ROUTER_PORT": str(PORT)}
        proc = subprocess.Popen([sys.executable, "router.py"], cwd=ROUTER_DIR, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            names: set[str] = set()
            for _ in range(60):
                await asyncio.sleep(0.5)
                try:
                    async with Client(f"http://127.0.0.1:{PORT}/mcp") as c:
                        names = {t.name for t in await c.list_tools()}
                        if {"add", "shout"} <= names:
                            res = await c.call_tool("add", {"a": 20, "b": 22})
                            print("tools:", sorted(names))
                            print("add(20,22) ->", res.content[0].text)
                            assert res.content[0].text.strip() == "42"
                            assert "delete_everything" not in names
                            await check_skills(c)
                            print("SMOKE OK")
                            return
                except Exception:  # server not up yet
                    continue
            raise SystemExit(f"forwarded tools never appeared; saw {sorted(names)}")
        finally:
            proc.terminate()
            try:
                err = proc.communicate(timeout=15)[1]
            except subprocess.TimeoutExpired:
                proc.kill()
                err = proc.communicate()[1]
            print("--- router stderr ---\n" + (err or "")[-1500:])


asyncio.run(main())
