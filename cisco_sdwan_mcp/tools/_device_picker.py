"""
Ask the user which device they meant when an identifier matches nothing.

Users type "br1-edge" or "branch1" and vManage knows "BR1-EDGE1". Instead of
failing with a list the model has to relay and the user has to retype, the
tool asks the user to pick from the closest matches and then carries on with
the same call.

It never guesses: even a single close match is offered, not silently used, so
a read never lands on a device the user did not mean.

Protocol eras work the same way as the write approval (see ``_approval.py``):

- **2026-07-28**: :func:`pick_device` raises :class:`NeedsInput`, carrying an
  ``InputRequiredResult``. ``@sdwan_tool`` returns it. The client asks, then
  re-sends the same call with the choice in ``input_responses``, and the
  resolver finds it there.
- **2025-11-25 and earlier**: imperative ``ctx.elicit()``.
- **Client cannot prompt**: :class:`DeviceNotFound` with the candidates, as
  before, so the model can suggest a correction.

The ``request_state`` carries the identifier the user typed (sealed by
FastMCP), so an answer only applies to the lookup it was asked for. The chosen
value is re-checked against the candidates computed on the retry.
"""

from __future__ import annotations

import difflib
import logging

import mcp.types as mcp_types
from fastmcp import Context
from fastmcp.server.dependencies import get_context
from fastmcp.server.elicitation import (
    AcceptedElicitation,
    handle_elicit_accept,
    parse_elicit_response_type,
)

from cisco_sdwan_mcp.sdwan.errors import DeviceNotFound
from cisco_sdwan_mcp.tools._approval import client_can_elicit, is_modern

logger = logging.getLogger(__name__)

PICK_KEY = "sdwan_pick_device"
_STATE_PREFIX = "pick-device:"
MAX_CANDIDATES = 10
_MIN_SIMILARITY = 0.6


class NeedsInput(Exception):
    """Unwinds a tool so ``@sdwan_tool`` can return an ``InputRequiredResult``."""

    def __init__(self, result: mcp_types.InputRequiredResult) -> None:
        self.result = result
        super().__init__("client input required")


def _system_ip(record: dict) -> str:
    return str(record.get("system-ip") or record.get("deviceId") or "")


def device_candidates(records: list[dict], needle: str,
                      limit: int = MAX_CANDIDATES) -> list[dict]:
    """Devices whose hostname or system IP plausibly matches ``needle``."""
    n = needle.strip().lower()
    if not n:
        return []
    scored: list[tuple[float, dict]] = []
    for record in records:
        name = str(record.get("host-name") or "").lower()
        ip = _system_ip(record)
        if not ip:
            continue
        if name and (n in name or name in n):
            score = 1.0 + len(n) / max(len(name), 1)   # substring beats fuzzy
        elif ip.startswith(n):
            score = 1.0
        elif name:
            score = difflib.SequenceMatcher(None, n, name).ratio()
        else:
            score = 0.0
        if score >= _MIN_SIMILARITY:
            scored.append((score, record))
    scored.sort(key=lambda item: (-item[0], str(item[1].get("host-name"))))
    return [record for _, record in scored[:limit]]


def _label(record: dict) -> str:
    parts = [_system_ip(record)]
    if record.get("site-id"):
        parts.append(f"site {record['site-id']}")
    if record.get("device-type"):
        parts.append(str(record["device-type"]))
    if record.get("reachability"):
        parts.append(str(record["reachability"]))
    return f"{record.get('host-name') or '?'} ({', '.join(parts)})"


def _not_found(needle: str, records: list[dict], candidates: list[dict],
               why: str = "") -> DeviceNotFound:
    known = sorted(str(r.get("host-name")) for r in records if r.get("host-name"))
    if candidates:
        hint = "Did you mean: " + ", ".join(
            str(c.get("host-name") or _system_ip(c)) for c in candidates
        )
    else:
        hint = "Known devices: " + (", ".join(known[:10]) or "none reported by vManage")
        if len(known) > 10:
            hint += " …"
    return DeviceNotFound(f"No device matches {needle!r}. {why}{hint}", known[:25])


def _current_context() -> Context | None:
    try:
        return get_context()
    except RuntimeError:  # called outside a tool request (e.g. unit code)
        return None


async def pick_device(needle: str, records: list[dict]) -> dict:
    """Return the record the user picks for ``needle``; see the module docstring.

    Call only after an exact match failed. Raises :class:`NeedsInput` (modern
    clients, first leg) or :class:`DeviceNotFound`.
    """
    candidates = device_candidates(records, needle)
    ctx = _current_context()
    if not candidates or ctx is None or not client_can_elicit(ctx):
        raise _not_found(needle, records, candidates)

    by_ip = {_system_ip(c): c for c in candidates}
    options = {ip: {"title": _label(c)} for ip, c in by_ip.items()}
    config = parse_elicit_response_type(options, response_title="Device")
    message = (
        f"No device is named {needle!r}. Which one did you mean?"
        if len(candidates) > 1
        else f"No device is named {needle!r}. Did you mean this one?"
    )

    if is_modern(ctx):
        state = _STATE_PREFIX + needle.strip().lower()
        answer = (ctx.input_responses or {}).get(PICK_KEY)
        if answer is None or ctx.request_state != state:
            raise NeedsInput(mcp_types.InputRequiredResult(
                input_requests={PICK_KEY: mcp_types.ElicitRequest(
                    params=mcp_types.ElicitRequestFormParams(
                        message=message, requested_schema=config.schema))},
                request_state=state,
            ))
        if not isinstance(answer, mcp_types.ElicitResult) or answer.action != "accept":
            raise _not_found(needle, records, candidates, "No device was selected. ")
        try:
            choice = handle_elicit_accept(config, answer.content or {}).data
        except Exception:
            raise _not_found(needle, records, candidates, "The selection was invalid. ")
    else:
        result = await ctx.elicit(message, response_type=options,
                                  response_title="Device")
        if not isinstance(result, AcceptedElicitation):
            raise _not_found(needle, records, candidates, "No device was selected. ")
        choice = result.data

    record = by_ip.get(str(choice))
    if record is None:  # inventory changed between legs, or a forged value
        raise _not_found(needle, records, candidates, "The selection is no longer valid. ")
    logger.info("Device %r resolved by user choice to %s", needle, _label(record))
    return record
