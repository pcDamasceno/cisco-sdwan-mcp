"""
Background tasks (MCP Tasks extension, SEP-2663) — optional.

A task-capable tool answers ``tools/call`` with a task handle instead of
blocking; the client polls ``tasks/get`` and sees progress messages until the
result is ready. That suits work measured in minutes: following a vManage
deployment job, sweeping every device in the fabric.

Enabled by ``SDWAN_TASKS``:

- ``auto`` (default) — on when the ``fastmcp-tasks`` package is installed
  (``pip install 'cisco-sdwan-mcp[tasks]'``), off otherwise.
- ``true`` — on; startup fails if the package is missing.
- ``false`` — off.

When off, the same tools still exist and run synchronously, so nothing
depends on tasks being available. Only clients on MCP 2026-07-28 that
declare the tasks capability get the background behaviour; everyone else
gets the synchronous call.

Backend: in-memory by default, which is right for one process. With more
than one replica, point every replica at the same Redis/Valkey with
``FASTMCP_DOCKET_URL=redis://host:6379/0``; otherwise a ``tasks/get`` that
lands on another replica will not find the task.

**Approval never runs inside a task.** A task worker has no live session, so
it cannot tell whether the client can show a prompt. Write tools therefore
stay synchronous (approve, then submit) and hand the long wait to
``wait_for_task``, which is read-only.
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta

from fastmcp.utilities.tasks import TaskConfig

logger = logging.getLogger(__name__)

POLL_INTERVAL = timedelta(seconds=3)


def _setting() -> str:
    return os.getenv("SDWAN_TASKS", "auto").strip().lower()


def _package_available() -> bool:
    try:
        import fastmcp_tasks  # noqa: F401
    except ImportError:
        return False
    return True


def tasks_enabled() -> bool:
    setting = _setting()
    if setting in ("0", "false", "no", "off"):
        return False
    if setting in ("1", "true", "yes", "on"):
        if not _package_available():
            raise RuntimeError(
                "SDWAN_TASKS=true but fastmcp-tasks is not installed. "
                "Install it with: pip install 'cisco-sdwan-mcp[tasks]'"
            )
        return True
    return _package_available()


def task_config() -> TaskConfig | None:
    """The ``task=`` value for a task-capable tool, or None when tasks are off."""
    if not tasks_enabled():
        return None
    return TaskConfig(mode="optional", poll_interval=POLL_INTERVAL)


def register(server) -> bool:
    """Add the tasks extension to ``server`` when enabled. Returns whether it did."""
    if not tasks_enabled():
        logger.info("Background tasks: off (install cisco-sdwan-mcp[tasks] to enable)")
        return False
    from fastmcp_tasks import TasksExtension

    server.add_extension(TasksExtension())
    logger.info("Background tasks: on (backend %s)", _redacted_backend())
    return True


def _redacted_backend() -> str:
    """The backend URL without credentials — redis://user:pass@host must not hit logs."""
    url = os.getenv("FASTMCP_DOCKET_URL", "memory://")
    scheme, sep, rest = url.partition("://")
    if not sep:
        return "(unparsed URL)"
    host = rest.rpartition("@")[2].split("/", 1)[0]
    return f"{scheme}://{host}"
