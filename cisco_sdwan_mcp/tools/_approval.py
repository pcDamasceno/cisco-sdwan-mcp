"""
Human approval for configuration-changing tools, on both MCP protocol eras.

MCP 2026-07-28 removed the server→client back-channel (SEP-2322, SEP-2575),
so a tool can no longer *pause* and push an ``elicitation/create`` request. A
tool that needs input now **returns** an ``InputRequiredResult``; the client
asks the user and *re-sends the same tool call* with the answer attached in
``input_responses``. The tool body therefore runs twice:

    leg 1: no answer yet          → validate, build prompt, return InputRequiredResult
    leg 2: answer in the request  → validate again, check answer, perform the write

Clients that negotiated an earlier version (2025-11-25 and before) still use
imperative ``ctx.elicit()``. :func:`require_approval` hides the difference.

Binding the answer to what was shown
------------------------------------
Leg 2 re-reads vManage and rebuilds the prompt from scratch. The prompt's
SHA-256 travels in ``request_state`` (FastMCP seals it, so the client cannot
forge it). If the rebuilt prompt no longer matches what the user approved —
the device list changed, someone else edited the parcel in between — the
approval is discarded and the user is asked again. A "yes" is never applied to
a change the user did not see.
"""

from __future__ import annotations

import hashlib
import logging

import mcp.types as mcp_types
from fastmcp import Context
from fastmcp.server.elicitation import (
    AcceptedElicitation,
    DeclinedElicitation,
    handle_elicit_accept,
    parse_elicit_response_type,
)

logger = logging.getLogger(__name__)

APPROVAL_KEY = "sdwan_write_approval"
_STATE_PREFIX = "approval-sha256:"


class NeedsInput(Exception):
    """Unwinds a tool so ``@sdwan_tool`` can return an ``InputRequiredResult``."""

    def __init__(self, result: mcp_types.InputRequiredResult) -> None:
        self.result = result
        super().__init__("client input required")


NO_PROMPT_REASON = (
    "This change needs approval, and this MCP client does not support "
    "interactive prompts. Re-run with confirm=True to proceed."
)


def _digest(prompt: str) -> str:
    return _STATE_PREFIX + hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def client_can_elicit(ctx: Context) -> bool:
    try:
        capabilities = ctx.session.client_capabilities
    except Exception:  # no session (e.g. a detached background worker)
        return False
    return bool(capabilities and capabilities.elicitation)


def is_modern(ctx: Context) -> bool:
    # A background task (fastmcp-tasks) has no live request to push an
    # elicitation over; it must use the guard pattern too.
    if getattr(ctx, "is_background_task", False):
        return True
    return ctx._is_modern_protocol()  # FastMCP's own era check


BACKGROUND_REASON = (
    "Refused: configuration changes cannot be approved inside a background "
    "task. Call the write tool directly; use wait_for_task to follow the job."
)


def _decide(accepted: bool, value: object) -> tuple[bool, str]:
    if accepted and value is True:
        return True, "Approved by the user."
    if accepted:
        # Submitting the form is not approval: the box can be left unchecked.
        return False, "Not approved — the prompt was submitted without confirming."
    return False, "Declined by the user — no change was made."


async def require_approval(ctx: Context, prompt: str, confirm: bool) -> tuple[bool, str]:
    """Ask the user to approve ``prompt``; see the module docstring.

    Returns ``(approved, reason)``. On 2026-07-28, when the user has not
    answered yet, raises :class:`NeedsInput`, which ``@sdwan_tool`` turns
    into the ``InputRequiredResult``.
    ``confirm=True`` counts only when the client cannot prompt at all.
    """
    if getattr(ctx, "is_background_task", False):
        # A task worker has no session, so it cannot tell whether the client
        # can prompt — and must not let confirm=True stand in for a human.
        return False, BACKGROUND_REASON

    if not client_can_elicit(ctx):
        if confirm:
            return True, "Approved via confirm=True (client cannot prompt interactively)."
        return False, NO_PROMPT_REASON

    config = parse_elicit_response_type(
        bool,
        response_title="Approve this change",
        response_description="Tick to apply. Leave unticked or decline to cancel.",
    )

    if not is_modern(ctx):
        result = await ctx.elicit(
            prompt,
            response_type=bool,
            response_title="Approve this change",
            response_description="Tick to apply. Leave unticked or decline to cancel.",
        )
        if isinstance(result, AcceptedElicitation):
            return _decide(True, result.data)
        if isinstance(result, DeclinedElicitation):
            return _decide(False, None)
        return False, "Cancelled by the user — no change was made."

    # --- 2026-07-28: multi-round-trip guard (SEP-2322) ----------------------
    expected = _digest(prompt)
    answer = (ctx.input_responses or {}).get(APPROVAL_KEY)

    if answer is not None and ctx.request_state == expected:
        if not isinstance(answer, mcp_types.ElicitResult):
            return False, "Unexpected response type — no change was made."
        if answer.action == "accept":
            try:
                parsed = handle_elicit_accept(config, answer.content or {})
            except Exception:  # malformed or missing "value" field
                return False, "The approval response was malformed — no change was made."
            return _decide(True, getattr(parsed, "data", None))
        if answer.action == "decline":
            return _decide(False, None)
        return False, "Cancelled by the user — no change was made."

    if answer is not None:
        logger.warning(
            "Approval discarded: the change differs from what the user approved; "
            "asking again."
        )
        prompt = (
            "The proposed change has CHANGED since you last reviewed it.\n\n" + prompt
        )

    raise NeedsInput(mcp_types.InputRequiredResult(
        input_requests={
            APPROVAL_KEY: mcp_types.ElicitRequest(
                params=mcp_types.ElicitRequestFormParams(
                    message=prompt,
                    requested_schema=config.schema,
                )
            )
        },
        request_state=expected,
    ))
