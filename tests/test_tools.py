"""
Tests for the read-only SD-WAN tools, driven through FastMCP's in-memory
client so they exercise the same path a real MCP client takes.
"""

from __future__ import annotations

import json

import httpx
import pytest
from fastmcp import Client

from cisco_sdwan_mcp.mcp import mcp
from tests.sample_data import DEVICES, READ_ROUTES

# Importing the packages registers every capability (mirrors cisco_sdwan_mcp/server.py).
import cisco_sdwan_mcp.prompts  # noqa: F401
import cisco_sdwan_mcp.resources  # noqa: F401
import cisco_sdwan_mcp.tools  # noqa: F401
from cisco_sdwan_mcp.tools import statistics_tools


async def call(name: str, args: dict | None = None):
    """Invoke a tool and return its structured result."""
    async with Client(mcp) as client:
        result = await client.call_tool(name, args or {})
    if getattr(result, "data", None) is not None:
        return result.data
    return json.loads(result.content[0].text)


@pytest.fixture
def vmanage(vmanage_factory):
    """A fake controller serving the full read-only route set."""
    return vmanage_factory(dict(READ_ROUTES))


# ---------------------------------------------------------------------------
# Server lifetime
# ---------------------------------------------------------------------------
async def test_the_server_logs_out_of_vmanage_when_it_stops(vmanage):
    # vManage keeps a session that was never logged out for about a day.
    fake, _ = vmanage

    await call("list_devices")  # one server lifetime: start, one call, stop

    assert fake.paths()[-1] == "/logout"
    await call("list_devices")  # the next lifetime logs in again
    assert fake.login_count == 2


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------
async def test_list_devices_returns_all_devices(vmanage):
    result = await call("list_devices")

    assert result["count"] == 3
    assert {d["host-name"] for d in result["data"]} == {"BR1-EDGE1", "BR2-EDGE1", "VSMART1"}


async def test_list_devices_filters_by_type_and_reachability(vmanage):
    edges = await call("list_devices", {"device_type": "vedge"})
    assert edges["count"] == 2

    down = await call("list_devices", {"reachability": "unreachable"})
    assert down["count"] == 1
    assert down["data"][0]["host-name"] == "BR2-EDGE1"


async def test_list_devices_projects_to_summary_fields_by_default(vmanage):
    result = await call("list_devices")

    assert "uuid" not in result["data"][0]
    detailed = await call("list_devices", {"detailed": True})
    assert "uuid" in detailed["data"][0]


async def test_list_devices_limit_truncates_and_says_so(vmanage):
    result = await call("list_devices", {"limit": 1})

    assert result["count"] == 3
    assert result["returned"] == 1
    assert result["truncated"] is True


async def test_get_device_accepts_hostname_or_system_ip(vmanage):
    by_name = await call("get_device", {"device": "BR1-EDGE1"})
    by_ip = await call("get_device", {"device": "10.0.0.11"})

    assert by_name["device"]["system-ip"] == "10.0.0.11"
    assert by_ip["device"]["host-name"] == "BR1-EDGE1"


async def test_get_device_unknown_lists_candidates(vmanage):
    result = await call("get_device", {"device": "NOPE"})

    assert result["error"] == "DeviceNotFound"
    assert "BR1-EDGE1" in result["known_devices"]


async def test_get_fabric_summary_highlights_unreachable_devices(vmanage):
    result = await call("get_fabric_summary")

    assert result["total_devices"] == 3
    assert result["by_type"] == {"vedge": 2, "vsmart": 1}
    assert result["unreachable_count"] == 1
    assert result["unreachable_devices"][0]["host-name"] == "BR2-EDGE1"


async def test_list_inventory_can_filter_unattached_devices(vmanage):
    result = await call("list_inventory", {"category": "vedges", "unattached_only": True})

    # No sample device carries a template, so all of them come back.
    assert result["count"] == 2


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------
async def test_get_control_connections_resolves_hostname_to_device_id(vmanage):
    fake, _ = vmanage

    result = await call("get_control_connections", {"device": "BR1-EDGE1"})

    assert result["system_ip"] == "10.0.0.11"
    assert result["by_state"] == {"connect": 1, "up": 1}
    request = fake.last_request_for("/dataservice/device/control/connections")
    assert request.url.params["deviceId"] == "10.0.0.11"


async def test_unknown_device_returns_an_error_with_candidates(vmanage):
    result = await call("get_control_connections", {"device": "GHOST"})

    assert result["error"] == "DeviceNotFound"
    assert "BR1-EDGE1" in result["message"]


async def test_get_bfd_sessions_filters_by_state(vmanage):
    result = await call("get_bfd_sessions", {"device": "BR1-EDGE1", "state": "down"})

    assert result["count"] == 1
    assert result["data"][0]["local-color"] == "biz-internet"
    # The summary still reflects every session, not just the filtered ones.
    assert result["by_state"] == {"down": 1, "up": 1}


async def test_get_interfaces_filters_vpn_locally(vmanage_factory):
    routes = dict(READ_ROUTES)
    routes["/dataservice/device/interface"] = {
        "data": [
            {"ifname": "ge0/0", "vpn-id": "0"},
            {"ifname": "ge0/1", "vpn-id": "10"},
        ]
    }
    fake, _ = vmanage_factory(routes)

    result = await call("get_interfaces", {"device": "BR1-EDGE1", "vpn_id": "0"})

    request = fake.last_request_for("/dataservice/device/interface")
    assert "vpn-id" not in request.url.params
    assert request.url.params["deviceId"] == "10.0.0.11"
    assert result["count"] == 1
    assert result["data"][0]["ifname"] == "ge0/0"


async def test_check_device_health_reports_specific_problems(vmanage):
    result = await call("check_device_health", {"device": "BR1-EDGE1"})

    assert result["healthy"] is False
    assert any("control connections are not up" in p for p in result["problems"])
    assert any("BFD sessions are down" in p for p in result["problems"])
    assert result["control_connections"]["total"] == 2


async def test_check_device_health_survives_a_failing_subsystem(vmanage_factory):
    routes = dict(READ_ROUTES)
    routes["/dataservice/device/bfd/sessions"] = httpx.Response(500, json={})
    vmanage_factory(routes)

    result = await call("check_device_health", {"device": "BR1-EDGE1"})

    # The BFD poll failed, but system status and control connections still report.
    assert result["control_connections"]["total"] == 2
    assert result["bfd_sessions"]["total"] == 0
    # A poll vManage could not answer is reported as that, not as "no tunnels".
    assert any("Could not check BFD sessions" in p for p in result["problems"])
    assert not any("No BFD sessions reported" in p for p in result["problems"])


async def test_check_device_health_judges_controllers_as_controllers(vmanage_factory):
    orchestrator = "/dataservice/device/orchestrator/connections"
    fake, _ = vmanage_factory({
        **READ_ROUTES,
        "/dataservice/device": {"data": DEVICES + [{
            "host-name": "VBOND1", "system-ip": "10.0.0.3", "device-type": "vbond"}]},
        orchestrator: {"data": [{"peer-type": "vedge", "state": "up"}]},
    })

    vsmart = await call("check_device_health", {"device": "VSMART1"})
    vbond = await call("check_device_health", {"device": "VBOND1"})

    # Controllers build no data-plane tunnels: BFD is neither polled nor missed.
    assert "/dataservice/device/bfd/sessions" not in fake.paths()
    assert not any("BFD" in p for p in vsmart["problems"] + vbond["problems"])
    # A vBond's control sessions live under a different endpoint.
    assert vbond["control_connections"] == {"total": 1, "by_state": {"up": 1}}
    assert vbond["healthy"] is True


async def test_get_system_status_without_data_explains_why(vmanage_factory):
    routes = dict(READ_ROUTES)
    routes["/dataservice/device/system/status"] = {"data": []}
    vmanage_factory(routes)

    result = await call("get_system_status", {"device": "BR1-EDGE1"})

    assert result["error"] == "SDWANError"
    assert "likely unreachable" in result["message"]


# ---------------------------------------------------------------------------
# Alarms and events
# ---------------------------------------------------------------------------
async def test_list_alarms_sends_the_lookback_window(vmanage):
    fake, _ = vmanage

    result = await call("list_alarms", {"hours": 12})

    query = json.loads(fake.last_request_for("/dataservice/alarms").url.params["query"])
    assert query["query"]["rules"][0]["value"] == ["12"]
    assert result["by_severity"] == {"critical": 1, "major": 1}


async def test_list_alarms_severity_filter_reaches_vmanage(vmanage):
    fake, _ = vmanage

    await call("list_alarms", {"severity": "critical, major"})

    query = json.loads(fake.last_request_for("/dataservice/alarms").url.params["query"])
    assert query["query"]["rules"][1]["value"] == ["Critical", "Major"]


async def test_list_alarms_rejects_an_unknown_severity(vmanage):
    result = await call("list_alarms", {"severity": "catastrophic"})

    assert result["error"] == "InvalidSeverity"


async def test_list_alarms_active_only_is_filtered_by_vmanage(vmanage):
    # Filtering here, after vManage has cut the list, would miss active alarms.
    fake, _ = vmanage

    await call("list_alarms", {"active_only": True})

    query = json.loads(fake.last_request_for("/dataservice/alarms").url.params["query"])
    assert query["query"]["rules"][1] == {
        "value": ["true"], "field": "active", "type": "boolean", "operator": "in"}


async def test_count_is_the_real_total_when_vmanage_cuts_the_list(vmanage_factory):
    # vManage returns the newest `size` rows and does not say how many it left
    # out; the paged endpoint does, in pageInfo.totalCount.
    rows = [{"name": f"t{i}", "loss_percentage": 0} for i in range(100)]
    fake, _ = vmanage_factory({
        **READ_ROUTES,
        "/dataservice/statistics/approute": {"data": rows},
        "/dataservice/statistics/approute/page": {
            "data": rows[:1], "pageInfo": {"count": 1, "totalCount": 126}},
    })

    result = await call("get_tunnel_statistics")

    assert (result["count"], result["returned"]) == (126, 100)
    assert result["truncated"] is True
    assert fake.last_request_for("/dataservice/statistics/approute/page").url.params["count"] == "1"


async def test_a_list_vmanage_did_not_cut_costs_no_second_request(vmanage):
    fake, _ = vmanage

    result = await call("list_alarms")

    assert result["count"] == 2 and "truncated" not in result
    assert "incomplete" not in result
    assert "/dataservice/alarms/page" not in fake.paths()


async def test_list_alarms_says_when_its_breakdowns_are_partial(vmanage_factory):
    # by_severity counts the rows that were read, not the 250 the window holds.
    rows = [{"severity": "Major", "component": "BFD"}] * 100
    vmanage_factory({
        **READ_ROUTES,
        "/dataservice/alarms": {"data": rows},
        "/dataservice/alarms/page": {"data": rows[:1], "pageInfo": {"totalCount": 250}},
    })

    result = await call("list_alarms")

    assert result["count"] == 250 and result["by_severity"] == {"Major": 100}
    assert "newest 100 of 250 alarms" in result["incomplete"]


async def test_fractional_hours_are_rounded_up_and_reported(vmanage):
    fake, _ = vmanage

    result = await call("list_alarms", {"hours": 0.5})

    query = json.loads(fake.last_request_for("/dataservice/alarms").url.params["query"])
    assert query["query"]["rules"][0]["value"] == ["1"]
    assert result["window_hours"] == 1


async def test_get_alarm_summary_ranks_affected_devices(vmanage):
    result = await call("get_alarm_summary", {"hours": 24})

    assert result["total_alarms"] == 2
    assert result["active_alarms"] == 1
    assert result["most_affected_devices"] == {"BR2-EDGE1": 2}


async def test_list_events_explains_an_empty_component_filter(vmanage):
    # vManage matches component names exactly, so "bfd" silently finds nothing.
    filtered = await call("list_events", {"component": "bfd"})
    unfiltered = await call("list_events", {})

    assert filtered["count"] == 0 and "capitals" in filtered["hint"]
    assert "hint" not in unfiltered


def event_routes(ages, *, minutes_filter=True):
    """A controller holding one event per age (in minutes, newest first)."""
    def within(request):
        rule = json.loads(request.url.params["query"])["query"]["rules"][0]
        window = int(rule["value"][0]) * (60 if rule["operator"] == "last_n_hours" else 1)
        return [{"entry_time": -age, "component": "BFD"} for age in ages if age < window]

    def count(request):
        if not minutes_filter and "last_n_minutes" in request.url.params["query"]:
            return httpx.Response(400, json={"error": {"message": "Invalid operator"}})
        return httpx.Response(
            200, json={"data": [], "pageInfo": {"totalCount": len(within(request))}})

    return {**READ_ROUTES, "/dataservice/event/page": count,
            "/dataservice/event": lambda r: httpx.Response(200, json={"data": within(r)})}


@pytest.mark.parametrize("ages", [
    [i / 20 for i in range(7200)],        # steady: 20 a minute for six hours
    [240 + i / 80 for i in range(4800)],  # one busy hour four hours ago, then quiet
], ids=["steady", "old-burst"])
async def test_list_events_downloads_only_the_newest_of_a_busy_window(vmanage_factory, ages):
    # vManage ignores `size` on events: the whole window used to be downloaded.
    fake, _ = vmanage_factory(event_routes(ages))

    result = await call("list_events", {"hours": 6})

    fetch = fake.last_request_for("/dataservice/event")
    downloaded = len(fake.routes["/dataservice/event"](fetch).json()["data"])
    assert 100 <= downloaded <= 1000
    assert (result["count"], result["returned"]) == (len(ages), 100)
    assert result["data"][0]["entry_time"] == -ages[0]  # the newest event comes first
    assert f"newest {downloaded} of {len(ages)}" in result["incomplete"]
    assert fake.paths().count("/dataservice/event/page") <= 8


async def test_list_events_reads_the_whole_window_without_a_minutes_filter(vmanage_factory):
    # A controller that rejects last_n_minutes still answers, as it did before.
    fake, _ = vmanage_factory(event_routes([i / 20 for i in range(7200)], minutes_filter=False))

    result = await call("list_events", {"hours": 6})

    assert (result["count"], result["returned"]) == (7200, 100)
    assert "last_n_hours" in fake.last_request_for("/dataservice/event").url.params["query"]


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------
async def test_find_degraded_tunnels_flags_breaches_worst_first(vmanage):
    result = await call("find_degraded_tunnels", {"hours": 1})

    assert result["count"] == 1
    worst = result["data"][0]
    assert worst["local_color"] == "biz-internet"
    assert worst["loss_percentage"] == 7.5
    assert any("loss 7.50%" in b for b in worst["breaches"])
    assert any("latency 310.0ms" in b for b in worst["breaches"])
    assert result["tunnels_examined"] == 2


async def test_find_degraded_tunnels_reports_each_tunnel_once(vmanage_factory, monkeypatch):
    def sample(name, loss):
        return {"name": name, "loss_percentage": loss, "latency": 10, "jitter": 1}

    # Newest first, as vManage returns them: one tunnel breaching in three
    # samples, another healthy.
    fake, _ = vmanage_factory({**READ_ROUTES, "/dataservice/statistics/approute": {"data": [
        sample("A", 4.0), sample("B", 0.0), sample("A", 9.0), sample("A", 3.0)]}})

    result = await call("find_degraded_tunnels", {"hours": 1})

    assert result["count"] == 1
    assert result["data"][0]["loss_percentage"] == 9.0  # its worst sample
    assert result["data"][0]["breaching_samples"] == 3
    assert (result["tunnels_examined"], result["samples_examined"]) == (2, 4)
    assert "incomplete" not in result

    # When the window holds more samples than are read, the result says so.
    monkeypatch.setattr(statistics_tools, "SAMPLE_CAP", 4)
    fake.routes["/dataservice/statistics/approute/page"] = {
        "pageInfo": {"totalCount": 9}}
    result = await call("find_degraded_tunnels", {"hours": 1})
    assert "4 of the 9 samples" in result["incomplete"]

    # A window that holds exactly as many as were read is complete.
    fake.routes["/dataservice/statistics/approute/page"] = {
        "pageInfo": {"totalCount": 4}}
    assert "incomplete" not in await call("find_degraded_tunnels", {"hours": 1})


async def test_find_degraded_tunnels_respects_custom_thresholds(vmanage):
    result = await call(
        "find_degraded_tunnels",
        {"max_loss_percent": 10.0, "max_latency_ms": 500.0, "max_jitter_ms": 100.0},
    )

    assert result["count"] == 0


async def test_get_tunnel_statistics_scopes_to_one_device(vmanage):
    fake, _ = vmanage

    await call("get_tunnel_statistics", {"device": "BR1-EDGE1"})

    query = json.loads(
        fake.last_request_for("/dataservice/statistics/approute").url.params["query"]
    )
    assert query["query"]["rules"][1]["value"] == ["10.0.0.11"]


# ---------------------------------------------------------------------------
# Templates and policies
# ---------------------------------------------------------------------------
async def test_list_device_templates_can_hide_unused_ones(vmanage):
    everything = await call("list_device_templates")
    attached = await call("list_device_templates", {"attached_only": True})

    assert everything["count"] == 2
    assert attached["count"] == 1
    assert attached["data"][0]["templateName"] == "Branch-C8000V"


async def test_list_policies_reports_the_active_policy(vmanage):
    result = await call("list_policies", {"policy_scope": "centralized"})

    assert result["active_policies"] == ["Prod-Central-Policy"]
    assert result["count"] == 2


async def test_list_policies_rejects_an_unknown_scope(vmanage):
    result = await call("list_policies", {"policy_scope": "sideways"})

    assert result["error"] == "InvalidPolicyScope"


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------
async def test_devices_resource_lists_the_fabric(vmanage):
    async with Client(mcp) as client:
        result = await client.read_resource("sdwan://devices")

    payload = json.loads(result[0].text)
    assert payload["count"] == len(DEVICES)
    assert payload["by_reachability"] == {"reachable": 2, "unreachable": 1}


async def test_device_resource_template_addresses_one_device(vmanage):
    async with Client(mcp) as client:
        result = await client.read_resource("sdwan://device/BR1-EDGE1")

    assert json.loads(result[0].text)["system-ip"] == "10.0.0.11"


async def test_config_resource_never_exposes_the_password(vmanage, monkeypatch):
    monkeypatch.setenv("SDWAN_VMANAGE_URL", "https://vmanage.example.com:8443")
    monkeypatch.setenv("SDWAN_USERNAME", "tester")
    monkeypatch.setenv("SDWAN_PASSWORD", "super-secret")

    async with Client(mcp) as client:
        result = await client.read_resource("sdwan://config")

    assert "super-secret" not in result[0].text
    payload = json.loads(result[0].text)
    assert payload["controller"] == "vmanage.example.com:8443"
    assert payload["writes_enabled"] is False


# ---------------------------------------------------------------------------
# Configuration errors reach the user as guidance, not stack traces
# ---------------------------------------------------------------------------
async def test_missing_configuration_is_reported_as_a_readable_error():
    from cisco_sdwan_mcp.sdwan.client import set_client

    set_client(None)  # force the client to build from the (cleaned) environment

    result = await call("list_devices")

    assert result["error"] == "ConfigurationError"
    assert "SDWAN_VMANAGE_URL" in result["message"]
