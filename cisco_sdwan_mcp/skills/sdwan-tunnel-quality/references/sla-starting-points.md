# SLA starting points by traffic type

Use these as starting thresholds for `find_degraded_tunnels`, not as targets:
the user's own app-route SLA classes (see `list_policies`) override them.

| Traffic | Loss | Latency | Jitter | Why |
|---|---|---|---|---|
| Voice | ≤ 1 % | ≤ 150 ms | ≤ 30 ms | ITU-T G.114 puts acceptable one-way delay at up to 150 ms; codecs hide little loss |
| Interactive video | ≤ 1 % | ≤ 150 ms | ≤ 30 ms | Similar to voice, more bandwidth |
| Business-critical / transactional | ≤ 2–5 % | ≤ 300 ms | not critical | Retransmission hides some loss, at the cost of speed |
| Bulk / default | ≤ 5–10 % | not critical | not critical | Throughput matters more than delay |

## Reading the numbers

- vManage tunnel statistics are measured by BFD probes on each tunnel: they
  describe the **path**, not a specific application.
- Latency here is the round trip measured by BFD. Compare it with the
  one-way figures above with that in mind.
- A small amount of loss on a long window can hide short, severe bursts.
  Shrink `hours` to see them.
