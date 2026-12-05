"""
Configuration groups and feature profiles — read-only.

Config groups are the UX-2.0 successor to device templates: a group bundles
feature profiles (system, transport, service, cli, policy-object), each
profile holds *parcels* (the actual configuration payloads), and devices are
associated with exactly one group. On controllers that use them, the classic
template endpoints report nothing useful — these tools are how intended
configuration is inspected on such a fabric.

The write-side counterparts (``update_parcel``, ``update_cli_addon_config``,
``deploy_config_group``) live in ``config_group_write_tools.py`` and are
registered only when ``SDWAN_ENABLE_WRITES=true``.

vManage reports config-group membership on the WAN-edge inventory as
``"managed-by": "Config-Group <name>"`` — there is no ``configGroupName``
field — so that is the key everything here (and the template guardrail in
``config_tools.py``) matches on.
"""

from __future__ import annotations

from typing import Any

from cisco_sdwan_mcp.sdwan.client import get_client
from cisco_sdwan_mcp.sdwan.errors import SDWANError
from cisco_sdwan_mcp.sdwan.formatting import (
    CONFIG_GROUP_MEMBER_FIELDS,
    DEFAULT_LIMIT,
    FEATURE_PROFILE_FIELDS,
    envelope,
    match_device,
    project,
)
from cisco_sdwan_mcp.tools._helpers import DEVICE_PATH, sdwan_tool

CONFIG_GROUP_PATH = "/dataservice/v1/config-group"
FEATURE_PROFILE_BASE = "/dataservice/v1/feature-profile/sdwan"
VEDGE_INVENTORY_PATH = "/dataservice/system/device/vedges"

#: Profile types a config group is built from. The API accepts other types on
#: newer solutions; these five are what ``list_feature_profiles`` sweeps when
#: no type is given.
KNOWN_PROFILE_TYPES = ("system", "transport", "service", "cli", "policy-object")

MANAGED_BY_PREFIX = "config-group "


def config_group_name_from(managed_by: Any) -> str | None:
    """Extract the group name from a ``managed-by`` value, or ``None``."""
    text = str(managed_by or "").strip()
    if text.lower().startswith(MANAGED_BY_PREFIX):
        return text[len(MANAGED_BY_PREFIX):].strip() or None
    return None


def group_summary(group: dict) -> dict:
    """The fields of a config-group record worth showing by default."""
    return {
        "name": group.get("name"),
        "id": group.get("id"),
        "description": group.get("description"),
        "solution": group.get("solution"),
        "numberOfDevices": group.get("numberOfDevices"),
        "numberOfDevicesUpToDate": group.get("numberOfDevicesUpToDate"),
        "version": group.get("version"),
        "profiles": [
            {"type": p.get("type"), "name": p.get("name"), "id": p.get("id")}
            for p in group.get("profiles") or []
        ],
    }


async def resolve_config_group(client: Any, group: str) -> dict:
    """Find a config group by ID or name; raise with the known ones if absent."""
    groups = await client.get_data(CONFIG_GROUP_PATH)
    wanted = group.strip().lower()
    for record in groups:
        if wanted in (str(record.get("id", "")).lower(),
                      str(record.get("name", "")).lower()):
            return record
    known = ", ".join(sorted(str(g.get("name")) for g in groups)) or "none"
    raise SDWANError(f"No config group matches {group!r}. Known groups: {known}")


def parcel_tree(parcels: list | None, parent_path: str = "",
                parent_id: str = "") -> list[dict]:
    """Flatten vManage's parcel nesting into nodes with a ready-to-use path.

    Each node carries ``parcelPath`` — the URL segment (with parent parcel IDs
    interleaved, e.g. ``lan/vpn/<vpnParcelId>/interface/ethernet``) that
    ``get_parcel`` / ``update_parcel`` take verbatim. Building it here spares
    the model from reverse-engineering vManage's nested-parcel URL scheme.
    """
    tree = []
    for parcel in parcels or []:
        if not isinstance(parcel, dict):
            continue
        parcel_type = str(parcel.get("parcelType", ""))
        if parent_path:
            # A subparcel's parcelType repeats the parent's prefix when it is a
            # child ("lan/vpn/interface/ethernet") but not when it is an
            # association ("routing/ospf"). Either way the URL interleaves the
            # parent parcel ID between the two.
            relative = (parcel_type[len(parent_path):]
                        if parcel_type.startswith(parent_path + "/")
                        else "/" + parcel_type)
            path = f"{parent_path}/{parent_id}{relative}"
        else:
            path = parcel_type
        payload = parcel.get("payload") or {}
        node = {
            "parcelType": parcel_type,
            "parcelId": parcel.get("parcelId"),
            "parcelPath": path,
            "name": payload.get("name"),
        }
        subparcels = parcel_tree(parcel.get("subparcels"), parcel_type,
                                 str(parcel.get("parcelId")))
        if subparcels:
            node["subparcels"] = subparcels
        tree.append(node)
    return tree


def find_member(members: list[dict], identifier: str) -> dict | None:
    """The group member matching a UUID, hostname or device IP, or ``None``.

    Associate records carry the UUID as "id", a field match_device does not
    know about.
    """
    wanted = identifier.strip().lower()
    return next(
        (m for m in members
         if str(m.get("id", "")).lower() == wanted or match_device(m, identifier)),
        None,
    )


async def find_vedge_record(client: Any, device: str) -> dict | None:
    """Match a WAN-edge inventory record by hostname, UUID, IP or system IP."""
    records = await client.get_data(VEDGE_INVENTORY_PATH)
    for record in records:
        if match_device(record, device) or (
            str(record.get("configuredSystemIP", "")).strip().lower()
            == device.strip().lower()
        ):
            return record
    return None


# ---------------------------------------------------------------------------
# Config groups
# ---------------------------------------------------------------------------
@sdwan_tool
async def list_config_groups(detailed: bool = False,
                             limit: int = DEFAULT_LIMIT) -> dict:
    """List config groups: profiles, device counts and up-to-date state.

    A device count above ``numberOfDevicesUpToDate`` means edited profiles
    have not been deployed yet. Use ``get_config_group`` for the member
    devices and ``get_feature_profile`` to open a profile.

    Args:
        detailed: Return every field vManage reports.
        limit: Maximum groups to return.
    """
    client = await get_client()
    groups = await client.get_data(CONFIG_GROUP_PATH)

    records = groups if detailed else [group_summary(g) for g in groups]
    return envelope(records, limit=limit)


@sdwan_tool
async def get_config_group(group: str, detailed: bool = False) -> dict:
    """Get one config group with its profiles and associated devices.

    Args:
        group: The config group's name or ID.
        detailed: Return every field vManage reports for group and members.
    """
    client = await get_client()
    record = await resolve_config_group(client, group)

    associated = await client.get(
        f"{CONFIG_GROUP_PATH}/{record.get('id')}/device/associate"
    )
    members = associated.get("devices", []) if isinstance(associated, dict) else []
    not_up_to_date = [
        d.get("host-name") for d in members
        if isinstance(d, dict)
        and str(d.get("configGroupUpToDate", "")).lower() != "true"
    ]

    return {
        "group": record if detailed else group_summary(record),
        "device_count": len(members),
        "devices_not_up_to_date": not_up_to_date,
        "devices": members if detailed else project(
            [d for d in members if isinstance(d, dict)],
            CONFIG_GROUP_MEMBER_FIELDS,
        ),
    }


@sdwan_tool
async def get_device_config_group(device: str) -> dict:
    """Report which config group manages a device, if any.

    Answers "may I template this device?" as much as "where is its config":
    a device managed by a config group must be changed through that group's
    feature profiles and ``deploy_config_group`` — attaching a device template
    to it would fight the group for ownership.

    Args:
        device: Hostname, system IP, device IP or chassis/UUID.
    """
    client = await get_client()
    record = await find_vedge_record(client, device)
    if record is None:
        records = await client.get_data(VEDGE_INVENTORY_PATH)
        known = sorted(str(r.get("host-name")) for r in records if r.get("host-name"))
        return {
            "error": "DeviceNotFound",
            "message": f"No WAN edge in the inventory matches {device!r}.",
            "known_devices": known[:25],
        }

    managed_by = record.get("managed-by")
    group_name = config_group_name_from(managed_by)
    result: dict[str, Any] = {
        "device": record.get("host-name"),
        "uuid": record.get("uuid") or record.get("chasisNumber"),
        "managed_by": managed_by,
        "config_operation_mode": record.get("configOperationMode"),
        "device_lock": record.get("device-lock"),
        "config_status": record.get("configStatusMessage"),
        "config_group": None,
    }

    if group_name is None:
        result["note"] = (
            "This device is not managed by a config group"
            + (f" (template: {record['template']})." if record.get("template")
               else ".")
        )
        return result

    group = await resolve_config_group(client, group_name)
    associated = await client.get(
        f"{CONFIG_GROUP_PATH}/{group.get('id')}/device/associate"
    )
    member = find_member(
        [m for m in (associated or {}).get("devices", []) if isinstance(m, dict)],
        str(result["uuid"]),
    )
    result["config_group"] = group_summary(group)
    result["membership"] = None if member is None else {
        key: member.get(key)
        for key in ("configGroupUpToDate", "configStatusMessage",
                    "isDeployable", "device-lock", "tags")
        if member.get(key) is not None
    }
    return result


@sdwan_tool
async def get_config_group_device_variables(
    group: str, device_ids: list[str] | None = None
) -> dict:
    """Show the per-device variable values a config group resolves to.

    The config-group twin of ``get_template_input_variables``: these are the
    values (system IP, hostname, interface addressing, BGP neighbors, …) that
    fill the profiles' variables when the group is deployed. Review them here
    before calling ``deploy_config_group``.

    Args:
        group: The config group's name or ID.
        device_ids: Restrict to these devices (UUID, hostname or device IP).
            Empty means every associated device.
    """
    client = await get_client()
    record = await resolve_config_group(client, group)
    group_id = record.get("id")

    payload = await client.get(f"{CONFIG_GROUP_PATH}/{group_id}/device/variables")
    devices = payload.get("devices", []) if isinstance(payload, dict) else []

    if device_ids:
        associated = await client.get(
            f"{CONFIG_GROUP_PATH}/{group_id}/device/associate"
        )
        members = [m for m in (associated or {}).get("devices", [])
                   if isinstance(m, dict)]
        wanted_uuids = set()
        unmatched = []
        for identifier in device_ids:
            member = find_member(members, identifier)
            if member is None:
                unmatched.append(identifier)
            else:
                wanted_uuids.add(str(member.get("id")))
        if unmatched:
            return {
                "error": "DeviceNotInGroup",
                "message": f"Not associated with {record.get('name')!r}: "
                           f"{', '.join(unmatched)}.",
                "members": [{"id": m.get("id"), "host-name": m.get("host-name")}
                            for m in members],
            }
        devices = [d for d in devices
                   if str(d.get("device-id")) in wanted_uuids]

    return {
        "group": record.get("name"),
        "group_id": group_id,
        "family": payload.get("family") if isinstance(payload, dict) else None,
        "device_count": len(devices),
        "devices": devices,
    }


# ---------------------------------------------------------------------------
# Feature profiles and parcels
# ---------------------------------------------------------------------------
@sdwan_tool
async def list_feature_profiles(profile_type: str = "",
                                limit: int = DEFAULT_LIMIT) -> dict:
    """List feature profiles — the building blocks of config groups.

    Args:
        profile_type: One of "system", "transport", "service", "cli" or
            "policy-object". Empty sweeps all five.
        limit: Maximum profiles to return per type.
    """
    client = await get_client()
    types = ([profile_type.strip().lower()] if profile_type.strip()
             else list(KNOWN_PROFILE_TYPES))

    profiles: list[dict] = []
    errors: dict[str, str] = {}
    for ptype in types:
        try:
            records = await client.get_data(f"{FEATURE_PROFILE_BASE}/{ptype}")
        except SDWANError as exc:
            # On a sweep a type unsupported by this controller is a data
            # point, not a failure; a single explicit type still errors.
            if profile_type.strip():
                raise
            errors[ptype] = str(exc)
            continue
        profiles.extend(project(records, FEATURE_PROFILE_FIELDS))

    return envelope(
        profiles,
        limit=limit,
        by_type={t: sum(1 for p in profiles if p.get("profileType") == t)
                 for t in types},
        **({"type_errors": errors} if errors else {}),
    )


@sdwan_tool
async def get_feature_profile(profile_type: str, profile_id: str,
                              detailed: bool = False) -> dict:
    """Get one feature profile's parcel tree.

    Every parcel node includes ``parcelPath`` — pass it verbatim (with the
    node's ``parcelId``) to ``get_parcel``, ``get_parcel_schema`` or
    ``update_parcel``.

    Args:
        profile_type: "system", "transport", "service", "cli" or
            "policy-object".
        profile_id: The profile's ID, from ``list_feature_profiles`` or a
            config group's ``profiles`` list.
        detailed: Return the raw response, including full parcel payloads.
    """
    client = await get_client()
    ptype = profile_type.strip().lower()
    payload = await client.get(
        f"{FEATURE_PROFILE_BASE}/{ptype}/{profile_id}",
        # policy-object profiles reject the parameter (HTTP 400 on 20.18) and
        # list their parcels without it.
        params=None if ptype == "policy-object" else {"details": "true"},
    )
    if detailed or not isinstance(payload, dict):
        return {"profile": payload}

    return {
        "profile": {
            key: payload.get(key)
            for key in ("profileId", "profileName", "profileType", "solution",
                        "description", "profileParcelCount")
            if payload.get(key) is not None
        },
        "parcels": parcel_tree(payload.get("associatedProfileParcels")),
    }


@sdwan_tool
async def get_parcel(profile_type: str, profile_id: str,
                     parcel_path: str, parcel_id: str) -> dict:
    """Get one parcel's payload — the actual configuration values.

    Args:
        profile_type: "system", "transport", "service", "cli" or
            "policy-object".
        profile_id: The feature profile's ID.
        parcel_path: The parcel's ``parcelPath`` from ``get_feature_profile``
            — e.g. "global", "config", or for nested parcels the path with the
            parent's parcel ID interleaved, like
            "lan/vpn/<vpnParcelId>/interface/ethernet".
        parcel_id: The parcel's ID.
    """
    client = await get_client()
    path = parcel_path.strip().strip("/")
    payload = await client.get(
        f"{FEATURE_PROFILE_BASE}/{profile_type.strip().lower()}/{profile_id}"
        f"/{path}/{parcel_id}"
    )
    return {"parcel": payload}


@sdwan_tool
async def get_parcel_schema(profile_type: str, parcel_path: str,
                            schema_type: str = "post") -> dict:
    """Get the JSON schema for a parcel type — every knob it can hold.

    Consult this before editing: it settles which parcel a setting lives in
    (e.g. CDP is ``servicesGlobalServicesIpCdp`` in the system profile's
    ``global`` parcel, not in an interface parcel) and the exact
    ``{"optionType": ..., "value": ...}`` shape each field takes.

    Args:
        profile_type: "system", "transport", "service", "cli" or
            "policy-object".
        parcel_path: The parcel type's path relative to the profile, e.g.
            "global", "config" or "lan/vpn/interface/ethernet" — no parcel IDs
            here, the schema describes the type itself.
        schema_type: vManage schema flavor; "post" describes the write payload.
    """
    client = await get_client()
    path = parcel_path.strip().strip("/")
    payload = await client.get(
        f"{FEATURE_PROFILE_BASE}/{profile_type.strip().lower()}/{path}/schema",
        params={"schemaType": schema_type},
    )
    return {"schema": payload}


# ---------------------------------------------------------------------------
# Running configuration
# ---------------------------------------------------------------------------
@sdwan_tool
async def get_device_running_config(device: str) -> dict:
    """Fetch the configuration currently running on a device.

    This is the device's own view, straight from vManage's config database —
    use it before and after a deploy to diff what actually changed.

    Args:
        device: Hostname, system IP or chassis/UUID.
    """
    client = await get_client()

    uuid = None
    hostname = None
    for record in await client.get_data(DEVICE_PATH):
        if match_device(record, device):
            uuid = record.get("uuid") or record.get("chasisNumber")
            hostname = record.get("host-name")
            break
    if uuid is None:
        # Offline devices are absent from /device but present in the inventory.
        record = await find_vedge_record(client, device)
        if record is not None:
            uuid = record.get("uuid") or record.get("chasisNumber")
            hostname = record.get("host-name")
    if uuid is None:
        raise SDWANError(f"No device matches {device!r}.")

    payload = await client.get(f"/dataservice/template/config/running/{uuid}")
    config = payload.get("config") if isinstance(payload, dict) else payload
    return {"device": hostname, "uuid": uuid, "running_config": config}
