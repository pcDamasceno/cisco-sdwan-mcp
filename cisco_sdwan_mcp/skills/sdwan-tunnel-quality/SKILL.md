---
name: sdwan-tunnel-quality
description: Analyse Cisco SD-WAN tunnel and path quality - loss, latency and jitter per tunnel and transport color - to explain slow applications, poor voice/video, or a flapping circuit. Use when a user says an application or site is slow, calls are choppy, or asks which circuits or ISPs are performing badly.
---

# SD-WAN tunnel quality

The question is always **where** the degradation clusters, because that is
what points to the cause: one circuit, one site, one device, or one provider.

## 1. What is breaching now

`find_degraded_tunnels(hours=1)` returns the tunnels over the thresholds, worst
first, each with the thresholds its worst sample broke and `breaching_samples`
(1 is a spike; most of the window is sustained). If the result has
`incomplete`, the window held more samples than the tool reads: shorten
`hours` before concluding that nothing is wrong. Defaults: loss > 2 %, latency
> 150 ms, jitter > 30 ms. Tighten them for real-time traffic (see
`references/sla-starting-points.md`), for example
`find_degraded_tunnels(hours=1, max_loss_percent=1, max_jitter_ms=20)`.

Nothing returned → say so, and still report the best and worst observed
figures from `get_tunnel_statistics` so the user can judge the margin.

## 2. Sustained or a spike?

`get_tunnel_statistics(device, hours=24)` for the devices at the worst tunnel
endpoints. A one-off spike and a degradation that has lasted hours call for
different actions.

## 3. Cluster it

Group the degraded tunnels by:

| If they share… | Then suspect… | Next step |
|---|---|---|
| The **local color** on one device | That device's circuit on that transport | `get_interfaces(device, vpn_id="0")`; open a ticket with that provider |
| The **color** across many sites | The provider, fabric-wide | Compare with other colors on the same sites; app-route policy can steer around it |
| One **site**, all colors | Something local: device, LAN-side congestion, CPU | `check_device_health(device)`, `get_system_status(device)` |
| One **remote** site | The far end | Run the same analysis from the far end |

## 4. Corroborate

- `get_interface_statistics(device, hours=1)`: errors or drops on the
  transport interface back up a loss figure. A clean interface with tunnel
  loss points upstream (the provider), not at the device.
- `list_events(hours=6)` for BFD flaps on the same tunnels.

## Report

- Degraded tunnels: by how much and against which threshold.
- The cluster (color / site / device / provider), with the evidence.
- Whether interface counters agree with the loss.
- Action: provider ticket, steer traffic with an app-route policy (a change:
  use the `sdwan-change-workflow` skill), or investigate the device.
