"""
Tests for the guarded device actions (reboot, interface reset).

As with the other writes, the point is the gate and the target: nothing is
sent without approval, and never to a device the user did not name exactly.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult

from cisco_sdwan_mcp.mcp import mcp
from tests.sample_data import READ_ROUTES

import cisco_sdwan_mcp.tools.device_action_tools  # noqa: F401  registers on import

REBOOT_PATH = "/dataservice/device/action/reboot"
RESET_PATH = "/dataservice/device/tools/reset/interface/10.0.0.11"
INTERFACES = [
    {"ifname": "GigabitEthernet1", "vpn-id": "0"},
    {"ifname": "GigabitEthernet3", "vpn-id": "1"},
]
ACCEPT = {"value": True}
DECLINE = ElicitResult(action="decline")


@pytest.fixture
def vmanage(vmanage_factory):
    return vmanage_factory({
        **READ_ROUTES,
        "/dataservice/device/interface": {"data": INTERFACES},
        REBOOT_PATH: {"id": "reboot-1"},
        RESET_PATH: {},
    })


def answering(answer, seen: list | None = None):
    async def handler(message, response_type, params, ctx):
        if seen is not None:
            seen.append(message)
        return answer
    return handler


async def call(name: str, args: dict, *, elicit=None, mode: str = "auto"):
    async with Client(mcp, elicitation_handler=elicit, mode=mode) as client:
        result = await client.call_tool(name, args)
    if getattr(result, "data", None) is not None:
        return result.data
    return json.loads(result.content[0].text)


# ---------------------------------------------------------------------------
# reboot_device
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_reboot_is_sent_after_the_user_approves(vmanage, mode):
    fake, _ = vmanage
    seen: list = []

    result = await call("reboot_device", {"device": "br1-edge1"},
                        elicit=answering(ACCEPT, seen), mode=mode)

    assert result["applied"] is True
    assert result["task_id"] == "reboot-1"
    assert fake.json_body(REBOOT_PATH) == {
        "action": "reboot",
        "deviceType": "vedge",
        "devices": [{"deviceIP": "10.0.0.11", "deviceId": "C8K-AAAA-0001"}],
    }
    assert "BR1-EDGE1" in seen[0]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_reboot_is_not_sent_when_declined(vmanage, mode):
    fake, _ = vmanage

    result = await call("reboot_device", {"device": "BR1-EDGE1"},
                        elicit=answering(DECLINE), mode=mode)

    assert result["applied"] is False
    assert REBOOT_PATH not in fake.paths()


@pytest.mark.parametrize("device, error", [
    ("br1-edge", "DeviceNotFound"),  # a near miss is never offered as a pick
    ("VSMART1", "SDWANError"),       # controllers are out of scope
    ("BR2-EDGE1", "Unreachable"),
])
async def test_reboot_refuses_before_asking(vmanage, device, error):
    fake, _ = vmanage
    seen: list = []

    result = await call("reboot_device", {"device": device, "confirm": True},
                        elicit=answering(ACCEPT, seen))

    assert result["error"] == error
    assert seen == []
    assert REBOOT_PATH not in fake.paths()


# ---------------------------------------------------------------------------
# reset_interface
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_reset_interface_sends_the_interface_and_its_vpn(vmanage, mode):
    fake, _ = vmanage
    seen: list = []

    result = await call("reset_interface",
                        {"device": "BR1-EDGE1", "interface": "gigabitethernet1"},
                        elicit=answering(ACCEPT, seen), mode=mode)

    assert result["applied"] is True
    assert fake.json_body(RESET_PATH) == {"vpnId": "0", "ifname": "GigabitEthernet1"}
    assert "transport interface" in seen[0]


async def test_reset_interface_refuses_unknown_interfaces_and_a_decline(vmanage):
    fake, _ = vmanage

    unknown = await call("reset_interface", {
        "device": "BR1-EDGE1", "interface": "Gi9", "confirm": True})
    declined = await call("reset_interface", {
        "device": "BR1-EDGE1", "interface": "GigabitEthernet3"},
        elicit=answering(DECLINE))

    assert unknown["error"] == "InterfaceNotFound"
    assert "GigabitEthernet1" in unknown["interfaces"]
    assert declined["applied"] is False
    assert RESET_PATH not in fake.paths()
