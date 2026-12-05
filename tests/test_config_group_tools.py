"""
Tests for the config-group and feature-profile tools.

Reads mirror what a UX-2.0 controller actually returns (membership reported
as ``managed-by``, parcels nested with ``subparcels``); writes get the same
gate treatment as ``test_config_tools.py`` — nothing may reach vManage
without approval, and every edit must round-trip the untouched fields.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastmcp import Client

from cisco_sdwan_mcp.mcp import mcp
from tests.sample_data import CONFIG_GROUP_ROUTES

# Write tools register on import; the server only imports this module when
# SDWAN_ENABLE_WRITES is true.
import cisco_sdwan_mcp.tools.config_group_write_tools  # noqa: F401

GLOBAL_PARCEL_PATH = (
    "/dataservice/v1/feature-profile/sdwan/system/prof-sys-1/global/parcel-global-1"
)
CLI_PARCEL_PATH = (
    "/dataservice/v1/feature-profile/sdwan/cli/prof-cli-1/config/parcel-cli-1"
)
DEPLOY_PATH = "/dataservice/v1/config-group/cg-0001/device/deploy"


async def call(name: str, args: dict, *, elicit=None, mode: str = "auto"):
    async with Client(mcp, elicitation_handler=elicit, mode=mode) as client:
        result = await client.call_tool(name, args)
    if getattr(result, "data", None) is not None:
        return result.data
    return json.loads(result.content[0].text)


def routes_with_writes():
    """The read routes plus method-aware handlers for the PUT/POST paths."""
    routes = dict(CONFIG_GROUP_ROUTES)

    def parcel_handler(payload):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "PUT":
                return httpx.Response(200, json={"parcelId": payload["parcelId"]})
            return httpx.Response(200, json=payload)
        return handle

    routes[GLOBAL_PARCEL_PATH] = parcel_handler(routes[GLOBAL_PARCEL_PATH])
    routes[CLI_PARCEL_PATH] = parcel_handler(routes[CLI_PARCEL_PATH])
    routes[DEPLOY_PATH] = {"parentTaskId": "task-cg-1"}
    return routes


@pytest.fixture
def vmanage(vmanage_factory):
    return vmanage_factory(routes_with_writes())


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------
async def test_list_config_groups_summarises_profiles(vmanage):
    result = await call("list_config_groups", {})

    assert result["count"] == 2
    group = result["data"][0]
    assert group["name"] == "CG_SITE_1"
    assert group["numberOfDevicesUpToDate"] == 0
    assert {"type": "cli", "name": "CLI_Addon_1", "id": "prof-cli-1"} in group["profiles"]


async def test_get_config_group_resolves_by_name_and_flags_stale_devices(vmanage):
    result = await call("get_config_group", {"group": "cg_site_1"})

    assert result["group"]["id"] == "cg-0001"
    assert result["device_count"] == 1
    assert result["devices_not_up_to_date"] == ["BR1-EDGE1"]
    assert result["devices"][0]["configGroupUpToDate"] == "False"


async def test_get_config_group_unknown_name_lists_known_groups(vmanage):
    result = await call("get_config_group", {"group": "nope"})

    assert "CG_SITE_1" in result["message"]
    assert "CG_SITE_2" in result["message"]


async def test_get_device_config_group_parses_managed_by(vmanage):
    result = await call("get_device_config_group", {"device": "BR1-EDGE1"})

    assert result["managed_by"] == "Config-Group CG_SITE_1"
    assert result["config_group"]["id"] == "cg-0001"
    assert result["membership"]["configGroupUpToDate"] == "False"


async def test_get_device_config_group_reports_unmanaged_devices(vmanage):
    result = await call("get_device_config_group", {"device": "BR2-EDGE1"})

    assert result["config_group"] is None
    assert "not managed by a config group" in result["note"]


async def test_get_config_group_device_variables_filters_by_hostname(vmanage):
    result = await call(
        "get_config_group_device_variables",
        {"group": "CG_SITE_1", "device_ids": ["br1-edge1"]},
    )

    assert result["device_count"] == 1
    assert result["devices"][0]["device-id"] == "C8K-AAAA-0001"

    missing = await call(
        "get_config_group_device_variables",
        {"group": "CG_SITE_1", "device_ids": ["ghost"]},
    )
    assert missing["error"] == "DeviceNotInGroup"


async def test_list_feature_profiles_sweeps_all_types(vmanage):
    result = await call("list_feature_profiles", {})

    names = {p["profileName"] for p in result["data"]}
    assert names == {"SYS_PROF_1", "CLI_Addon_1"}
    assert result["by_type"]["system"] == 1


async def test_get_feature_profile_builds_parcel_paths(vmanage):
    result = await call(
        "get_feature_profile",
        {"profile_type": "system", "profile_id": "prof-sys-1"},
    )

    assert result["profile"]["profileName"] == "SYS_PROF_1"
    assert result["parcels"] == [{
        "parcelType": "global", "parcelId": "parcel-global-1",
        "parcelPath": "global", "name": "GLOBAL_1",
    }]


async def test_get_feature_profile_reads_a_policy_object_profile(vmanage_factory):
    # vManage 20.18 answers HTTP 400 "Invalid Query Param details" for this type.
    def policy_objects(request: httpx.Request) -> httpx.Response:
        if "details" in request.url.params:
            return httpx.Response(400, json={"error": {"message": "Invalid Query Param details"}})
        return httpx.Response(200, json={
            "profileName": "Default_Policy_Object_Profile",
            "associatedProfileParcels": [
                {"parcelId": "p-1", "parcelType": "app-list", "payload": {"name": "Apps"}}],
        })

    vmanage_factory({
        "/dataservice/v1/feature-profile/sdwan/policy-object/prof-po-1": policy_objects})

    result = await call(
        "get_feature_profile",
        {"profile_type": "policy-object", "profile_id": "prof-po-1"},
    )

    assert result["parcels"] == [{
        "parcelType": "app-list", "parcelId": "p-1", "parcelPath": "app-list", "name": "Apps"}]


async def test_get_parcel_returns_the_payload(vmanage):
    result = await call("get_parcel", {
        "profile_type": "system", "profile_id": "prof-sys-1",
        "parcel_path": "global", "parcel_id": "parcel-global-1",
    })

    data = result["parcel"]["payload"]["data"]
    assert data["services_global"]["services_ip"][
        "servicesGlobalServicesIpCdp"]["optionType"] == "default"


async def test_get_device_running_config_resolves_hostname(vmanage):
    result = await call("get_device_running_config", {"device": "BR1-EDGE1"})

    assert result["uuid"] == "C8K-AAAA-0001"
    assert "host-name BR1-EDGE1" in result["running_config"]


# ---------------------------------------------------------------------------
# update_parcel
# ---------------------------------------------------------------------------
CDP_UPDATE = {
    "services_global.services_ip.servicesGlobalServicesIpCdp":
        {"optionType": "global", "value": True},
}


async def test_update_parcel_round_trips_untouched_fields(vmanage):
    fake, _ = vmanage

    result = await call("update_parcel", {
        "profile_type": "system", "profile_id": "prof-sys-1",
        "parcel_path": "global", "parcel_id": "parcel-global-1",
        "updates": CDP_UPDATE, "confirm": True,
    })

    assert result["applied"] is True
    assert result["changes"][0]["before"] == {"optionType": "default", "value": True}
    body = fake.json_body(GLOBAL_PARCEL_PATH)
    assert body["name"] == "GLOBAL_1"
    assert body["data"]["services_global"]["services_ip"][
        "servicesGlobalServicesIpCdp"] == {"optionType": "global", "value": True}


async def test_update_parcel_refuses_without_approval(vmanage):
    fake, _ = vmanage

    result = await call("update_parcel", {
        "profile_type": "system", "profile_id": "prof-sys-1",
        "parcel_path": "global", "parcel_id": "parcel-global-1",
        "updates": CDP_UPDATE,
    })

    assert result["applied"] is False
    put = fake.last_request_for(GLOBAL_PARCEL_PATH)
    assert put is not None and put.method == "GET"


async def test_update_parcel_rejects_a_typo_path_before_prompting(vmanage):
    fake, _ = vmanage

    result = await call("update_parcel", {
        "profile_type": "system", "profile_id": "prof-sys-1",
        "parcel_path": "global", "parcel_id": "parcel-global-1",
        "updates": {"services_global.nope.cdp": True}, "confirm": True,
    })

    assert result["error"] == "InvalidUpdatePath"
    assert "services_ip" in result["message"]  # suggests the real keys
    put = fake.last_request_for(GLOBAL_PARCEL_PATH)
    assert put.method == "GET"


# ---------------------------------------------------------------------------
# update_cli_addon_config
# ---------------------------------------------------------------------------
CDP_CLI = "interface GigabitEthernet6\n cdp enable"


async def test_update_cli_addon_appends_and_returns_a_diff(vmanage):
    fake, _ = vmanage

    result = await call("update_cli_addon_config", {
        "profile_id": "CLI_Addon_1", "config": CDP_CLI, "confirm": True,
    })

    assert result["applied"] is True
    assert result["parcel_id"] == "parcel-cli-1"  # auto-discovered
    assert "+ cdp enable" in result["diff"]
    body = fake.json_body(CLI_PARCEL_PATH)
    assert body["data"]["config"] == (
        "ip name-server 192.0.2.53\ninterface GigabitEthernet6\n cdp enable\n"
    )


async def test_update_cli_addon_replace_mode_drops_old_lines(vmanage):
    fake, _ = vmanage

    result = await call("update_cli_addon_config", {
        "profile_id": "prof-cli-1", "config": CDP_CLI,
        "mode": "replace", "confirm": True,
    })

    assert result["applied"] is True
    assert "-ip name-server 192.0.2.53" in result["diff"]
    assert fake.json_body(CLI_PARCEL_PATH)["data"]["config"] == CDP_CLI


async def test_update_cli_addon_refuses_without_approval(vmanage):
    fake, _ = vmanage

    result = await call("update_cli_addon_config", {
        "profile_id": "prof-cli-1", "config": CDP_CLI,
    })

    assert result["applied"] is False
    assert "cdp enable" in result["diff"]  # the human still sees the proposal
    put = fake.last_request_for(CLI_PARCEL_PATH)
    assert put.method == "GET"


# ---------------------------------------------------------------------------
# deploy_config_group
# ---------------------------------------------------------------------------
async def test_deploy_resolves_hostnames_and_returns_the_parent_task(vmanage):
    fake, _ = vmanage

    result = await call("deploy_config_group", {
        "group": "CG_SITE_1", "device_ids": ["BR1-EDGE1"], "confirm": True,
    })

    assert result["applied"] is True
    assert result["task_id"] == "task-cg-1"
    assert fake.json_body(DEPLOY_PATH) == {"devices": [{"id": "C8K-AAAA-0001"}]}


async def test_deploy_refuses_devices_outside_the_group(vmanage):
    fake, _ = vmanage

    result = await call("deploy_config_group", {
        "group": "CG_SITE_1", "device_ids": ["BR2-EDGE1"], "confirm": True,
    })

    assert result["error"] == "DeviceNotInGroup"
    assert DEPLOY_PATH not in fake.paths()


async def test_deploy_requires_an_explicit_device_list(vmanage):
    fake, _ = vmanage

    result = await call("deploy_config_group", {
        "group": "CG_SITE_1", "device_ids": [], "confirm": True,
    })

    assert result["error"] == "NoDevices"
    assert DEPLOY_PATH not in fake.paths()


async def test_deploy_refuses_without_approval(vmanage):
    fake, _ = vmanage

    result = await call("deploy_config_group", {
        "group": "CG_SITE_1", "device_ids": ["BR1-EDGE1"],
    })

    assert result["applied"] is False
    assert DEPLOY_PATH not in fake.paths()


# ---------------------------------------------------------------------------
# update_config_group_device_variables
# ---------------------------------------------------------------------------
VARIABLES_PATH = "/dataservice/v1/config-group/cg-0001/device/variables"
SET_VARIABLES = "update_config_group_device_variables"


async def test_update_device_variables_sends_the_whole_list_back(vmanage):
    fake, _ = vmanage

    result = await call(SET_VARIABLES, {
        "group": "CG_SITE_1", "device": "BR1-EDGE1",
        "updates": {"host_name": "BR1-EDGE1-NEW"}, "confirm": True,
    })

    assert result["applied"] is True
    assert result["changes"] == [
        {"name": "host_name", "old": "BR1-EDGE1", "new": "BR1-EDGE1-NEW"}]
    assert fake.json_body(VARIABLES_PATH) == {
        "solution": "sdwan",
        "devices": [{
            "device-id": "C8K-AAAA-0001",
            "variables": [
                {"name": "system_ip", "value": "10.0.0.11"},  # untouched, kept
                {"name": "host_name", "value": "BR1-EDGE1-NEW"},
            ],
        }],
    }


async def test_update_device_variables_refuses_typos_no_ops_and_no_approval(vmanage):
    fake, _ = vmanage
    target = {"group": "CG_SITE_1", "device": "BR1-EDGE1"}

    typo = await call(SET_VARIABLES, {
        **target, "updates": {"hostname": "x"}, "confirm": True})
    same = await call(SET_VARIABLES, {
        **target, "updates": {"host_name": "BR1-EDGE1"}, "confirm": True})
    unapproved = await call(SET_VARIABLES, {
        **target, "updates": {"host_name": "x"}})
    stranger = await call(SET_VARIABLES, {
        "group": "CG_SITE_1", "device": "BR2-EDGE1",
        "updates": {"host_name": "x"}, "confirm": True})

    assert typo["error"] == "UnknownVariable" and "host_name" in typo["variables"]
    assert same["applied"] is False and unapproved["applied"] is False
    assert stranger["error"] == "DeviceNotInGroup"
    assert not [r for r in fake.requests
                if r.url.path == VARIABLES_PATH and r.method == "PUT"]


# ---------------------------------------------------------------------------
# An edit made in vManage while the approval prompt was open
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("tool, args, path", [
    ("update_parcel", {"profile_type": "system", "profile_id": "prof-sys-1",
                       "parcel_path": "global", "parcel_id": "parcel-global-1",
                       "updates": CDP_UPDATE}, GLOBAL_PARCEL_PATH),
    ("update_cli_addon_config", {"profile_id": "prof-cli-1", "config": CDP_CLI},
     CLI_PARCEL_PATH),
    (SET_VARIABLES, {"group": "CG_SITE_1", "device": "BR1-EDGE1",
                     "updates": {"host_name": "x"}}, VARIABLES_PATH),
])
async def test_an_edit_made_while_the_prompt_was_open_is_not_overwritten(
        vmanage, tool, args, path):
    fake, _ = vmanage

    async def approve_after_a_colleague_edits(message, response_type, params, ctx):
        # An older client waits inside the tool call here. Meanwhile someone
        # saves the same object in the vManage UI.
        fake.routes[path] = {"payload": {"name": "theirs", "data": {}}, "devices": []}
        return {"value": True}

    result = await call(tool, args, elicit=approve_after_a_colleague_edits, mode="legacy")

    assert result["applied"] is False
    assert "changed in vManage" in result["reason"]
    assert not [r for r in fake.requests if r.url.path == path and r.method == "PUT"]
