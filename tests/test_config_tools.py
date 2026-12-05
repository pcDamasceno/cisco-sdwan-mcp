"""
Tests for the guarded write tools.

The point of these tests is the *gate*, not the payload: a write must not
reach vManage unless a human approved it, and a client that cannot prompt must
not be treated as approval.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult

from cisco_sdwan_mcp.mcp import mcp
from tests.sample_data import DEVICE_TEMPLATES, VSMART_POLICIES

# Write tools register on import; the server only imports this module when
# SDWAN_ENABLE_WRITES is true.
import cisco_sdwan_mcp.tools.config_tools  # noqa: F401

ATTACH_PATH = "/dataservice/template/device/config/attachfeature"
INPUT_PATH = "/dataservice/template/device/config/input"
ACTIVATE_PATH = "/dataservice/template/policy/vsmart/activate/pol-002"

DEVICE_VARIABLES = [
    {"csv-deviceId": "C8K-AAAA-0001", "csv-host-name": "BR1-EDGE1",
     "csv-status": "complete", "//system/host-name": "BR1-EDGE1"}
]

WRITE_ROUTES = {
    "/dataservice/template/device": {"data": DEVICE_TEMPLATES},
    # What vManage holds now for the device: only the host name differs.
    INPUT_PATH: {"data": [{**DEVICE_VARIABLES[0], "//system/host-name": "BR1-OLD"}]},
    "/dataservice/template/policy/vsmart": {"data": VSMART_POLICIES},
    # attach_device_template consults the WAN-edge inventory to refuse
    # config-group-managed targets; none of these devices are.
    "/dataservice/system/device/vedges": {"data": []},
    ATTACH_PATH: {"id": "task-abc"},
    ACTIVATE_PATH: {"id": "task-def"},
    "/dataservice/device/action/status/task-abc": {
        "summary": {"status": "done", "total": 1, "count": 1},
        "data": [{"host-name": "BR1-EDGE1", "status": "Success",
                  "activity": ["Configuration applied"]}],
    },
}


async def call(name: str, args: dict, *, elicit=None, mode: str = "auto"):
    # mode="auto" negotiates MCP 2026-07-28 (approval via InputRequiredResult);
    # mode="legacy" negotiates 2025-11-25 (approval via imperative elicitation).
    async with Client(mcp, elicitation_handler=elicit, mode=mode) as client:
        result = await client.call_tool(name, args)
    if getattr(result, "data", None) is not None:
        return result.data
    return json.loads(result.content[0].text)


async def accept(message, response_type, params, ctx):
    return {"value": True}  # box ticked


async def submit_unticked(message, response_type, params, ctx):
    return {"value": False}  # form submitted, box left unticked


async def decline(message, response_type, params, ctx):
    return ElicitResult(action="decline")


@pytest.fixture
def vmanage(vmanage_factory):
    return vmanage_factory(dict(WRITE_ROUTES))


# ---------------------------------------------------------------------------
# attach_device_template
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_attach_applies_after_the_user_approves(vmanage, mode):
    fake, _ = vmanage

    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES},
        elicit=accept,
        mode=mode,
    )

    assert result["applied"] is True
    assert result["task_id"] == "task-abc"
    body = fake.json_body(ATTACH_PATH)
    assert body["deviceTemplateList"][0]["templateId"] == "tmpl-001"
    assert body["deviceTemplateList"][0]["device"] == DEVICE_VARIABLES


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_attach_does_not_call_vmanage_when_declined(vmanage, mode):
    fake, _ = vmanage

    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES},
        elicit=decline,
        mode=mode,
    )

    assert result["applied"] is False
    assert "Declined" in result["reason"]
    assert ATTACH_PATH not in fake.paths()


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_attach_prompt_shows_the_template_and_the_values_that_change(vmanage, mode):
    # The values come from the model: the user must see them before saying yes.
    prompts = []

    async def read_then_decline(message, response_type, params, ctx):
        prompts.append(message)
        return ElicitResult(action="decline")

    await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES},
        elicit=read_then_decline,
        mode=mode,
    )

    assert "'Branch-C8000V' (tmpl-001)" in prompts[0]
    assert "BR1-EDGE1: //system/host-name: 'BR1-OLD' → 'BR1-EDGE1'" in prompts[0]
    assert "csv-status" not in prompts[0]  # unchanged values are left out


async def test_attach_rejects_an_unknown_template_before_prompting(vmanage):
    fake, _ = vmanage

    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-999", "device_variables": DEVICE_VARIABLES},
        elicit=accept,
    )

    assert result["error"] == "TemplateNotFound"
    assert ATTACH_PATH not in fake.paths()


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_attach_unticked_submission_is_not_approval(vmanage, mode):
    fake, _ = vmanage

    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES},
        elicit=submit_unticked,
        mode=mode,
    )

    assert result["applied"] is False
    assert ATTACH_PATH not in fake.paths()


async def test_attach_confirm_flag_cannot_bypass_an_interactive_client(vmanage):
    fake, _ = vmanage

    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES,
         "confirm": True},
        elicit=decline,
    )

    assert result["applied"] is False
    assert ATTACH_PATH not in fake.paths()


async def test_attach_refuses_when_the_client_cannot_prompt(vmanage):
    fake, _ = vmanage

    # No elicitation handler — the client cannot ask the user.
    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES},
    )

    assert result["applied"] is False
    assert "confirm=True" in result["reason"]
    assert ATTACH_PATH not in fake.paths()


async def test_attach_accepts_the_explicit_confirm_fallback(vmanage):
    fake, _ = vmanage

    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES,
         "confirm": True},
    )

    assert result["applied"] is True
    assert ATTACH_PATH in fake.paths()


async def test_attach_rejects_an_empty_device_list(vmanage):
    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": [], "confirm": True},
    )

    assert result["error"] == "NoDevices"


async def test_attach_refuses_config_group_managed_devices(vmanage_factory):
    routes = dict(WRITE_ROUTES)
    routes["/dataservice/system/device/vedges"] = {
        "data": [{
            "host-name": "BR1-EDGE1",
            "uuid": "C8K-AAAA-0001",
            "managed-by": "Config-Group CG_SITE_1",
            "configOperationMode": "vmanage",
            "device-lock": "Yes",
        }]
    }
    fake, _ = vmanage_factory(routes)

    result = await call(
        "attach_device_template",
        {"template_id": "tmpl-001", "device_variables": DEVICE_VARIABLES,
         "confirm": True},
    )

    assert result["error"] == "ConfigGroupManaged"
    assert result["config_group_managed"] == [
        {"device": "BR1-EDGE1", "uuid": "C8K-AAAA-0001",
         "config_group": "CG_SITE_1"}
    ]
    assert ATTACH_PATH not in fake.paths()


# ---------------------------------------------------------------------------
# activate_vsmart_policy
# ---------------------------------------------------------------------------
async def test_activate_reports_the_policy_it_replaces(vmanage):
    fake, _ = vmanage

    result = await call("activate_vsmart_policy", {"policy_id": "pol-002"},
                        elicit=accept)

    assert result["applied"] is True
    assert result["policy_name"] == "Maintenance-Policy"
    assert result["replaced"] == ["Prod-Central-Policy"]
    assert result["task_id"] == "task-def"
    assert ACTIVATE_PATH in fake.paths()


async def test_activate_unknown_policy_lists_the_real_ones(vmanage):
    fake, _ = vmanage

    result = await call("activate_vsmart_policy", {"policy_id": "nope"},
                        elicit=accept)

    assert result["error"] == "PolicyNotFound"
    assert {p["policyId"] for p in result["known_policies"]} == {"pol-001", "pol-002"}
    assert not any("activate" in p for p in fake.paths())


async def test_activate_reasks_when_the_change_shifts_between_legs(vmanage):
    """2026-07-28 re-runs the tool on the retry leg. If what would be applied
    changed after the user saw the prompt, their "yes" must not carry over."""
    fake, _ = vmanage
    prompts: list[str] = []

    async def approve_then_watch(message, response_type, params, ctx):
        prompts.append(message)
        if len(prompts) == 1:
            # Someone activates another policy while the user is reading.
            policies = [dict(p) for p in VSMART_POLICIES]
            policies.append({"policyId": "pol-003", "policyName": "Hotfix",
                             "isPolicyActivated": True})
            fake.routes["/dataservice/template/policy/vsmart"] = {"data": policies}
        return {"value": True}

    result = await call("activate_vsmart_policy", {"policy_id": "pol-002"},
                        elicit=approve_then_watch)

    assert len(prompts) == 2
    assert "CHANGED" in prompts[1] and "Hotfix" in prompts[1]
    assert result["applied"] is True
    assert "Hotfix" in result["replaced"]


async def test_activate_does_not_call_vmanage_when_declined(vmanage):
    fake, _ = vmanage

    result = await call("activate_vsmart_policy", {"policy_id": "pol-002"},
                        elicit=decline)

    assert result["applied"] is False
    assert ACTIVATE_PATH not in fake.paths()


# ---------------------------------------------------------------------------
# get_task_status
# ---------------------------------------------------------------------------
async def test_get_task_status_summarises_the_task(vmanage):
    result = await call("get_task_status", {"task_id": "task-abc"})

    assert result["status"] == "done"
    assert result["total"] == 1
    assert result["devices"][0]["host-name"] == "BR1-EDGE1"


# ---------------------------------------------------------------------------
# deactivate_vsmart_policy
# ---------------------------------------------------------------------------
DEACTIVATE_PATH = "/dataservice/template/policy/vsmart/deactivate/pol-001"


@pytest.fixture
def with_deactivate(vmanage_factory):
    return vmanage_factory({**WRITE_ROUTES, DEACTIVATE_PATH: {"id": "task-ghi"}})


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_deactivate_applies_to_the_active_policy_after_approval(with_deactivate, mode):
    fake, _ = with_deactivate

    result = await call("deactivate_vsmart_policy", {"policy_id": "pol-001"},
                        elicit=accept, mode=mode)

    assert result["applied"] is True
    assert result["task_id"] == "task-ghi"
    assert DEACTIVATE_PATH in fake.paths()


async def test_deactivate_refuses_an_inactive_policy_and_a_decline(with_deactivate):
    fake, _ = with_deactivate

    inactive = await call("deactivate_vsmart_policy",
                          {"policy_id": "pol-002", "confirm": True})
    declined = await call("deactivate_vsmart_policy", {"policy_id": "pol-001"},
                          elicit=decline)

    assert inactive["error"] == "PolicyNotActive"
    assert declined["applied"] is False
    assert not any("deactivate" in path for path in fake.paths())
