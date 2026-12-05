# Change checklist

Copy this into the conversation and tick each line as you go.

**Change:** _what, on which group/template/policy_
**Targets:** _hostnames_
**Approved by user in chat:** ☐

## Before
- [ ] Management mode confirmed for every target (config group / template)
- [ ] `check_device_health` clean on every target
- [ ] `get_device_running_config` captured for every target (baseline)
- [ ] Config group has no devices already out of sync (`devices_not_up_to_date` empty)
- [ ] Policy activation: the policy being replaced is named to the user
- [ ] Rollback values written down (old parcel values / old CLI lines / old policy)

## Change
- [ ] Edit applied (`update_parcel` / `update_cli_addon_config` / `update_config_group_device_variables`): diff shown to the user
- [ ] Device variables checked (`get_config_group_device_variables`)
- [ ] Deployed to the first device only, if the change is risky
- [ ] Deployed to the rest

## After
- [ ] `wait_for_task` done, every device in `succeeded`, `failed` and `not_applied` empty
- [ ] `check_device_health` on every target matches or beats the baseline
- [ ] Running-config diff contains only the intended change
