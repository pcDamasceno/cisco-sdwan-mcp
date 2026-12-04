"""
Tests for the device picker: an identifier that matches nothing exactly makes
the tool ask the user to choose, on both MCP protocol eras, and never guess.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult

from cisco_sdwan_mcp.mcp import mcp
from cisco_sdwan_mcp.tools._device_picker import device_candidates
from tests.sample_data import DEVICES, READ_ROUTES

import cisco_sdwan_mcp.tools  # noqa: F401

CONTROL_PATH = "/dataservice/device/control/connections"


async def call(name: str, args: dict, *, elicit=None, mode: str = "auto"):
    async with Client(mcp, elicitation_handler=elicit, mode=mode) as client:
        result = await client.call_tool(name, args)
    if getattr(result, "data", None) is not None:
        return result.data
    return json.loads(result.content[0].text)


@pytest.fixture
def vmanage(vmanage_factory):
    return vmanage_factory(dict(READ_ROUTES))


def choose(system_ip: str, seen: list | None = None):
    async def handler(message, response_type, params, ctx):
        if seen is not None:
            seen.append((message, params))
        return {"value": system_ip}
    return handler


# ---------------------------------------------------------------------------
# Candidate ranking
# ---------------------------------------------------------------------------
def test_candidates_prefer_substring_matches():
    names = [c["host-name"] for c in device_candidates(DEVICES, "br1")]
    assert names[0] == "BR1-EDGE1"


def test_candidates_match_a_system_ip_prefix():
    ips = {c["system-ip"] for c in device_candidates(DEVICES, "10.0.0.1")}
    assert {"10.0.0.11", "10.0.0.12"} <= ips


def test_candidates_ignore_unrelated_names():
    assert device_candidates(DEVICES, "GHOST") == []


# ---------------------------------------------------------------------------
# Through a real tool call
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_picking_a_device_continues_the_same_call(vmanage, mode):
    fake, _ = vmanage
    seen: list = []

    result = await call("get_control_connections", {"device": "br1-edge"},
                        elicit=choose("10.0.0.11", seen), mode=mode)

    assert result["system_ip"] == "10.0.0.11"
    assert fake.last_request_for(CONTROL_PATH).url.params["deviceId"] == "10.0.0.11"
    message, _ = seen[0]
    assert "br1-edge" in message


async def test_options_are_labelled_with_ip_site_and_type(vmanage):
    seen: list = []

    await call("get_control_connections", {"device": "edge1"},
               elicit=choose("10.0.0.12", seen))

    _, params = seen[0]
    schema = params.requested_schema["properties"]["value"]
    titles = {o["const"]: o["title"] for o in schema["oneOf"]}
    assert titles["10.0.0.11"].startswith("BR1-EDGE1 (10.0.0.11, site 1001")
    assert "BR2-EDGE1" in titles["10.0.0.12"]


async def test_a_single_close_match_is_still_asked_not_assumed(vmanage):
    fake, _ = vmanage

    result = await call("get_control_connections", {"device": "vsmart"})

    # No handler → cannot ask → the call fails instead of picking VSMART1.
    assert result["error"] == "DeviceNotFound"
    assert "Did you mean: VSMART1" in result["message"]
    assert CONTROL_PATH not in fake.paths()


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_declining_the_pick_fails_cleanly(vmanage, mode):
    fake, _ = vmanage

    async def decline(message, response_type, params, ctx):
        return ElicitResult(action="decline")

    result = await call("get_control_connections", {"device": "br1"},
                        elicit=decline, mode=mode)

    assert result["error"] == "DeviceNotFound"
    assert "No device was selected" in result["message"]
    assert CONTROL_PATH not in fake.paths()


async def test_an_exact_match_never_prompts(vmanage):
    seen: list = []

    result = await call("get_control_connections", {"device": "br1-edge1"},
                        elicit=choose("10.0.0.12", seen))

    assert seen == []
    assert result["system_ip"] == "10.0.0.11"


async def test_no_plausible_candidate_does_not_prompt(vmanage):
    seen: list = []

    result = await call("get_control_connections", {"device": "GHOST"},
                        elicit=choose("10.0.0.11", seen))

    assert seen == []
    assert result["error"] == "DeviceNotFound"


async def test_get_device_uses_the_picker_too(vmanage):
    result = await call("get_device", {"device": "br2"}, elicit=choose("10.0.0.12"))

    assert result["device"]["host-name"] == "BR2-EDGE1"
