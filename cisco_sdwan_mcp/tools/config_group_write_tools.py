"""
Configuration-changing tools for config groups — guarded.

Same two gates as ``config_tools.py``: the module is imported only when
``SDWAN_ENABLE_WRITES=true``, and every write elicits explicit user approval
(or requires ``confirm=True`` on clients that cannot prompt).

Editing a parcel changes vManage's *intended* configuration only. Nothing
reaches a device until ``deploy_config_group`` pushes the group — after a
parcel edit the group's members show ``configGroupUpToDate: false`` until the
deploy runs. Each write here pairs with a read: ``update_parcel`` with
``get_parcel``, ``update_cli_addon_config`` with ``get_feature_profile``/
``get_parcel``, ``deploy_config_group`` with ``get_config_group`` and
``get_config_group_device_variables``.
"""

from __future__ import annotations

import difflib
import json
import logging
from typing import Any

import mcp.types as mcp_types
from fastmcp import Context

from cisco_sdwan_mcp.sdwan.client import get_client
from cisco_sdwan_mcp.tools._helpers import sdwan_tool
from cisco_sdwan_mcp.tools.config_group_tools import (
    CONFIG_GROUP_PATH,
    FEATURE_PROFILE_BASE,
    parcel_tree,
    resolve_config_group,
)
from cisco_sdwan_mcp.tools.config_tools import _confirmed
from cisco_sdwan_mcp.sdwan.formatting import match_device

logger = logging.getLogger(__name__)

DEPLOY_NOTE = (
    "vManage accepted the request. Call wait_for_task(task_id) to follow it "
    "to completion, then diff get_device_running_config against the "
    "pre-change output."
)
EDIT_NOTE = (
    "The profile is updated in vManage only — affected devices now show "
    "configGroupUpToDate=false. Run deploy_config_group to push the change."
)


def _set_by_path(data: dict, path: str, value: Any) -> tuple[Any, list[str]]:
    """Set ``path`` (dot-separated, digits index lists) inside ``data``.

    Returns the previous value. Intermediate containers must already exist —
    a typo'd path should fail loudly, not silently grow a parallel structure
    vManage will reject. Only the final key may be new, so schema-valid knobs
    can be added to a parcel that never set them.
    """
    segments = [s for s in path.split(".") if s]
    if not segments:
        raise ValueError("empty path")
    node: Any = data
    walked: list[str] = []
    for segment in segments[:-1]:
        walked.append(segment)
        if isinstance(node, list) and segment.lstrip("-").isdigit():
            node = node[int(segment)]
        elif isinstance(node, dict) and segment in node:
            node = node[segment]
        else:
            siblings = sorted(node.keys()) if isinstance(node, dict) else []
            raise ValueError(
                f"{'.'.join(walked)!r} does not exist in the parcel data"
                + (f"; keys at that level: {', '.join(siblings[:20])}"
                   if siblings else "")
            )
    last = segments[-1]
    if isinstance(node, list) and last.lstrip("-").isdigit():
        previous = node[int(last)]
        node[int(last)] = value
    elif isinstance(node, dict):
        previous = node.get(last)
        node[last] = value
    else:
        raise ValueError(f"{path!r} does not point into an object or list")
    return previous, segments


@sdwan_tool
async def update_parcel(
    profile_type: str,
    profile_id: str,
    parcel_path: str,
    parcel_id: str,
    updates: dict,
    ctx: Context,
    confirm: bool = False,
) -> dict:
    """Edit fields of a feature-profile parcel (read-modify-write PUT).

    Fetches the parcel, applies ``updates`` and PUTs the result back — only
    the named paths change. Check ``get_parcel_schema`` first when unsure
    which parcel owns a setting or what shape it takes; most values are
    ``{"optionType": "global", "value": ...}``.

    Devices keep running the old config until ``deploy_config_group``.

    Args:
        profile_type: "system", "transport", "service", "cli" or
            "policy-object".
        profile_id: The feature profile's ID.
        parcel_path: The parcel's ``parcelPath`` from ``get_feature_profile``.
        parcel_id: The parcel's ID.
        updates: Dot-separated paths inside the parcel's ``data`` mapped to
            their new values, e.g.
            ``{"services_global.services_ip.servicesGlobalServicesIpCdp":
            {"optionType": "global", "value": true}}``.
        confirm: Approve the change when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    if not updates:
        return {"error": "NoUpdates", "message": "updates is empty — nothing to change."}

    client = await get_client()
    ptype = profile_type.strip().lower()
    path = parcel_path.strip().strip("/")
    url = f"{FEATURE_PROFILE_BASE}/{ptype}/{profile_id}/{path}/{parcel_id}"

    current = await client.get(url)
    payload = (current or {}).get("payload") if isinstance(current, dict) else None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return {
            "error": "UnexpectedParcelShape",
            "message": f"GET {url} did not return a parcel with a data object.",
            "raw": current,
        }

    data = json.loads(json.dumps(payload["data"]))  # deep copy, JSON-safe
    changes = []
    for field_path, new_value in updates.items():
        try:
            previous, _ = _set_by_path(data, field_path, new_value)
        except (ValueError, IndexError) as exc:
            return {
                "error": "InvalidUpdatePath",
                "message": f"Cannot apply {field_path!r}: {exc}",
                "applied": False,
            }
        changes.append({"path": field_path, "before": previous, "after": new_value})

    summary = "; ".join(
        f"{c['path']}: {json.dumps(c['before'])} -> {json.dumps(c['after'])}"
        for c in changes
    )
    gate = await _confirmed(
        ctx,
        f"Update parcel {payload.get('name')!r} ({ptype}/{path}) in profile "
        f"{profile_id}: {summary}. Devices only pick this up on the next "
        "deploy_config_group. Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
    if not approved:
        return {"applied": False, "reason": reason, "parcel_id": parcel_id}

    response = await client.put(url, {
        "name": payload.get("name"),
        "description": payload.get("description", ""),
        "data": data,
    })
    logger.info("Parcel %s/%s/%s updated: %s", ptype, profile_id, parcel_id, summary)
    return {
        "applied": True,
        "reason": reason,
        "parcel_id": parcel_id,
        "parcel_name": payload.get("name"),
        "changes": changes,
        "response": response,
        "note": EDIT_NOTE,
    }


@sdwan_tool
async def update_cli_addon_config(
    profile_id: str,
    config: str,
    ctx: Context,
    mode: str = "append",
    parcel_id: str = "",
    confirm: bool = False,
) -> dict:
    """Add to or replace the CLI add-on profile — raw IOS-XE config lines.

    The CLI add-on is the escape hatch for anything the structured parcels
    cannot express (e.g. per-interface ``cdp enable`` / ``lldp transmit``).
    Review the result diff carefully: these lines are merged into the device
    configuration verbatim on the next ``deploy_config_group``.

    Args:
        profile_id: The CLI feature profile's ID (a config group's profile of
            type "cli", or its name).
        config: The CLI lines to add or the full replacement text.
        mode: "append" adds ``config`` after the existing lines; "replace"
            substitutes the whole parcel text.
        parcel_id: The config parcel's ID. Empty auto-selects when the profile
            holds exactly one config parcel (the usual case).
        confirm: Approve the change when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    mode = mode.strip().lower()
    if mode not in ("append", "replace"):
        return {"error": "InvalidMode", "message": "mode must be 'append' or 'replace'."}
    if not config.strip():
        return {"error": "EmptyConfig", "message": "config is empty — nothing to write."}

    client = await get_client()

    # Accept a profile name as well as an ID.
    profiles = await client.get_data(f"{FEATURE_PROFILE_BASE}/cli")
    wanted = profile_id.strip().lower()
    profile = next(
        (p for p in profiles
         if wanted in (str(p.get("profileId", "")).lower(),
                       str(p.get("profileName", "")).lower())),
        None,
    )
    if profile is None:
        return {
            "error": "ProfileNotFound",
            "message": f"No CLI feature profile matches {profile_id!r}.",
            "known_profiles": [
                {"profileId": p.get("profileId"), "profileName": p.get("profileName")}
                for p in profiles
            ],
        }
    pid = profile.get("profileId")

    if not parcel_id:
        details = await client.get(f"{FEATURE_PROFILE_BASE}/cli/{pid}",
                                   params={"details": "true"})
        parcels = parcel_tree((details or {}).get("associatedProfileParcels"))
        config_parcels = [p for p in parcels if p.get("parcelType") == "config"]
        if len(config_parcels) != 1:
            return {
                "error": "AmbiguousParcel",
                "message": f"Profile {profile.get('profileName')!r} has "
                           f"{len(config_parcels)} config parcels — pass parcel_id.",
                "parcels": parcels,
            }
        parcel_id = str(config_parcels[0]["parcelId"])

    url = f"{FEATURE_PROFILE_BASE}/cli/{pid}/config/{parcel_id}"
    current = await client.get(url)
    payload = (current or {}).get("payload") if isinstance(current, dict) else None
    if not isinstance(payload, dict):
        return {
            "error": "UnexpectedParcelShape",
            "message": f"GET {url} did not return a parcel payload.",
            "raw": current,
        }

    old_text = str((payload.get("data") or {}).get("config") or "")
    new_text = (old_text.rstrip("\n") + "\n" + config.strip("\n") + "\n"
                if mode == "append" else config)
    diff = "\n".join(difflib.unified_diff(
        old_text.splitlines(), new_text.splitlines(),
        fromfile=f"{profile.get('profileName')} (current)",
        tofile=f"{profile.get('profileName')} (proposed)",
        lineterm="",
    ))
    if not diff:
        return {
            "applied": False,
            "reason": "The proposed text is identical to the current parcel.",
            "profile_id": pid,
            "parcel_id": parcel_id,
        }

    gate = await _confirmed(
        ctx,
        f"{mode.capitalize()} CLI add-on {profile.get('profileName')!r}:\n{diff}\n"
        "These lines merge verbatim into device config on the next "
        "deploy_config_group. Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
    if not approved:
        return {"applied": False, "reason": reason,
                "profile_id": pid, "parcel_id": parcel_id, "diff": diff}

    response = await client.put(url, {
        "name": payload.get("name"),
        "description": payload.get("description", ""),
        "data": {"config": new_text},
    })
    logger.info("CLI add-on %s parcel %s updated (%s)", pid, parcel_id, mode)
    return {
        "applied": True,
        "reason": reason,
        "profile_id": pid,
        "profile_name": profile.get("profileName"),
        "parcel_id": parcel_id,
        "mode": mode,
        "diff": diff,
        "response": response,
        "note": EDIT_NOTE,
    }


@sdwan_tool
async def deploy_config_group(
    group: str,
    device_ids: list[str],
    ctx: Context,
    confirm: bool = False,
) -> dict:
    """Deploy a config group, pushing its configuration to member devices.

    This is the step that changes production devices. Review pending edits
    with ``get_config_group`` (``devices_not_up_to_date``) and the resolved
    values with ``get_config_group_device_variables`` first; capture
    ``get_device_running_config`` for a pre/post diff.

    Args:
        group: The config group's name or ID.
        device_ids: The member devices to deploy to (UUID, hostname or device
            IP). Explicit on purpose — there is no "all devices" default.
        confirm: Approve the change when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    if not device_ids:
        return {
            "error": "NoDevices",
            "message": "device_ids is empty — list the devices to deploy to.",
        }

    client = await get_client()
    record = await resolve_config_group(client, group)
    group_id = record.get("id")

    associated = await client.get(f"{CONFIG_GROUP_PATH}/{group_id}/device/associate")
    members = [m for m in (associated or {}).get("devices", [])
               if isinstance(m, dict)]

    targets: dict[str, dict] = {}
    unmatched = []
    for identifier in device_ids:
        member = next(
            (m for m in members
             if str(m.get("id", "")).lower() == identifier.strip().lower()
             or match_device(m, identifier)),
            None,
        )
        if member is None:
            unmatched.append(identifier)
        else:
            targets[str(member["id"])] = member
    if unmatched:
        return {
            "error": "DeviceNotInGroup",
            "message": f"Not associated with {record.get('name')!r}: "
                       f"{', '.join(unmatched)}.",
            "members": [{"id": m.get("id"), "host-name": m.get("host-name")}
                        for m in members],
        }

    not_deployable = [m.get("host-name") for m in targets.values()
                      if m.get("isDeployable") is False]
    if not_deployable:
        return {
            "error": "NotDeployable",
            "message": f"vManage reports these devices as not deployable: "
                       f"{', '.join(map(str, not_deployable))}.",
        }

    hostnames = [str(m.get("host-name")) for m in targets.values()]
    gate = await _confirmed(
        ctx,
        f"Deploy config group {record.get('name')!r} to {len(targets)} "
        f"device(s): {', '.join(hostnames)}. This pushes configuration to "
        "production devices. Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
    if not approved:
        return {"applied": False, "reason": reason, "group_id": group_id}

    payload = await client.post(
        f"{CONFIG_GROUP_PATH}/{group_id}/device/deploy",
        {"devices": [{"id": uuid} for uuid in targets]},
    )
    task_id = None
    if isinstance(payload, dict):
        task_id = payload.get("parentTaskId") or payload.get("id")
    logger.info("Config group %s deploy accepted as task %s", group_id, task_id)
    return {
        "applied": True,
        "reason": reason,
        "group": record.get("name"),
        "group_id": group_id,
        "devices": hostnames,
        "task_id": task_id,
        "note": DEPLOY_NOTE,
    }


@sdwan_tool
async def update_config_group_device_variables(
    group: str,
    device: str,
    updates: dict[str, Any],
    ctx: Context,
    confirm: bool = False,
) -> dict:
    """Change one device's variable values in a config group.

    For per-device settings a config group leaves as variables: hostname,
    system IP, site ID, interface addressing. This changes vManage's intended
    configuration only — nothing reaches the device until
    ``deploy_config_group``. Read the current values with
    ``get_config_group_device_variables`` first; only variables the device
    already has can be set.

    Args:
        group: The config group's name or ID.
        device: The member device (UUID, hostname or device IP).
        updates: ``{"variable_name": new_value}``. Keep each value's type
            (number, boolean, text) as ``get_config_group_device_variables``
            shows it.
        confirm: Approve the change when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    if not updates:
        return {"error": "NoUpdates",
                "message": "updates is empty — nothing to change."}

    client = await get_client()
    record = await resolve_config_group(client, group)
    group_id = record.get("id")
    variables_path = f"{CONFIG_GROUP_PATH}/{group_id}/device/variables"

    associated = await client.get(f"{CONFIG_GROUP_PATH}/{group_id}/device/associate")
    members = [m for m in (associated or {}).get("devices", [])
               if isinstance(m, dict)]
    member = next(
        (m for m in members
         if str(m.get("id", "")).lower() == device.strip().lower()
         or match_device(m, device)),
        None,
    )
    if member is None:
        return {
            "error": "DeviceNotInGroup",
            "message": f"Not associated with {record.get('name')!r}: {device}.",
            "members": [{"id": m.get("id"), "host-name": m.get("host-name")}
                        for m in members],
        }

    payload = await client.get(variables_path)
    payload = payload if isinstance(payload, dict) else {}
    variables = next(
        (d.get("variables") or [] for d in payload.get("devices", [])
         if str(d.get("device-id")) == str(member["id"])),
        [],
    )
    current = {v.get("name"): v.get("value") for v in variables}

    unknown = sorted(set(updates) - set(current))
    if unknown:
        return {
            "error": "UnknownVariable",
            "message": f"{member.get('host-name')} has no variable named "
                       f"{', '.join(unknown)} in {record.get('name')!r}.",
            "variables": sorted(current),
        }

    changes = [{"name": name, "old": current[name], "new": value}
               for name, value in updates.items() if current[name] != value]
    hostname = str(member.get("host-name") or member["id"])
    if not changes:
        return {"applied": False, "device": hostname,
                "reason": "Every value already matches — nothing to change."}

    gate = await _confirmed(
        ctx,
        f"Set {len(changes)} variable(s) for {hostname} in config group "
        f"{record.get('name')!r}: "
        + "; ".join(f"{c['name']}: {c['old']!r} → {c['new']!r}" for c in changes)
        + ". This changes vManage's intended configuration only; nothing "
          "reaches the device until the group is deployed. Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
    if not approved:
        return {"applied": False, "reason": reason, "group_id": group_id}

    # The device's whole variable list goes back, changed values included:
    # correct whether vManage merges the list or replaces it.
    response = await client.put(variables_path, {
        "solution": payload.get("family") or record.get("solution"),
        "devices": [{
            "device-id": member["id"],
            "variables": [{**v, "value": updates.get(v.get("name"), v.get("value"))}
                          for v in variables],
        }],
    })
    logger.info("Config group %s: %d variable(s) updated for %s",
                group_id, len(changes), hostname)
    return {
        "applied": True,
        "reason": reason,
        "group": record.get("name"),
        "group_id": group_id,
        "device": hostname,
        "changes": changes,
        "response": response,
        "note": "The values are updated in vManage only. Run "
                "deploy_config_group for this device to push them.",
    }
