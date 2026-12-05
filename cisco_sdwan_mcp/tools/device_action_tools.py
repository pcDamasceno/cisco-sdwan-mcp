"""
Operational actions on a WAN edge — guarded.

Same two gates as ``config_tools.py``: the module is imported only when
``SDWAN_ENABLE_WRITES=true``, and every action asks the user for approval (or
requires ``confirm=True`` on clients that cannot prompt). These change a
device's *state*, not its configuration: a reboot, an interface bounce.

The target must be named exactly. Read tools ask the user to pick when a name
is only close; an action that takes a site down does not start from a near
miss, so here a near miss is an error that lists the candidates.
"""

from __future__ import annotations

import logging

import mcp.types as mcp_types
from fastmcp import Context

from cisco_sdwan_mcp.sdwan.client import get_client
from cisco_sdwan_mcp.sdwan.errors import SDWANError
from cisco_sdwan_mcp.sdwan.formatting import match_device
from cisco_sdwan_mcp.tools._approval import require_approval
from cisco_sdwan_mcp.tools._device_picker import _not_found, device_candidates
from cisco_sdwan_mcp.tools._helpers import DEVICE_PATH, sdwan_tool

logger = logging.getLogger(__name__)


async def _exact_edge(device: str) -> dict:
    """The WAN edge named exactly ``device``; raises when there is none."""
    client = await get_client()
    records = await client.get_data(DEVICE_PATH)
    record = next((r for r in records if match_device(r, device)), None)
    if record is None:
        raise _not_found(device, records, device_candidates(records, device))
    if str(record.get("device-type", "")).lower() != "vedge":
        raise SDWANError(
            f"{record.get('host-name')} is a controller "
            f"({record.get('device-type')}). This tool only acts on WAN edges."
        )
    return record


@sdwan_tool
async def reboot_device(device: str, ctx: Context, confirm: bool = False) -> dict:
    """Reboot one WAN edge.

    The site loses this router for several minutes: every tunnel through it
    drops and anything using it as a gateway is cut off until it is back.
    One device per call, named exactly; controllers are refused.

    Args:
        device: Exact hostname, system IP or chassis number of a WAN edge.
        confirm: Approve the action when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    record = await _exact_edge(device)
    name = str(record.get("host-name"))
    system_ip = str(record.get("system-ip") or record.get("deviceId"))

    if str(record.get("reachability", "")).lower() != "reachable":
        return {
            "error": "Unreachable",
            "applied": False,
            "message": f"vManage cannot reach {name}, so a reboot request "
                       "would not get to it.",
        }

    gate = await require_approval(
        ctx,
        f"Reboot {name} ({system_ip}, site {record.get('site-id')})? The router "
        "is down for several minutes and every tunnel through it drops. Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
    if not approved:
        return {"applied": False, "reason": reason, "device": name}

    client = await get_client()
    payload = await client.post("/dataservice/device/action/reboot", {
        "action": "reboot",
        "deviceType": "vedge",
        "devices": [{
            "deviceIP": system_ip,
            "deviceId": record.get("uuid") or record.get("chasisNumber"),
        }],
    })
    task_id = payload.get("id") if isinstance(payload, dict) else None
    logger.info("Reboot of %s accepted as task %s", name, task_id)
    return {
        "applied": True,
        "reason": reason,
        "device": name,
        "task_id": task_id,
        "note": "vManage accepted the request. Call wait_for_task(task_id), "
                "then check_device_health once the device is back.",
    }


@sdwan_tool
async def reset_interface(device: str, interface: str, ctx: Context,
                          confirm: bool = False) -> dict:
    """Bounce one interface on a WAN edge: shut it down and bring it back.

    For a stuck or flapping port, without touching the configuration. Traffic
    on the interface drops for a few seconds; on a transport (VPN 0)
    interface the control connections and tunnels using it drop and
    re-establish. Find the interface name with ``get_interfaces``.

    Args:
        device: Exact hostname, system IP or chassis number of a WAN edge.
        interface: The interface name as ``get_interfaces`` shows it, e.g.
            ``GigabitEthernet1``.
        confirm: Approve the action when the client cannot prompt
            interactively. Ignored when elicitation is available.
    """
    record = await _exact_edge(device)
    name = str(record.get("host-name"))
    system_ip = str(record.get("system-ip") or record.get("deviceId"))

    client = await get_client()
    interfaces = await client.get_data(
        "/dataservice/device/interface", {"deviceId": system_ip}
    )
    row = next((i for i in interfaces
                if str(i.get("ifname", "")).lower() == interface.strip().lower()), None)
    if row is None:
        return {
            "error": "InterfaceNotFound",
            "applied": False,
            "message": f"{name} has no interface named {interface!r}.",
            "interfaces": sorted({str(i.get("ifname")) for i in interfaces
                                  if i.get("ifname")}),
        }
    ifname, vpn = str(row["ifname"]), str(row.get("vpn-id"))

    gate = await require_approval(
        ctx,
        f"Reset interface {ifname} (VPN {vpn}) on {name}? Traffic on it drops "
        "for a few seconds."
        + (" It is a transport interface: the control connections and tunnels "
           "using it drop until it is back." if vpn == "0" else "")
        + " Proceed?",
        confirm,
    )
    if isinstance(gate, mcp_types.InputRequiredResult):
        return gate  # 2026-07-28: client asks the user, then re-calls
    approved, reason = gate
    if not approved:
        return {"applied": False, "reason": reason, "device": name,
                "interface": ifname}

    response = await client.post(
        f"/dataservice/device/tools/reset/interface/{system_ip}",
        {"vpnId": vpn, "ifname": ifname},
    )
    logger.info("Interface %s reset on %s", ifname, name)
    return {
        "applied": True,
        "reason": reason,
        "device": name,
        "interface": ifname,
        "vpn": vpn,
        "response": response,
        "note": "Check get_interfaces and check_device_health to confirm the "
                "interface and its tunnels came back.",
    }
