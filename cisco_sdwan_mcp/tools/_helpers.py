"""
Shared plumbing for the SD-WAN tools.

Two concerns live here so the tool modules stay declarative:

- :func:`sdwan_tool` registers a coroutine with FastMCP and converts SD-WAN
  failures into a structured ``{"error": ..., "message": ...}`` result. A
  wrong password or an unreachable controller is information the model should
  read and relay, not an exception that aborts the tool call.
- :func:`resolve_device_id` turns whatever identifier the user typed into the
  system IP that vManage's real-time endpoints require. When nothing matches
  exactly, it asks the user to pick from the closest devices
  (``_device_picker.py``) instead of failing.
"""

from __future__ import annotations

import functools
import logging
from typing import Any, Awaitable, Callable, Sequence

from cisco_sdwan_mcp import background
from cisco_sdwan_mcp.mcp import mcp
from cisco_sdwan_mcp.sdwan.client import get_client
from cisco_sdwan_mcp.sdwan.errors import SDWANError
from cisco_sdwan_mcp.sdwan.formatting import build_query, match_device
from cisco_sdwan_mcp.tools._approval import NeedsInput
from cisco_sdwan_mcp.tools._device_picker import pick_device

logger = logging.getLogger(__name__)

DEVICE_PATH = "/dataservice/device"


def sdwan_tool(fn: Callable[..., Awaitable[Any]] | None = None, *, task: bool = False):
    """Register ``fn`` as an MCP tool with SD-WAN error handling.

    ``@sdwan_tool`` for an ordinary tool; ``@sdwan_tool(task=True)`` for one
    that may run as a background task when tasks are enabled
    (``background.py``). Task-capable tools must not need approval: a task
    worker cannot prompt.
    """

    def register(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except NeedsInput as ask:
                # MCP 2026-07-28: asking the user is this leg's result; the
                # client re-sends the call with the answer (_approval.py, _device_picker.py).
                return ask.result
            except SDWANError as exc:
                logger.warning("%s failed: %s", fn.__name__, exc)
                return {"error": type(exc).__name__, "message": str(exc)}

        if task:
            config = background.task_config()
            if config is not None:
                return mcp.tool(wrapper, task=config)
        return mcp.tool(wrapper)

    return register(fn) if fn is not None else register


async def resolve_device_record(device: str,
                                records: list[dict] | None = None) -> dict:
    """Find the device record for a hostname, system IP or chassis number.

    An exact (case-insensitive) match wins. Otherwise the user is asked to
    pick from the closest devices; with no plausible candidate, or a client
    that cannot prompt, this raises :class:`DeviceNotFound` listing them.
    """
    if records is None:
        client = await get_client()
        records = await client.get_data(DEVICE_PATH)

    for record in records:
        if match_device(record, device):
            return record
    return await pick_device(device, records)


async def resolve_device_id(device: str) -> str:
    """Resolve a hostname, system IP or chassis number to a system IP.

    vManage's real-time endpoints key on ``deviceId``, which is the device's
    system IP. Users overwhelmingly refer to devices by hostname, so every
    device-scoped tool routes through here first.
    """
    record = await resolve_device_record(device)
    system_ip = record.get("system-ip") or record.get("deviceId")
    if not system_ip:
        raise SDWANError(f"vManage reports no system IP for {device!r}.")
    return str(system_ip)


async def fetch_window(path: str, *, hours: float, size: int,
                       rules: Sequence[dict] = ()) -> tuple[list[dict], int]:
    """The newest ``size`` records of a look-back window, and the window's real total.

    For the alarm, event and statistics endpoints. vManage cuts the list at
    ``size`` without saying how many it left out; only the paged endpoint
    reports ``totalCount`` (and it lists oldest first, so it cannot replace
    this call). A full list therefore costs one more request, for one row.
    """
    client = await get_client()
    records = await client.get_data(
        path, {"query": build_query(hours=hours, rules=rules, size=size)}
    )
    total = len(records)
    if total >= size:
        total = max(total, await window_total(
            client, path, build_query(hours=hours, rules=rules)))
    return records, total


async def window_total(client, path: str, query: str) -> int:
    """How many records match ``query``; costs one row of the paged endpoint."""
    page = await client.get(f"{path}/page", {"query": query, "count": 1})
    info = page.get("pageInfo") if isinstance(page, dict) else None
    return int((info or {}).get("totalCount") or 0)
