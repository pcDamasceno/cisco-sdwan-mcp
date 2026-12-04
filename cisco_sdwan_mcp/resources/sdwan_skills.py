"""
Agent Skills served by this server (MCP Skills extension, SEP-2640).

Each folder under ``cisco_sdwan_mcp/skills/`` holding a ``SKILL.md`` becomes a
skill. Every client can read its files as ``skill://<name>/<file>``
resources; clients that opt into the Skills extension also get
``skills/list`` / ``skills/get``, with a digest per file for caching.

Skills carry methodology (how an engineer triages a site, how a change is
made safely), loaded by the model only when it decides it needs them. The
prompts in ``prompts/`` stay for users who want to start a workflow by name.

The skills folder deliberately holds no Python, so no ``__pycache__`` ever
lands in it. The provider validates every ``SKILL.md`` at startup: a bad
skill stops the server instead of silently disappearing.

Set ``SDWAN_SKILLS=false`` to serve none.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastmcp.skills.provider import SkillsDirectoryProvider

from cisco_sdwan_mcp.mcp import mcp

logger = logging.getLogger(__name__)

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"


def skills_enabled() -> bool:
    return os.getenv("SDWAN_SKILLS", "true").strip().lower() not in ("0", "false", "no", "off")


if skills_enabled() and SKILLS_DIR.is_dir():
    provider = SkillsDirectoryProvider(SKILLS_DIR)
    mcp.add_provider(provider)
    logger.info("Serving agent skills from %s", SKILLS_DIR)
