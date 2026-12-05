"""
Configuration-changing tools — guarded.

Two independent gates stand in front of every write, because an LLM pushing a
template to a production WAN is the failure mode that matters here:

1. **Registration gate.** This module is imported only when
   ``SDWAN_ENABLE_WRITES=true``. With writes off the tools do not exist — the
   model never sees them, so it cannot call them by mistake.
2. **Confirmation gate.** Each write elicits an explicit approval from the
   user through the MCP client before it runs. Clients that do not implement
   elicitation must instead pass ``confirm=True``, which forces the decision
   into the caller's hands rather than silently proceeding. The gate itself
   lives in ``_approval.py`` and covers both MCP protocol eras.

vManage applies these changes asynchronously and returns a task ID. Use
``get_task_status`` to follow one to completion — a returned ID means
"accepted", not "applied".
"""

from __future__ import annotations

import asyncio
import logging

from fastmcp import Context

from cisco_sdwan_mcp.sdwan.client import get_client
from cisco_sdwan_mcp.tools._approval import require_approval
from cisco_sdwan_mcp.tools._helpers import sdwan_tool
from cisco_sdwan_mcp.tools.template_tools import template_input

logger = logging.getLogger(__name__)


async def _config_group_conflicts(device_variables: list[dict]) -> list[dict]:
    """Targets that a config group already manages — attaching would clash.

    vManage lets a template attach to such a device and the result is two
    owners fighting over its configuration, so this is checked up front and
    refused outright rather than warned about. Devices absent from the
    WAN-edge inventory (controllers, unknown IDs) are not flagged; vManage
    validates those itself.
    """
    from cisco_sdwan_mcp.sdwan.formatting import match_device
    from cisco_sdwan_mcp.tools.config_group_tools import (
        VEDGE_INVENTORY_PATH,
        config_group_name_from,
    )

    client = await get_client()
    inventory = await client.get_data(VEDGE_INVENTORY_PATH)

    conflicts = []
    for entry in device_variables:
        identifier = str(entry.get("csv-deviceId")
                         or entry.get("csv-host-name") or "").strip()
        if not identifier:
            continue
        record = next((r for r in inventory if match_device(r, identifier)), None)
        if record is None:
            continue
        group_name = config_group_name_from(record.get("managed-by"))
        if group_name:
            conflicts.append({
                "device": record.get("host-name") or identifier,
                "uuid": record.get("uuid") or record.get("chasisNumber"),
                "config_group": group_name,
            })
    return conflicts


@sdwan_tool
async def attach_device_template(
    template_id: str,
    device_variables: list[dict],
    ctx: Context,
    confirm: bool = False,
) -> dict:
    """Attach a device template to devices, pushing configuration to them.

    This changes production configuration. Call
    ``get_template_input_variables`` first to build and review
    ``device_variables``, then pass its ``device_values`` here unchanged.

    Args:
        template_id: The device template's ID.
        device_variables: One entry per device, from
            ``get_template_input_variables``'s ``device_values``.
        confirm: Approve the change when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    if not device_variables:
        return {
            "error": "NoDevices",
            "message": "device_variables is empty — nothing to attach.",
        }

    conflicts = await _config_group_conflicts(device_variables)
    if conflicts:
        return {
            "error": "ConfigGroupManaged",
            "applied": False,
            "message": (
                "Refusing to attach a device template: these devices are "
                "managed by a config group, and attaching a template would "
                "fight the group for ownership of their configuration. "
                "Change them through their group's feature profiles "
                "(update_parcel / update_cli_addon_config) and "
                "deploy_config_group instead."
            ),
            "config_group_managed": conflicts,
        }

    client = await get_client()
    templates = await client.get_data("/dataservice/template/device")
    name = next((t.get("templateName") for t in templates
                 if t.get("templateId") == template_id), None)
    if name is None:
        return {
            "error": "TemplateNotFound",
            "message": f"No device template with ID {template_id!r}. "
                       "Call list_device_templates for the valid IDs.",
        }

    hostnames = [
        str(d.get("csv-host-name") or d.get("csv-deviceId") or "?")
        for d in device_variables
    ]
    # The values come from the model, so the prompt shows each one that differs
    # from what vManage holds now: the user must not approve them unseen.
    held = await template_input(
        client, template_id,
        [str(d["csv-deviceId"]) for d in device_variables if d.get("csv-deviceId")],
    )
    held_rows = {r.get("csv-deviceId"): r
                 for r in (held.get("data") or [] if isinstance(held, dict) else [])}
    lines = []
    for entry, hostname in zip(device_variables, hostnames):
        now = held_rows.get(entry.get("csv-deviceId"), {})
        changed = [f"{key}: {now.get(key)!r} → {entry.get(key)!r}"
                   for key in {**now, **entry} if now.get(key) != entry.get(key)]
        lines.append(f"{hostname}: " + ("; ".join(changed) or "no value changes"))

    approved, reason = await require_approval(
        ctx,
        f"Attach device template {name!r} ({template_id}) to "
        f"{len(device_variables)} device(s). Values that differ from what "
        "vManage holds now:\n" + "\n".join(lines)
        + "\nThis pushes configuration to production devices. Proceed?",
        confirm,
    )
    if not approved:
        return {"applied": False, "reason": reason, "template_id": template_id}

    payload = await client.post(
        "/dataservice/template/device/config/attachfeature",
        {
            "deviceTemplateList": [
                {
                    "templateId": template_id,
                    "device": device_variables,
                    "isEdited": False,
                    "isMasterEdited": False,
                }
            ]
        },
    )

    task_id = payload.get("id") if isinstance(payload, dict) else None
    logger.info("Template %s attach accepted as task %s", template_id, task_id)
    return {
        "applied": True,
        "reason": reason,
        "template_id": template_id,
        "devices": hostnames,
        "task_id": task_id,
        "note": "vManage accepted the request. Call wait_for_task(task_id) to "
                "follow it to completion before treating the push as complete.",
    }


def _policy_not_found(policy_id: str, policies: list[dict]) -> dict:
    return {
        "error": "PolicyNotFound",
        "message": f"No vSmart policy with ID {policy_id!r}.",
        "known_policies": [
            {"policyId": p.get("policyId"), "policyName": p.get("policyName")}
            for p in policies[:25]
        ],
    }


@sdwan_tool
async def activate_vsmart_policy(
    policy_id: str,
    ctx: Context,
    confirm: bool = False,
) -> dict:
    """Activate a centralized (vSmart) policy across the fabric.

    This changes production traffic handling fabric-wide — activating a policy
    deactivates whichever one is currently live. Review the target with
    ``list_policies`` first.

    Args:
        policy_id: The vSmart policy's ID, from ``list_policies``.
        confirm: Approve the change when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    client = await get_client()

    policies = await client.get_data("/dataservice/template/policy/vsmart")
    target = next((p for p in policies if p.get("policyId") == policy_id), None)
    if target is None:
        return _policy_not_found(policy_id, policies)
    currently_active = [p.get("policyName") for p in policies if p.get("isPolicyActivated")]

    approved, reason = await require_approval(
        ctx,
        f"Activate centralized policy {target.get('policyName')!r} ({policy_id}) "
        f"across the fabric"
        + (f", replacing the active policy {currently_active}" if currently_active else "")
        + ". This changes traffic handling on every vSmart. Proceed?",
        confirm,
    )
    if not approved:
        return {"applied": False, "reason": reason, "policy_id": policy_id}

    payload = await client.post(
        f"/dataservice/template/policy/vsmart/activate/{policy_id}", {}
    )
    task_id = payload.get("id") if isinstance(payload, dict) else None
    logger.info("vSmart policy %s activation accepted as task %s", policy_id, task_id)
    return {
        "applied": True,
        "reason": reason,
        "policy_id": policy_id,
        "policy_name": target.get("policyName"),
        "replaced": currently_active,
        "task_id": task_id,
        "note": "vManage accepted the request. Call wait_for_task(task_id) to "
                "follow it to completion before treating the activation as complete.",
    }


@sdwan_tool
async def deactivate_vsmart_policy(
    policy_id: str,
    ctx: Context,
    confirm: bool = False,
) -> dict:
    """Deactivate the active centralized (vSmart) policy, leaving the fabric with none.

    The way back from ``activate_vsmart_policy`` when there is no earlier
    policy to activate instead. With no centralized policy the vSmarts stop
    applying its control, data and application-aware routing rules, and the
    fabric falls back to default routing between all sites. To switch to
    another policy, activate that one directly: it replaces the active one.

    Args:
        policy_id: The active vSmart policy's ID, from ``list_policies``.
        confirm: Approve the change when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    client = await get_client()

    policies = await client.get_data("/dataservice/template/policy/vsmart")
    target = next((p for p in policies if p.get("policyId") == policy_id), None)
    if target is None:
        return _policy_not_found(policy_id, policies)
    if not target.get("isPolicyActivated"):
        return {
            "error": "PolicyNotActive",
            "applied": False,
            "message": f"Policy {target.get('policyName')!r} is not active — "
                       "there is nothing to deactivate.",
            "active_policies": [p.get("policyName") for p in policies
                                if p.get("isPolicyActivated")],
        }

    approved, reason = await require_approval(
        ctx,
        f"Deactivate centralized policy {target.get('policyName')!r} ({policy_id}) "
        "across the fabric. No centralized policy will be active afterwards: its "
        "control, data and app-route rules stop applying on every vSmart. Proceed?",
        confirm,
    )
    if not approved:
        return {"applied": False, "reason": reason, "policy_id": policy_id}

    payload = await client.post(
        f"/dataservice/template/policy/vsmart/deactivate/{policy_id}", {}
    )
    task_id = payload.get("id") if isinstance(payload, dict) else None
    logger.info("vSmart policy %s deactivation accepted as task %s", policy_id, task_id)
    return {
        "applied": True,
        "reason": reason,
        "policy_id": policy_id,
        "policy_name": target.get("policyName"),
        "task_id": task_id,
        "note": "vManage accepted the request. Call wait_for_task(task_id) to "
                "follow it to completion before treating the policy as inactive.",
    }


TASK_STATUS_PATH = "/dataservice/device/action/status/{task_id}"
_FINISHED_PREFIXES = ("success", "failure", "failed", "done")
MAX_TASK_DEVICES = 50  # per-device rows returned to the model
_sleep = asyncio.sleep  # seam: tests replace it so polling runs instantly


async def _task_status(task_id: str, max_devices: int | None = MAX_TASK_DEVICES) -> dict:
    client = await get_client()
    payload = await client.get(TASK_STATUS_PATH.format(task_id=task_id))

    if not isinstance(payload, dict):
        return {"task_id": task_id, "status": "unknown", "raw": payload}

    summary = payload.get("summary") or {}
    devices = payload.get("data") or []
    return {
        "task_id": task_id,
        "status": summary.get("status"),
        "total": summary.get("total"),
        "count": summary.get("count"),
        "devices": [
            {
                "host-name": d.get("host-name"),
                "deviceID": d.get("deviceID"),
                "status": d.get("status"),
                "currentActivity": d.get("currentActivity"),
                "activity": d.get("activity"),
            }
            for d in devices
            if isinstance(d, dict)
        ][:max_devices],
    }


def _device_finished(device: dict) -> bool:
    return str(device.get("status") or "").strip().lower().startswith(_FINISHED_PREFIXES)


def _device_failed(device: dict) -> bool:
    return str(device.get("status") or "").strip().lower().startswith(("failure", "failed"))


def _device_succeeded(device: dict) -> bool:
    return str(device.get("status") or "").strip().lower().startswith("success")


@sdwan_tool
async def get_task_status(task_id: str) -> dict:
    """Check once whether an asynchronous vManage task has finished.

    To wait for completion, prefer ``wait_for_task`` — one call instead of a
    polling loop.

    Args:
        task_id: The task ID returned by a configuration-changing tool.
    """
    return await _task_status(task_id)


@sdwan_tool(task=True)
async def wait_for_task(task_id: str, ctx: Context, timeout_minutes: float = 15,
                        poll_seconds: float = 5) -> dict:
    """Wait for a vManage task (deploy, attach, activate) to finish and report per device.

    Call this right after a configuration-changing tool returns ``task_id``.
    It follows the job to the end, reporting progress as devices finish, and
    returns which devices succeeded, which failed, and which ended in any
    other state (``not_applied``, e.g. a push queued for an offline device).
    Read-only: it never changes anything, so it needs no approval.

    On clients that support MCP background tasks this runs as a task (the
    client polls; nothing times out). Elsewhere it runs as a normal call
    bounded by ``timeout_minutes``.

    Args:
        task_id: The task ID returned by a configuration-changing tool.
        timeout_minutes: Stop waiting after this long and return the current
            state with ``timed_out: true``. Capped at 120.
        poll_seconds: Seconds between status checks (5–60).
    """
    timeout = min(max(timeout_minutes, 0.0), 120.0) * 60
    interval = min(max(poll_seconds, 5.0), 60.0)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    polls = 0

    while True:
        status = await _task_status(task_id, max_devices=None)
        polls += 1
        devices = status.get("devices") or []
        # Classify every device, return only the first rows: a failure past
        # row 50 must still land in ``failed``.
        status["devices"] = devices[:MAX_TASK_DEVICES]
        finished = [d for d in devices if _device_finished(d)]
        total = status.get("total") or len(devices) or None
        done = str(status.get("status") or "").strip().lower() == "done"

        latest = next((d.get("currentActivity") for d in devices
                       if not _device_finished(d) and d.get("currentActivity")), None)
        await ctx.report_progress(
            len(finished), total,
            f"{len(finished)}/{total or '?'} devices finished"
            + (f" — {latest}" if latest else ""),
        )

        if done or (total and len(finished) >= total):
            break
        if loop.time() + interval > deadline:
            return {**status, "done": False, "timed_out": True, "polls": polls,
                    "note": f"Still running after {timeout_minutes} min. Call "
                            "wait_for_task again to keep waiting."}
        await _sleep(interval)

    def name(d: dict) -> str:
        return d.get("host-name") or d.get("deviceID")

    failed = [name(d) for d in devices if _device_failed(d)]
    succeeded = [name(d) for d in devices if _device_succeeded(d)]
    # Neither Success nor Failure, e.g. "Done - Scheduled" (vManage queued the
    # push for an offline device): the change is not on these devices.
    not_applied = {name(d): d.get("status") for d in devices
                   if not _device_failed(d) and not _device_succeeded(d)}
    if failed:
        note = f"{len(failed)} device(s) failed: read their 'activity' lines."
    elif not_applied:
        note = (f"{len(not_applied)} device(s) ended without Success (see "
                "'not_applied'): the change is not on them yet.")
    else:
        note = ("Every device succeeded. Verify with check_device_health and a "
                "running-config diff.")
    return {
        **status,
        "done": True,
        "timed_out": False,
        "polls": polls,
        "succeeded": succeeded,
        "failed": failed,
        "not_applied": not_applied,
        "note": note,
    }
