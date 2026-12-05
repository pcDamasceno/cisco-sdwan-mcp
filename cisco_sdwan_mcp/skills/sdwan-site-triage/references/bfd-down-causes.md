# BFD sessions down while control connections are up

BFD runs inside each IPsec tunnel between two TLOCs (system IP + color +
encapsulation). Control connections only prove that each site reaches the
*controllers*. BFD proves that the two sites reach *each other*. Control up
plus BFD down therefore means the site-to-site path is broken.

## Read the session first

From `get_bfd_sessions(device, state="down")` note, for each session:
`local-color`, `color` (remote color), the remote `system-ip`, and how long it
has been down. Then group:

| Pattern | Likely cause |
|---|---|
| Every session on one local color | That local transport: circuit, ISP, firewall in front of it |
| Every session towards one remote site | The remote site's transport or device |
| Only between specific color pairs (e.g. `mpls` ↔ `biz-internet`) | The two transports cannot reach each other. Normal if they are separate networks; that pairing should be blocked with `restrict` or a policy, not left down |
| Only between two sites that are both behind NAT | NAT type: two symmetric NATs cannot build a direct tunnel |
| Sessions up, then down, repeating | Loss/jitter at the BFD threshold. Use the `sdwan-tunnel-quality` skill |

## Colors in one paragraph

**Private colors** (`mpls`, `metro-ethernet`, `private1`…`private6`) and **public
colors** (`default`, `biz-internet`, `public-internet`, `lte`, `3g`, `blue`, `green`, `gold`,
`silver`, `bronze`, `red`, `custom1`…`custom3`) differ in which address is used to
build the tunnel: between two private colors the *private* (pre-NAT) address
is used, otherwise the *public* (post-NAT) one. A tunnel between a private
color on one side and a public color on the other only works if the private
transport can reach the public addresses.

## What to check next

1. `get_interfaces(device, vpn_id="0")` on both ends for the affected color.
2. `get_tunnel_statistics(device, hours=1)` for loss on the tunnels that are
   still up on the same color.
3. `list_policies(policy_scope="centralized")`: a control policy can withhold
   TLOCs from a site so tunnels are never attempted. That looks like "no
   session", not "session down".
4. `list_events(hours=6)` for BFD state changes, to find when it started.
