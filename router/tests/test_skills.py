"""Tests for the router's own skills: the shipped SKILL.md files are valid and lean, `read_skill` reads them and
nothing else, and (fastmcp >= 4.2.8) they are served over MCP: skills/list, skills/get and skill:// resources.

Run from the router directory:   python -m pytest tests -q
The router is driven in-memory; a subprocess is used only to start it with ROUTER_SKILLS=off.
"""
import asyncio
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

ROUTER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROUTER_DIR))

import router  # noqa: E402

SKILLS = ROUTER_DIR / "skills"
needs_provider = pytest.mark.skipif(
    router.SkillsDirectoryProvider is None, reason="serving skills over MCP needs fastmcp >= 4.2.8"
)


def run(coro):
    return asyncio.run(coro)


def skill_folders():
    return sorted(p.parent for p in SKILLS.glob("*/SKILL.md"))


def sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# The files themselves
# --------------------------------------------------------------------------
def test_the_router_skill_ships():
    assert "router" in [f.name for f in skill_folders()]


@pytest.mark.parametrize("folder", skill_folders(), ids=lambda f: f.name)
def test_a_skill_file_is_valid_and_lean(folder):
    text = (folder / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    header, sep, body = text[4:].partition("\n---\n")
    assert sep and body.strip(), "SKILL.md needs a header between two --- lines and a body"
    fields = dict(line.split(": ", 1) for line in header.splitlines())
    # read_skill() lists skills with a tiny header reader that only understands one-line `key: value`
    assert set(fields) == {"name", "description"}
    assert fields["name"] == folder.name and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fields["name"])
    assert 0 < len(fields["description"]) <= 400
    assert len(text.encode("utf-8")) <= 6000, "a skill this long is no longer lean: trim it or split it"


# --------------------------------------------------------------------------
# read_skill
# --------------------------------------------------------------------------
def test_read_skill_lists_and_reads():
    async def go():
        async with Client(router.mcp) as c:
            listing = (await c.call_tool("read_skill", {})).content[0].text
            assert listing.startswith("router: How to use the MCP router")
            text = (await c.call_tool("read_skill", {"name": "router"})).content[0].text
            assert text == (SKILLS / "router" / "SKILL.md").read_text(encoding="utf-8")

    run(go())


@pytest.mark.parametrize(
    "name", ["nope", "..", "../router", "router/../router", "router/SKILL.md", "/etc/passwd", "ROUTER", "ro uter"]
)
def test_read_skill_only_takes_a_skill_name(name):
    async def go():
        async with Client(router.mcp) as c:
            r = await c.call_tool("read_skill", {"name": name}, raise_on_error=False)
            assert r.is_error and "unknown skill" in r.content[0].text and "router" in r.content[0].text

    run(go())


def test_the_instructions_point_to_the_skill():
    assert "read_skill('router')" in router.mcp.instructions


def test_an_upstream_tool_named_read_skill_does_not_replace_ours():
    assert router._exposed_name("demo", {}, "read_skill", {}) == "demo_read_skill"


# --------------------------------------------------------------------------
# Served over MCP
# --------------------------------------------------------------------------
@needs_provider
def test_the_skill_is_served_over_mcp_and_its_bytes_are_stable():
    from fastmcp.skills.models import (
        GetSkillParams,
        GetSkillRequest,
        GetSkillResult,
        ListSkillsParams,
        ListSkillsRequest,
        ListSkillsResult,
    )

    path = SKILLS / "router" / "SKILL.md"
    uri = "skill://router/SKILL.md"

    async def go():
        async with Client(router.mcp) as c:
            session = c.session
            assert "io.modelcontextprotocol/skills" in (session.server_capabilities.extensions or {})

            listed = await session.send_request(ListSkillsRequest(params=ListSkillsParams()), ListSkillsResult)
            [entry] = [s for s in listed.skills if s.uri == uri]
            assert entry.frontmatter.root["name"] == "router"
            [main] = [r for r in entry.resources if r.uri == uri]
            assert main.digest == sha256(path) and main.size == path.stat().st_size

            got = await session.send_request(GetSkillRequest(params=GetSkillParams(uri=uri)), GetSkillResult)
            assert got.skill.resources[0].digest == main.digest

            # plain resource read, twice: the bytes are the file's, and they don't change between reads
            first = (await c.read_resource(uri))[0].text
            second = (await c.read_resource(uri))[0].text
            assert first == second == path.read_text(encoding="utf-8")

    run(go())


@needs_provider
def test_serve_skills_serves_a_folder():
    server = FastMCP("t")
    assert router.serve_skills(server, SKILLS) is True

    async def go():
        async with Client(server) as c:
            assert "skill://router/SKILL.md" in {str(r.uri) for r in await c.list_resources()}

    run(go())


@needs_provider
def test_a_broken_skill_does_not_stop_the_router(tmp_path):
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "SKILL.md").write_text("no header here\n")
    assert router.serve_skills(FastMCP("t"), tmp_path) is False


def test_an_older_fastmcp_runs_without_skills_over_mcp(monkeypatch):
    monkeypatch.setattr(router, "SkillsDirectoryProvider", None)
    assert router.serve_skills(FastMCP("t"), SKILLS) is False


def test_skills_off_removes_the_tool_the_resources_and_the_hint():
    code = (
        "import asyncio, sys\n"
        f"sys.path.insert(0, {str(ROUTER_DIR)!r})\n"
        "import router\n"
        "from fastmcp import Client\n"
        "async def go():\n"
        "    async with Client(router.mcp) as c:\n"
        "        print(sorted(t.name for t in await c.list_tools()))\n"
        "        print([str(r.uri) for r in await c.list_resources()])\n"
        "    print('read_skill' in router.mcp.instructions)\n"
        "asyncio.run(go())\n"
    )
    env = {**os.environ, "ROUTER_SKILLS": "off", "ROUTER_CALL_LOG": "off", "PYTHONDONTWRITEBYTECODE": "1"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    tools, resources, hint = out.stdout.strip().splitlines()[-3:]
    assert "read_skill" not in tools and "call_tool" in tools
    assert resources == "[]" and hint == "False"
