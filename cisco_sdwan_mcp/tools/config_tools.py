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

import logging

import mcp.types as mcp_types
from fastmcp import Context

from cisco_sdwan_mcp.sdwan.client import get_client
from cisco_sdwan_mcp.tools._approval import require_approval
from cisco_sdwan_mcp.tools._helpers import sdwan_tool

logger = logging.getLogger(__name__)


# Kept under its old name: config_group_write_tools imports it from here.
_confirmed = require_approval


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

    hostnames = [
        str(d.get("csv-host-name") or d.get("csv-deviceId") or "?")
        for d in device_variables
    ]
    gate = await _confirmed(
        ctx,
        f"Attach device template {template_id} to {len(device_variables)} device(s): "
        f"{', '.join(hostnames)}. This pushes configuration to production devices. Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
    if not approved:
        return {"applied": False, "reason": reason, "template_id": template_id}

    client = await get_client()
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
        "note": "vManage accepted the request. Poll get_task_status(task_id) "
                "until it reports done before treating the push as complete.",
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
        return {
            "error": "PolicyNotFound",
            "message": f"No vSmart policy with ID {policy_id!r}.",
            "known_policies": [
                {"policyId": p.get("policyId"), "policyName": p.get("policyName")}
                for p in policies[:25]
            ],
        }
    currently_active = [p.get("policyName") for p in policies if p.get("isPolicyActivated")]

    gate = await _confirmed(
        ctx,
        f"Activate centralized policy {target.get('policyName')!r} ({policy_id}) "
        f"across the fabric"
        + (f", replacing the active policy {currently_active}" if currently_active else "")
        + ". This changes traffic handling on every vSmart. Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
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
        "note": "vManage accepted the request. Poll get_task_status(task_id) "
                "until it reports done before treating the activation as complete.",
    }


@sdwan_tool
async def get_task_status(task_id: str) -> dict:
    """Check whether an asynchronous vManage task has finished.

    Args:
        task_id: The task ID returned by a configuration-changing tool.
    """
    client = await get_client()
    payload = await client.get(f"/dataservice/device/action/status/{task_id}")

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
        ][:50],
    }
