---
name: sdwan-change-workflow
description: Make a configuration change on Cisco SD-WAN safely with cisco-sdwan-mcp - editing a config group parcel or CLI add-on and deploying it, attaching a device template, or activating a centralized policy. Also covers rebooting a device and bouncing an interface. Use whenever the user asks to change, push, deploy, attach, activate, deactivate, reboot or reset anything, and before any tool whose name starts with update_, deploy_, attach_, activate_, deactivate_, reboot_ or reset_.
---

# Safe SD-WAN change workflow

Write tools exist only when the server runs with `SDWAN_ENABLE_WRITES=true`,
and **every write asks the user for approval** through the MCP client. Your
job is to make sure that, when that prompt appears, the user is approving a
change they understand, on devices that are healthy, with a way back.

Never chain a write straight from a triage finding. Propose, get a "go", then
follow the steps below. `checklist.md` has the same steps as a list to fill in
for the user.

## 1. Identify how the device is managed

`get_device(device)` → `management` (WAN edges), or
`get_device_config_group(device)`.

| Managed by | Change with | Never |
|---|---|---|
| Config group | `update_parcel` / `update_cli_addon_config` / `update_config_group_device_variables`, then `deploy_config_group` | `attach_device_template` (the server refuses it anyway) |
| Device template | `attach_device_template` | Config-group tools |
| Nothing (CLI) | Out of scope: tell the user | n/a |

## 2. Pre-checks (all of them, every time)

1. `check_device_health(device)` for **every** target. Do not push to a device
   that is already unhealthy: you could not tell your change apart from the
   existing fault.
2. `get_device_running_config(device)` for every target. Keep it: it is your
   pre-change baseline and the source for a rollback.
3. Config groups: `get_config_group(group)` and look at
   `devices_not_up_to_date`. If devices are **already** out of sync, someone
   has pending edits, and a deploy would push their change along with yours.
   Stop and tell the user.
4. Policy activation: `list_policies(policy_scope="centralized")`. Activating
   a policy **replaces** the active one fabric-wide. Name what will be replaced.

## 3. Make the edit (intended config only)

- `get_parcel(...)` → read the current values. If unsure of a field,
  `get_parcel_schema(...)`.
- `update_parcel(..., updates={"dot.path": value})` or
  `update_cli_addon_config(profile_id, config, mode="append")`.
- A value that differs per device (hostname, system IP, interface address) is
  a device variable, not a parcel field: read it with
  `get_config_group_device_variables(group, device_ids=[...])`, change it with
  `update_config_group_device_variables(group, device, updates={"name": value})`.
  A parcel edit affects every device in the group; a variable only one.

This changes vManage only. Members now show `configGroupUpToDate: false`.
Nothing reached a device yet.

## 4. Deploy (this is the production step)

- `get_config_group_device_variables(group, device_ids=[...])`: confirm the
  per-device values that will be rendered.
- `deploy_config_group(group, device_ids=[...])` with an explicit device list.
  Start with **one** device when the change touches transport interfaces,
  system settings, tunnel colors or control-plane parameters: those can
  strand a device out of reach of vManage.

## 5. Verify

1. `wait_for_task(task_id)`: one call that follows the vManage job to the
   end. Report its `succeeded`, `failed` and `not_applied` lists, not just
   the overall status. A device in `not_applied` does not have the change
   yet (for example `Done - Scheduled`: it was offline and vManage queued
   the push). If it returns `timed_out: true`, call it again; do not start a
   second deploy.
2. `check_device_health(device)` on every target: control connections and BFD
   must be as good as before.
3. `get_device_running_config(device)` and diff it against the baseline.
   The diff should contain your change and nothing else.

## If something goes wrong

Revert the edit with the same tool and the baseline values, deploy again to
the affected devices, and verify. If the device lost its control connections,
vManage cannot reach it: say so plainly. Recovery is then a console or
out-of-band job for the user, not something these tools can do.

A policy activation is reverted by activating the previous policy again. Only
when there was none before, `deactivate_vsmart_policy(policy_id)` removes the
active one: the fabric then runs with no centralized policy at all.

## Device actions: reboot and interface reset

These change state, not configuration, and take effect at once.

- `reset_interface(device, interface)` shuts one port and brings it back. On
  a transport (VPN 0) interface the control connections and tunnels using it
  drop for the duration. Use it for a port that is stuck, not as a first
  step: read `get_interfaces(device, vpn_id="0")` first.
- `reboot_device(device)` takes the whole router down for several minutes. If
  the site has a second router, run `check_device_health` on it first: it
  will carry the site alone. Follow with `wait_for_task(task_id)`.

Both need the device's exact name and refuse controllers. One device at a
time; run `check_device_health(device)` afterwards.

## On the approval prompt

- `confirm=True` only applies to clients that cannot show a prompt. Do not
  pass it to skip the user.
- If the prompt comes back saying the change **changed** since it was shown,
  something moved in vManage between the prompt and the answer. Re-read the
  state and explain the difference before asking again.
