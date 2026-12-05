"""
Alarms and events.

Both endpoints take vManage's JSON ``query`` parameter rather than plain
query-string filters, so the look-back window and severity filters are built
by :func:`~cisco_sdwan_mcp.sdwan.formatting.build_query`. Without a window vManage
defaults to a narrow slice of recent history, which is why every tool here
takes an explicit ``hours``.
"""

from __future__ import annotations

from cisco_sdwan_mcp.sdwan.client import get_client
from cisco_sdwan_mcp.sdwan.errors import APIError
from cisco_sdwan_mcp.sdwan.formatting import (
    ALARM_FIELDS,
    DEFAULT_LIMIT,
    EVENT_FIELDS,
    build_query,
    count_by,
    envelope,
    project,
    string_rule,
    whole_hours,
)
from cisco_sdwan_mcp.tools._helpers import fetch_window, sdwan_tool, window_total

SEVERITIES = ("critical", "major", "medium", "minor")
ACTIVE_RULE = {"value": ["true"], "field": "active", "type": "boolean", "operator": "in"}
SUMMARY_CAP = 1000  # alarms read per get_alarm_summary call
EVENT_PATH = "/dataservice/event"
EVENT_BATCH = 1000  # events downloaded per list_events call, unless limit asks for more
NARROW_STEPS = 10  # count requests spent on finding a window that small


def _partial(records: list[dict], total: int, noun: str) -> dict:
    """A note for a result whose breakdowns cover less than the whole window."""
    if total <= len(records):
        return {}
    return {"incomplete": (
        f"by_severity and by_component cover only the newest {len(records)} "
        f"of {total} {noun}. Use a shorter window or a filter for full coverage."
    )}


@sdwan_tool
async def list_alarms(
    hours: float = 24,
    severity: str = "",
    active_only: bool = False,
    detailed: bool = False,
    limit: int = DEFAULT_LIMIT,
) -> dict:
    """List fabric alarms raised in a recent time window.

    ``count`` is the window's real total. When it holds more alarms than are
    read, the result carries ``incomplete``: the breakdowns cover fewer.

    Args:
        hours: How far back to look, rounded up to whole hours. Defaults to
            the last 24 hours.
        severity: Comma-separated severities to include — any of
            "critical", "major", "medium", "minor". Empty means all.
        active_only: Only return alarms that are still active (not cleared).
        detailed: Return every field vManage reports.
        limit: Maximum alarms to return.
    """
    hours = whole_hours(hours)
    rules = []
    if severity:
        wanted = [s.strip().lower() for s in severity.split(",") if s.strip()]
        invalid = [s for s in wanted if s not in SEVERITIES]
        if invalid:
            return {
                "error": "InvalidSeverity",
                "message": f"Unknown severity {invalid}. Valid values: {list(SEVERITIES)}.",
            }
        # Alarm severities are case-sensitive in vManage's query API and are
        # stored as ``Critical``, ``Major``, etc. Keep accepting ergonomic,
        # case-insensitive tool input, but send the controller's canonical form.
        rules.append(string_rule("severity", [severity.title() for severity in wanted]))

    if active_only:
        # Asked of vManage, not filtered here: filtering after vManage has cut
        # the list would miss active alarms beyond the cut.
        rules.append(ACTIVE_RULE)

    records, total = await fetch_window(
        "/dataservice/alarms", hours=hours, rules=rules, size=max(limit, DEFAULT_LIMIT)
    )

    return envelope(
        project(records, ALARM_FIELDS, detailed=detailed),
        limit=limit,
        total=total,
        window_hours=hours,
        by_severity=count_by(records, "severity"),
        by_component=count_by(records, "component"),
        **_partial(records, total, "alarms"),
    )


@sdwan_tool
async def get_alarm_summary(hours: float = 24) -> dict:
    """Summarise alarm counts by severity and component without listing them.

    Cheap situational awareness — call this before ``list_alarms`` to decide
    which severity is worth pulling in full.

    Args:
        hours: How far back to look, rounded up to whole hours. Defaults to
            the last 24 hours.
    """
    hours = whole_hours(hours)
    records, total = await fetch_window(
        "/dataservice/alarms", hours=hours, size=SUMMARY_CAP
    )

    active = [r for r in records if r.get("active") is True]
    result = {
        "window_hours": hours,
        "total_alarms": total,
        "active_alarms": len(active),
        "by_severity": count_by(records, "severity"),
        "by_component": count_by(records, "component"),
        "top_rules": dict(list(count_by(records, "rule_name_display").items())[:10]),
        "most_affected_devices": dict(list(count_by(records, "host_name").items())[:10]),
    }
    if total > len(records):
        result["incomplete"] = (
            f"active_alarms and the breakdowns cover only the newest "
            f"{len(records)} of {total} alarms. Use a shorter window for full coverage."
        )
    return result


async def _newest_events(hours: int, rules: list[dict], limit: int) -> tuple[list[dict], int]:
    """The window's newest events, ``limit`` or more when it has them, and its total.

    The event list ignores ``size`` and the paged one starts at the oldest, so
    a busy window meant downloading up to 10,000 events (12 MB) to show 100.
    Instead the window is shortened, in minutes, until it holds little more
    than ``limit`` events. Each try is a count request that costs one row.
    """
    client = await get_client()
    query = build_query(hours=hours, rules=rules)
    total = await window_total(client, EVENT_PATH, query)

    limit = max(limit, 1)
    cap = max(EVENT_BATCH, 2 * limit)
    low, high = (0, 0), (hours * 60, total)  # (minutes, events) known so far
    for step in range(NARROW_STEPS):
        if high[1] <= cap or high[0] - low[0] < 2:
            break
        # First guess: as if events were spread evenly over the window, aiming
        # between limit and cap because they never are. After that, halve.
        share = (limit * cap) ** 0.5 / total if step == 0 else 0.5
        minutes = min(max(low[0] + round((high[0] - low[0]) * share), low[0] + 1),
                      high[0] - 1)
        narrowed = build_query(rules=[{
            "value": [str(minutes)], "field": "entry_time", "type": "date",
            "operator": "last_n_minutes"}, *rules])
        try:
            found = await window_total(client, EVENT_PATH, narrowed)
        except APIError:
            break  # a controller without last_n_minutes: read the window as it is
        if found < limit:
            low = (minutes, found)
        else:
            high, query = (minutes, found), narrowed
    # shortcut: a minute is the smallest window, so a burst of thousands of
    # events in one minute is still downloaded whole; page it if that hurts.
    return await client.get_data(EVENT_PATH, {"query": query}), total


@sdwan_tool
async def list_events(
    hours: float = 6,
    severity: str = "",
    component: str = "",
    detailed: bool = False,
    limit: int = DEFAULT_LIMIT,
) -> dict:
    """List fabric events in a recent time window.

    Events are the raw log stream behind alarms — noisier, but they show
    transitions (interface flaps, BFD state changes, reboots) that never
    become alarms. Only the newest events of a busy window are read; the
    result then carries ``incomplete``, and ``count`` is still the real total.

    Args:
        hours: How far back to look, rounded up to whole hours. Defaults to
            the last 6 hours, since events are high volume.
        severity: Comma-separated levels — "critical", "major", "minor". Empty
            means all.
        component: Filter by component, e.g. "BFD", "OMP", "System". Matched
            exactly, capitals included.
        detailed: Return every field vManage reports.
        limit: Maximum events to return.
    """
    hours = whole_hours(hours)
    rules = []
    if severity:
        wanted = [s.strip().lower() for s in severity.split(",") if s.strip()]
        rules.append(string_rule("severity_level", wanted))
    if component:
        rules.append(string_rule("component", [component.strip()]))

    records, total = await _newest_events(hours, rules, limit)

    extra = _partial(records, total, "events")
    if component and not records:
        # vManage matches the component exactly: "bfd" finds nothing, "BFD" does.
        extra["hint"] = (
            f"No events for component {component!r}. vManage matches the name "
            'exactly, capitals included (e.g. "BFD", "OMP", "System"). Call '
            "again without the filter and read by_component for the names in use."
        )
    return envelope(
        project(records, EVENT_FIELDS, detailed=detailed),
        limit=limit,
        total=total,
        window_hours=hours,
        by_severity=count_by(records, "severity_level"),
        by_component=count_by(records, "component"),
        **extra,
    )
