"""
Tests for background tasks (MCP Tasks extension, SEP-2663).

Two things matter: the long-running tools give the same answer whether they
run as a task (2026-07-28 clients) or synchronously (everyone else), and no
configuration change can be approved from inside a task.

Skipped when fastmcp-tasks is not installed (it is the optional ``tasks``
extra).
"""

from __future__ import annotations

import asyncio
import json

import httpx
import mcp.types as mcp_types
import pytest
from fastmcp import Client, Context, FastMCP

fastmcp_tasks = pytest.importorskip("fastmcp_tasks")
from fastmcp_tasks import TasksExtension, call_tool_task  # noqa: E402

from cisco_sdwan_mcp import background  # noqa: E402
from cisco_sdwan_mcp.mcp import mcp  # noqa: E402
from cisco_sdwan_mcp.tools import config_tools  # noqa: E402
from cisco_sdwan_mcp.tools._approval import require_approval  # noqa: E402
from tests.sample_data import READ_ROUTES  # noqa: E402

import cisco_sdwan_mcp.tools  # noqa: F401, E402

STATUS_PATH = "/dataservice/device/action/status/task-xyz"


def _status(state: str, *devices: tuple[str, str]) -> dict:
    return {
        "summary": {"status": state, "total": len(devices)},
        "data": [{"host-name": name, "deviceID": name, "status": st,
                  "currentActivity": f"{name}: {st}"} for name, st in devices],
    }


def sequence(*payloads: dict):
    """A route that serves each payload once, then repeats the last."""
    remaining = list(payloads)

    def handler(_request: httpx.Request) -> httpx.Response:
        body = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return httpx.Response(200, json=body)

    return handler


JOB = (
    _status("in_progress", ("BR1-EDGE1", "In progress"), ("BR2-EDGE1", "Scheduled")),
    _status("in_progress", ("BR1-EDGE1", "Success"), ("BR2-EDGE1", "In progress")),
    _status("done", ("BR1-EDGE1", "Success"), ("BR2-EDGE1", "Failure")),
)


@pytest.fixture(autouse=True)
def instant_polling(monkeypatch):
    async def no_wait(_seconds: float) -> None:
        await asyncio.sleep(0)
    monkeypatch.setattr(config_tools, "_sleep", no_wait)


@pytest.fixture
def job(vmanage_factory):
    return vmanage_factory({**READ_ROUTES, STATUS_PATH: sequence(*JOB)})


def data(result):
    if getattr(result, "data", None) is not None:
        return result.data
    return json.loads(result.content[0].text)


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------
async def test_only_read_only_long_runners_are_task_capable():
    # 2026-07-28 removed Tool.execution: task support is negotiated through
    # the extension, not advertised per tool, so check the server's config.
    for name in ("wait_for_task", "sweep_fabric_health"):
        assert (await mcp.get_tool(name)).task_config.mode == "optional", name
    # Write tools must never be tasks: approval needs the live session.
    for name in ("attach_device_template", "activate_vsmart_policy"):
        assert not (await mcp.get_tool(name)).task_config.supports_tasks(), name


def test_tasks_follow_the_setting(monkeypatch):
    monkeypatch.setenv("SDWAN_TASKS", "false")
    assert background.task_config() is None
    monkeypatch.setenv("SDWAN_TASKS", "auto")
    assert background.task_config() is not None  # package installed here


def test_backend_url_is_logged_without_credentials(monkeypatch):
    monkeypatch.setenv("FASTMCP_DOCKET_URL", "redis://admin:s3cret@redis.internal:6379/0")
    assert background._redacted_backend() == "redis://redis.internal:6379"


# ---------------------------------------------------------------------------
# wait_for_task
# ---------------------------------------------------------------------------
async def test_wait_for_task_runs_as_a_task_with_progress(job):
    async with Client(mcp) as client:
        task = await call_tool_task(client, "wait_for_task", {"task_id": "task-xyz"})
        result = data(await task.result())

    assert result["done"] is True and result["timed_out"] is False
    assert result["succeeded"] == ["BR1-EDGE1"]
    assert result["failed"] == ["BR2-EDGE1"]
    assert result["polls"] == 3


async def test_wait_for_task_only_calls_success_a_success(vmanage_factory):
    # 60 devices: an offline one whose push vManage queued, and a failure
    # beyond the 50 rows the tool returns.
    rows = [(f"EDGE{i}", "Success") for i in range(60)]
    rows[3] = ("EDGE3", "Done - Scheduled")
    rows[55] = ("EDGE55", "Failure")
    vmanage_factory({**READ_ROUTES, STATUS_PATH: _status("done", *rows)})

    async with Client(mcp, mode="legacy") as client:
        result = data(await client.call_tool("wait_for_task", {"task_id": "task-xyz"}))

    assert result["failed"] == ["EDGE55"]
    assert result["not_applied"] == {"EDGE3": "Done - Scheduled"}
    assert "EDGE3" not in result["succeeded"] and len(result["succeeded"]) == 58
    assert len(result["devices"]) == 50


async def test_wait_for_task_gives_the_same_answer_synchronously(job):
    async with Client(mcp, mode="legacy") as client:  # no tasks on 2025-11-25
        result = data(await client.call_tool("wait_for_task", {"task_id": "task-xyz"}))

    assert result["done"] is True
    assert result["failed"] == ["BR2-EDGE1"]


async def test_wait_for_task_reports_progress_messages(job):
    messages: list[str] = []

    async def on_progress(progress, total, message):
        messages.append(message)

    async with Client(mcp, mode="legacy", progress_handler=on_progress) as client:
        await client.call_tool("wait_for_task", {"task_id": "task-xyz"})

    assert messages[0].startswith("0/2 devices finished")
    assert messages[-1].startswith("2/2 devices finished")


async def test_wait_for_task_stops_at_the_timeout(vmanage_factory):
    vmanage_factory({**READ_ROUTES, STATUS_PATH: sequence(JOB[0])})

    async with Client(mcp, mode="legacy") as client:
        result = data(await client.call_tool(
            "wait_for_task", {"task_id": "task-xyz", "timeout_minutes": 0}))

    assert result["done"] is False and result["timed_out"] is True
    assert "wait_for_task again" in result["note"]


# ---------------------------------------------------------------------------
# sweep_fabric_health
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("as_task", [True, False])
async def test_sweep_lists_unhealthy_edges(vmanage_factory, as_task):
    fake, _ = vmanage_factory(dict(READ_ROUTES))

    async with Client(mcp, mode="auto" if as_task else "legacy") as client:
        if as_task:
            task = await call_tool_task(client, "sweep_fabric_health", {})
            result = data(await task.result())
        else:
            result = data(await client.call_tool("sweep_fabric_health", {}))

    assert result["checked"] == 2  # the two vedges; VSMART1 excluded
    names = {d["device"]: d for d in result["unhealthy"]}
    # BR2-EDGE1 is unreachable in the sample data: reported, never polled.
    assert "not polled" in names["BR2-EDGE1"]["problems"][0]
    polled = {r.url.params.get("deviceId") for r in fake.requests
              if r.url.path == "/dataservice/device/system/status"}
    assert polled == {"10.0.0.11"}


async def test_sweep_honours_max_devices(vmanage_factory):
    vmanage_factory(dict(READ_ROUTES))

    async with Client(mcp, mode="legacy") as client:
        result = data(await client.call_tool("sweep_fabric_health", {"max_devices": 1}))

    assert result["checked"] == 1 and result["not_checked"] == 1


# ---------------------------------------------------------------------------
# Approval cannot happen inside a task
# ---------------------------------------------------------------------------
async def test_a_write_cannot_be_approved_from_inside_a_task():
    server = FastMCP("isolated")
    server.add_extension(TasksExtension())
    writes: list[str] = []

    @server.tool(task=True)
    async def risky(ctx: Context) -> dict:
        gate = await require_approval(ctx, "Deploy?", confirm=True)
        if isinstance(gate, mcp_types.InputRequiredResult):
            return {"asked": True}
        approved, reason = gate
        if approved:
            writes.append("pushed")
        return {"applied": approved, "reason": reason}

    async def would_approve(message, response_type, params, ctx):
        return {"value": True}

    async with Client(server, elicitation_handler=would_approve) as client:
        task = await call_tool_task(client, "risky", {})
        result = data(await task.result())

    # Neither the prompt nor confirm=True counts: nothing was written.
    assert result["applied"] is False
    assert "background task" in result["reason"]
    assert writes == []
