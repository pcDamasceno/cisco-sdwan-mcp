# Control connections: states and common failure codes

Control connections run over **DTLS** (UDP, base port 12346 by default) or
**TLS** (TCP), from each transport color of a WAN edge to the vBond, vSmart and
vManage controllers. Authentication is by certificate in both directions.

## States

| State | Meaning | Usual suspects |
|---|---|---|
| `up` | Established and authenticated | none |
| `connect` | Trying to reach the peer | Firewall/NAT blocking the UDP port range, wrong vBond address, no route out of the transport VPN (VPN 0) |
| `challenge`, `challenge_resp`, `challenge_ack` | Certificate exchange in progress or failing | Certificate, serial number or organization name problems |
| `handshake` | DTLS/TLS handshake not completing | Path MTU, packet loss, port filtering partway through |
| `tear_down` | Connection being closed | Read the error code (below) |

## Failure codes

These show in the vManage UI (device → Troubleshooting → Control Connections
History) and on the device with `show sdwan control connection-history`.
The cisco-sdwan-mcp tools do not return the history, so when you need a code,
ask the user to read it from one of those places.

| Code | Meaning | Check |
|---|---|---|
| `DCONFAIL` | DTLS connection failure | Reachability to the controller on the DTLS ports; firewall; NAT |
| `DHSTMO` | DTLS handshake timeout | Loss or MTU on the path |
| `CRTVERFL` | Certificate verification failed | Root CA chain on device and controller; **clock/NTP**: a skewed clock makes valid certificates look invalid |
| `CERTEXPRD` | Certificate expired | Renew the certificate |
| `CRTREJSER` | Challenge response rejected by the peer | Certificate/serial mismatch between device and controller records |
| `CTORGNMMIS` | Certificate organization name mismatch | `organization-name` must match exactly (case and spaces) on every node |
| `BIDNTPR` | Board ID not pre-authorized | Device serial missing from the WAN edge list; sync the list to the controllers |
| `BIDNTVRFD` | Board ID not verified | Device is not in a valid state in the WAN edge list (invalid/staging) |
| `SERNTPRES` | Serial number not present | Controller serial not in the authorized list |
| `VB_TMO`, `VM_TMO`, `VS_TMO` | vBond / vManage / vSmart peer timed out | Loss on the path, or the controller is down |
| `RXTRDWN` | Received a teardown from the peer | Look at the *peer's* side for the real reason |
| `SYSIPCHNG` | System IP changed | Expected after a re-address; the connection rebuilds |
| `DISTLOC` | TLOC disabled | The TLOC was administratively disabled or lost its interface |

## Rules of thumb

- **All colors failing the same way** → device-wide cause: certificate, clock,
  org name, WAN edge list.
- **One color failing** → that transport: its firewall, its NAT, its circuit.
- **Many devices failing at once** → a controller or a shared network path,
  not the devices.
