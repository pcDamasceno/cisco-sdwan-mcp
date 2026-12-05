"""
Tests for the agent skills the server ships (MCP Skills extension).

Skills are text the model will follow, so beyond "they are served" these
check that they only point at tools that exist.
"""

from __future__ import annotations

import re

from fastmcp import Client
from fastmcp.skills import SkillsClientExtension

from cisco_sdwan_mcp.mcp import mcp
from cisco_sdwan_mcp.resources.sdwan_skills import SKILLS_DIR

import cisco_sdwan_mcp.resources  # noqa: F401
import cisco_sdwan_mcp.tools  # noqa: F401
import cisco_sdwan_mcp.tools.config_group_write_tools  # noqa: F401
import cisco_sdwan_mcp.tools.config_tools  # noqa: F401
import cisco_sdwan_mcp.tools.device_action_tools  # noqa: F401

EXPECTED = {"sdwan-site-triage", "sdwan-change-workflow", "sdwan-tunnel-quality"}


async def test_skills_are_listed_through_the_extension():
    async with Client(mcp, extensions=[SkillsClientExtension()]) as client:
        listed = await client.list_skills_mcp()

    names = {s.frontmatter.root["name"] for s in listed.skills}
    assert EXPECTED <= names
    for skill in listed.skills:
        assert skill.frontmatter.root["description"]
        assert all(r.digest.startswith("sha256:") for r in skill.resources)


async def test_any_client_can_read_skill_files_as_resources():
    async with Client(mcp) as client:
        uris = {str(r.uri) for r in await client.list_resources()}
        body = await client.read_resource(
            "skill://sdwan-site-triage/references/control-connection-states.md")

    assert "skill://sdwan-site-triage/SKILL.md" in uris
    assert "skill://sdwan-change-workflow/checklist.md" in uris
    assert "CTORGNMMIS" in body[0].text


async def test_skills_only_reference_tools_that_exist():
    async with Client(mcp) as client:
        tools = {t.name for t in await client.list_tools()}

    referenced: set[str] = set()
    for path in SKILLS_DIR.rglob("*.md"):
        # Backticked calls like `get_bfd_sessions(device)` or bare `list_events`.
        referenced |= set(re.findall(r"`([a-z][a-z0-9_]+)\(", path.read_text()))
    assert referenced, "no tool references found — did the pattern break?"
    assert referenced <= tools, f"unknown tools: {sorted(referenced - tools)}"
