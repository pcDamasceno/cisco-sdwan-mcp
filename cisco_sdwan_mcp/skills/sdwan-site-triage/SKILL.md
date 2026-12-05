---
name: sdwan-site-triage
description: Diagnose a Cisco SD-WAN site or device that is down, unreachable, degraded or "slow". Use when a user reports a branch outage, missing routes, a device dropping off vManage, or asks why sites cannot reach each other. Works layer by layer with the cisco-sdwan-mcp tools and stops at the first confirmed cause.
---

# SD-WAN site triage

Work from the control plane down to the data plane and the physical layer.
Each layer depends on the one before it, so a fault low in the list usually
explains everything above it. **Stop as soon as one layer explains the
symptom**, and say what you checked and what you skipped.

## 0. Pin down the device

If the user named a site, not a device, run `list_devices(site_id=...)` or
`get_fabric_summary()` first. Device tools accept a hostname, system IP or
chassis number. If the name is not exact, the server asks the user to pick
from the closest matches, so do not guess a hostname yourself.

## 1. One-call health check

`check_device_health(device)` returns system status, control connections and
BFD in one call. **Read its `problems` list first.** If it is empty and the
device is reachable, the fault is probably not on this device: check the far
end (step 4) or the transport (the `sdwan-tunnel-quality` skill).

## 2. Control plane: can the device talk to the controllers?

`get_control_connections(device)`. A healthy WAN edge has a connection to its
vSmarts on **every** transport color (two vSmarts per color by default, even
when the fabric has more), and **one** connection to vManage, on a single
color: vManage missing on the other colors is normal. vBond connections
are transient and only appear while the device is (re)joining.

| What you see | What it means |
|---|---|
| No vSmart connection on any color | No OMP, so no routes and no policy. This explains "site cannot reach anything". |
| vSmart up on one color, missing on another | That transport is the problem, not the device. |
| Stuck in `connect` / `challenge` / `handshake` | DTLS/TLS or certificate trouble. See `references/control-connection-states.md`. |
| Only vBond, flapping | Device cannot finish onboarding: serial/cert/org-name issues. |

## 3. Data plane: are tunnels up?

`get_bfd_sessions(device, state="down")`, then `get_omp_peers(device)`.

- **Control up, BFD down** → the path between sites is broken, not the
  controllers. Look at colors and NAT in `references/bfd-down-causes.md`.
- **OMP peers up but the user says routes are missing** → suspect a
  centralized control policy filtering routes/TLOCs:
  `list_policies(policy_scope="centralized")`.

## 4. Physical / transport layer

`get_interfaces(device, vpn_id="0")` lists the transport interfaces. Look for
admin-up/oper-down, and for errors or drops that grow between two calls.
`get_interface_statistics(device, hours=1)` gives the trend. A port that is
stuck can be bounced with `reset_interface(device, interface)` when the server
has writes enabled: that is a change, so follow the `sdwan-change-workflow`
skill.

## 5. Correlate with history

- `list_events(hours=6)` focusing on BFD, OMP, control and system events
  around the time the symptom started.
- `list_alarms(hours=24, severity="critical,major")`. Many alarms at the
  same timestamp on many devices point at a shared cause (a controller, a
  provider circuit), not at each device.

## Report format

- **Root cause**: what is broken, quoting the specific evidence (field and value).
- **Blast radius**: other sites or tunnels affected (the far ends of the down
  BFD sessions).
- **Next steps**: concrete actions. Flag anything that needs a configuration
  change: those go through the `sdwan-change-workflow` skill, never directly.

Say "inconclusive" when the evidence is. "No data returned" is not "healthy".
