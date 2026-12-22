# Network Automation Jobs for Netpicker

This repository contains example automation jobs designed for use within [Netpicker](https://netpicker.io/), our all-in-one network automation platform.

> **Note:** Netpicker supports multiple ways to define automation jobs. From the Netpicker GUI you can create a **Simple Job** by specifying configuration commands or show commands to execute — no Python required. The Python-based approach in this repository is for more advanced use cases that need input validation, conditional logic, pre/post checks, or integration with external systems.

## Overview

Netpicker automation jobs are Python functions decorated with `@job` from `comfy.automate`. The examples in this repository show how to use Netpicker's device object and Netmiko-backed CLI access to run operational commands, make configuration changes, validate inputs, and verify the final device state.

Most jobs in this repository target Cisco IOS and IOS-XE devices with:

```python
@job(platform=['cisco_ios', 'cisco_xe'])
```

The `ensure_acl_bound` job uses a wildcard platform selector:

```python
@job(platform='cisco*')
```

The `password_rotation` job supports multiple platforms and branches its command logic by `device.platform`.

## Example Jobs

| Job | Platforms | Purpose |
| --- | --- | --- |
| `create_vlan` | `cisco_ios`, `cisco_xe` | Create a VLAN after checking that it does not already exist. |
| `delete_vlan` | `cisco_ios`, `cisco_xe` | Delete a VLAN after checking that it exists. |
| `list_vlans` | `cisco_ios`, `cisco_xe` | Display `show vlan brief` output. |
| `assign_vlan_to_access_port` | `cisco_ios`, `cisco_xe` | Assign an existing VLAN to an access interface. |
| `add_vlan_to_trunk` | `cisco_ios`, `cisco_xe` | Add a VLAN to a trunk interface. |
| `shutdown_interface` | `cisco_ios`, `cisco_xe` | Shut down an interface after confirming it is up. |
| `no_shutdown_interface` | `cisco_ios`, `cisco_xe` | Enable an administratively down interface. |
| `set_interface_description` | `cisco_ios`, `cisco_xe` | Set an interface description. |
| `set_interface_speed_duplex` | `cisco_ios`, `cisco_xe` | Configure interface speed and duplex. |
| `add_static_route` | `cisco_ios`, `cisco_xe` | Add a static route after checking for an existing route. |
| `ensure_acl_bound` | `cisco*` | Ensure an ACL is applied to an interface in the requested direction. |
| `rotate_password` | `cisco_ios`, `cisco_xe`, `cisco_nxos`, `arista_eos`, `cisco_wlc` | Rotate a local user password and notify a webhook. |

## OS Upgrade Jobs

The `jobs/os_upgrade/` folder splits an OS upgrade into numbered steps per vendor. Each step is a short script that reads top to bottom, so it is easy to follow and tweak. Images are uploaded to Netpicker and selected with a `file_tag`; the MD5 stored by Netpicker is checked on the device before the boot image changes and before a reload.

Run the steps in order. `step1_precheck` holds the readiness checks; the later steps only keep the checks that stop a broken upgrade (image missing or corrupt, boot change not applied), and `step5_postcheck` confirms the result.

| Step | Purpose | Config backups |
| --- | --- | --- |
| `step1_precheck` | Read-only readiness checks. Fails the run when the device is not ready. | off |
| `step2_stage_image` | Copy the image with `write_file()` and check its MD5 on the device. | off |
| `step3_activate` | Make the new image the next boot image (or install it). | before and after |
| `step4_reload` | Schedule, cancel or run the reload. | before and after, or before only when the device reloads straight away |
| `step5_postcheck` | After the reload: confirm the new version is running. | off |

| Folder | Platforms | Notes |
| --- | --- | --- |
| `os_upgrade/cisco_ios` | `cisco_ios`, `cisco_xe` | IOS, and IOS-XE in bundle mode (`.bin` + `boot system`). Reload with `reload in N`. See [Cisco IOS scope](#cisco-ios-scope). |
| `os_upgrade/cisco_xe` | `cisco_xe`, `cisco_ios` | IOS-XE in install mode (`packages.conf`): `install add` in step 2, `install activate` with an auto-abort timer in step 3 (reloads, so there is no step 4), optional `install commit` in step 5. See [Cisco XE scope](#cisco-xe-scope). |
| `os_upgrade/juniper_junos` | `juniper_junos` | `request system software add` in step 3, `request system reboot in N` in step 4. Standalone devices with a single Routing Engine. See [Juniper Junos scope](#juniper-junos-scope). |
| `os_upgrade/arista_eos` | `arista_eos` | `boot system flash:<image>.swi` in step 3, `reload` with the prompts handled in step 4 (use Netpicker scheduling for timing). See [Arista EOS scope](#arista-eos-scope). |

### Using the steps in a pipeline

- **Run `step5_postcheck` separately.** A pipeline starts the next step as soon as the previous one has succeeded, so a postcheck in the same pipeline runs before the device has reloaded, and fails. Use one pipeline for the upgrade and run the postcheck when the devices are back.
- **Upgrade redundant devices in separate runs.** All devices of a run reach the reload together.
- **Try one device first.** Then upgrade the rest in small groups.

### Cisco IOS scope

Supported: standalone IOS devices, and IOS-XE in bundle mode, that boot a `.bin` image from `flash:` and accept several `boot system` lines (the new image first, the old images kept as fallback).

Not supported:

- Switch stacks. Step 1 fails on a stack. When `show switch` does not confirm a standalone device (routers, unknown output), step 1 asks for a manual check.
- Install mode (`packages.conf`). Steps 1 and 3 stop; use the `cisco_xe` jobs.
- Switches that keep a single `boot system` line. Step 3 detects that the new boot order did not apply and restores the old boot statements.
- Renamed images. Keep the Cisco filename: steps 1 to 4 compare its first part (`c2960x` in `c2960x-universalk9-mz...`) with the image name in `show version`. Devices that report `LINUX_IOSD` (ISR 4000, ASR 1000, CSR1000v) cannot be compared; step 1 asks for a manual check.

Manual checks before step 2 (step 1 cannot do these):

- Free flash space is larger than the image size. Step 1 prints the free space; the image size is shown in the Netpicker file uploader.
- Release notes: ROMMON, license and hardware requirements of the new image.
- Console access and a maintenance window for the reload.

What each step checks:

| Step | Checks | Backups |
| --- | --- | --- |
| `step1_precheck` | Running image against the expected filename, file is a `.bin` image of a plausible size for this device family, install mode, config-register `0x2102`, no scheduled reload, not a stack. No MD5 check. Reports "automated prechecks passed" plus the manual checks that remain. | off |
| `step2_stage_image` | Skips when the device already runs the image. Repeats the image check of step 1. Image missing: copy with `write_file()`, then check the MD5 the device calculates; that check also decides when Netpicker loses the transfer result. Image present with the right MD5: skip. Image present with a wrong MD5: stop; it is never deleted or overwritten. | off |
| `step3_activate` | Skips when the device already runs the image and boots it first. Repeats the image check of step 1. Rejects install mode, checks the image MD5, logs the old boot statements, verifies the full boot order in the running and the saved config, restores and verifies the old boot statements if anything did not apply. Warns when there is no fallback image. | before and after |
| `step4_reload` | Validates `action` and `reload_minutes` (1-1440). Cancel runs first and is verified. Schedule refuses when a reload is already scheduled, does not reload a device that already runs the image, repeats the image check of step 1, checks the saved config boots the new image and its MD5, and reports that the reload is scheduled (the upgrade is not complete until step 5 passes). | off |
| `step5_postcheck` | Read-only. Shows the expected image, running image, uptime and saved boot statements, and compares the running image with the expected filename. | off |

### Cisco XE scope

Supported: IOS-XE 16.x/17.x devices running in install mode (the device booted `packages.conf`), for example Catalyst 9000, ISR 4000, Catalyst 8000 and CSR1000v/C8000v. The jobs are examples and do not cover every model or release.

Not supported: bundle mode (use the `cisco_ios` jobs), ISSU, SMUs, ROMMON/FPGA upgrades. Stacks are supported only through `install` covering all members; every member must be `Ready`.

> **Commit before the auto-abort timer expires.** Step 3 activates with `install activate auto-abort-timer <minutes>` and the device reloads. After the reload the operator must run `step5_postcheck`, review the result and run it with `commit = yes` before the timer expires. If the upgrade is not committed in time, the device rolls back to the previous version.

Manual checks and preparation before step 2 (step 1 cannot do these):

- Free flash space is enough for the image and `install add` on your platform. Step 1 prints the free space; the image size is shown in the Netpicker file uploader.
- Old packages: run `install remove inactive` by hand when you need space or when step 1 reports other inactive packages. The jobs never run it.
- Release notes: ROMMON, license and hardware requirements of the new image.
- Console access and a maintenance window for the reload.

What each step checks:

| Step | Checks | Backups |
| --- | --- | --- |
| `step1_precheck` | Target version read from the filename, install mode from the booted system image, no uncommitted install, no other inactive packages, no scheduled reload, every stack member `Ready` (unreadable `show switch` output becomes a manual check). Skips only when the target is running **and** committed. Reports free space and "automated prechecks passed" plus the manual checks that remain. No MD5 check. | off |
| `step2_stage_image` | Install mode. Image missing: copy with `write_file()`, then check the MD5 the device calculates; that check also decides when Netpicker loses the transfer result. Image present with the right MD5: no copy. Image present with a wrong MD5: stop; it is never deleted or overwritten. Then `install add`, checking its output and that the target is listed as Inactive. | off |
| `step3_activate` | `auto_abort_minutes` 30-1200, install mode, the target is the only Inactive package, nothing uncommitted. Answers the `[y/n]` prompts. Reports **initiated** when the connection drops after confirming (the reload is expected but not confirmed), **unconfirmed** when no reload is seen, and fails when the connection drops before confirming or the output shows `FAILED`. | before only (the device reloads) |
| `step5_postcheck` | Shows `show install summary` including the auto-abort timer line, checks the running version, install mode and install state, and every stack member `Ready`, also when already committed. `commit` defaults to `no`: the job then **fails** while the upgrade is not committed, so an upgrade that is about to roll back never shows as successful. With `commit = yes` it runs `install commit` and verifies the Committed state. Add your own health checks in the marked place. | off |

### Arista EOS scope

Supported: standard EOS upgrades with a reload on tested fixed-configuration switches, booting a `.swi` image from `flash:`.

Not supported: Smart System Upgrade (SSU), ISSU, dual supervisors, automatic image cleanup, automatic MLAG sequencing.

> **MLAG: upgrade one peer at a time.** The order of the peers stays with the operator. Steps 1, 4 and 5 show the MLAG state; step 4 does not reload when MLAG is active and the peer is not `Connected` or the peer-link is not `Up`.

Manual checks before step 2 (step 1 cannot do these):

- Free flash space is larger than the image size. Step 1 prints the free space; the image size is shown in the Netpicker file uploader.
- Release notes for the new EOS version.
- The MLAG peer is healthy and is not being upgraded at the same time.

What each step checks:

| Step | Checks | Backups |
| --- | --- | --- |
| `step1_precheck` | Rejects files that are not `.swi` or have no version in the name. Compares the running version exactly with the target and fails when the running version cannot be read. Shows the boot image, MLAG status and free flash space. Reports "automated prechecks passed" plus the manual checks that remain. No MD5 check. | off |
| `step2_stage_image` | Checks whether the image exists before any MD5 check. Missing: copy with `write_file()`, then check the MD5 the switch calculates. Present with the right MD5: skip. Present with a wrong MD5: stop; it is never deleted or overwritten. | off |
| `step3_activate` | Checks the image MD5, reads and logs the previous boot image (stops if it cannot be read), sets `boot system`, compares the configured boot image (`flash:` and `flash:/` are treated the same). If it did not apply, restores the previous image and verifies the restore before saying so. No `write memory`: EOS saves `boot system` to `flash:boot-config` straight away. | before and after |
| `step4_reload` | Checks the boot image and its MD5 and shows MLAG status. Runs `reload` and answers only the expected `[confirm]` prompt. Unsaved config changes: answers `cancel` and stops, so the operator saves or discards them. MLAG warnings or unexpected questions: declines and stops. Reports **initiated** when the connection drops after confirming, **unconfirmed** when it does not, and fails when the connection drops before confirming. Schedule this job in Netpicker for the maintenance window. | before only (the switch reloads) |
| `step5_postcheck` | Read-only. Validates the target version from the filename, compares it exactly with the running version, checks the configured boot image, and shows uptime and MLAG status. Add your own health checks in the marked place. | off |

### Juniper Junos scope

Supported: tested standalone Junos devices with a single Routing Engine, upgraded with a standard `.tgz` package and `request system software add`.

Not supported: Virtual Chassis, dual Routing Engines, Junos OS Evolved, VM Host, ISSU, NSSU. Packages that are not `.tgz`, or whose name contains `vmhost` or `evo`, are rejected.

Manual checks and preparation before step 2 (step 1 cannot do these):

- Free space in `/var/tmp` is enough for the package and the install. Step 1 prints the storage; the package size is shown in the Netpicker file uploader. If space is short, run `request system storage cleanup` by hand; the jobs never clean up.
- Release notes for the new version.
- Console access and a maintenance window for the reboot.

Before step 4, confirm that step 3 reported `[SUCCESS]`. Step 4 is a generic reboot job and does not check the installation itself.

Rollback: before the reboot, `request system software rollback` removes the pending install on many platforms, but not on all; it depends on the platform and release. The jobs do not roll back automatically. Cancelling a scheduled reboot does not remove the installed software.

What each step checks:

| Step | Checks | Backups |
| --- | --- | --- |
| `step1_precheck` | Rejects unsupported package names and unrecognised versions. Compares the running version exactly with the target and fails when the running version or model cannot be read. Fails on Virtual Chassis (more than one member), two Routing Engines, Junos OS Evolved/VM Host, or `show chassis routing-engine` output it does not recognise. Fails on a scheduled reboot, warns on alarms, shows storage. Reports "automated prechecks passed" plus the manual storage check. No MD5 check. | off |
| `step2_stage_image` | Package missing: copy with `write_file()` to the full path `/var/tmp/<package>` (`IMAGE_DIR`), check it is there and check the MD5 the device calculates. The MD5 check stays because the Junos restore YAML (`juniper_junos.yml`) only defines a success match for its checksum step and has short copy timeouts. Present with the right MD5: no copy. Present with a wrong MD5: stop; it is never deleted or overwritten. Optional `validate` (default no) must report `Validation succeeded`. | off |
| `step3_activate` | Checks the package MD5, rechecks standalone / single Routing Engine / no scheduled reboot, runs `request system software add <package> no-copy` (timeout in `INSTALL_TIMEOUT`). Reports success only when Junos says a reboot is required to finish the install; empty, unexpected or error output fails. Nothing reboots. | before and after |
| `step4_reload` | Validates `action` and `reboot_minutes` (1-1440). Cancel: verified with `show system reboot`. Schedule: refuses when a reboot is already scheduled, answers only the expected `[yes,no]` question, and verifies `reboot requested` in `show system reboot`. | off |
| `step5_postcheck` | Read-only. Rejects unrecognised versions, shows the expected and running version, boot time and alarms, and compares the versions exactly. Add your own health checks in the marked place. | off |

## Creating an Automation Job

Here is a minimal example:

```python
from comfy.automate import job


@job(platform=['cisco_ios', 'cisco_xe'])
def set_interface_description(device, interface_name, description):
    device.cli.send_config_set([f"interface {interface_name}", f"description {description}"])
    device.cli("write memory")
    print(f"Description set on {interface_name}")
```

A more complete example with input validation, pre-checks, and post-checks:

```python
from comfy.automate import job


@job(platform=['cisco_ios', 'cisco_xe'])
def create_vlan(device, vlan_id, vlan_name):
    """Create a VLAN and verify it exists. Rollback: delete_vlan."""
    vlan_id = str(vlan_id).strip()
    vlan_name = str(vlan_name).strip()

    if not vlan_name:
        raise ValueError("vlan_name cannot be empty.")

    if not vlan_id.isdigit() or not (1 <= int(vlan_id) <= 4094):
        raise ValueError("vlan_id must be a number between 1 and 4094.")

    existing = device.cli(f"show vlan id {vlan_id}")
    if "active" in existing.lower() or "suspended" in existing.lower():
        print(f"[SKIP] VLAN {vlan_id} already exists on {device.name}. No changes made.")
        return

    print(f"[PRE-CHECK] VLAN {vlan_id} does not exist. Proceeding...")

    device.cli.send_config_set([
        f"vlan {vlan_id}",
        f"name {vlan_name}",
    ])
    device.cli("write memory")
    print(f"[EXEC] Configuration saved on {device.name}.")

    verification = device.cli(f"show vlan id {vlan_id}")
    if "active" not in verification.lower() and "suspended" not in verification.lower():
        raise RuntimeError(f"VLAN {vlan_id} creation could not be verified on {device.name}.")

    print(f"[SUCCESS] VLAN {vlan_id} ('{vlan_name}') created successfully on {device.name}.")
```

## Common Job Pattern

The configuration examples follow a consistent structure:

1. Normalize and validate inputs.
2. Run a pre-check with a show command.
3. Skip safely if the desired state already exists or prerequisites are missing.
4. Apply configuration with `device.cli.send_config_set([...])`.
5. Save the configuration with `device.cli("write memory")`.
6. Run a post-check to verify the intended state.
7. Raise an exception when validation or verification fails so Netpicker records the job as failed.

This pattern keeps jobs predictable and makes repeated runs safer.

## The `@job` Decorator

The `platform` argument specifies which device platforms can run the job.

- Use a list for exact platform matches, such as `['cisco_ios', 'cisco_xe']`.
- Use a string for a single platform or wildcard selector, such as `'cisco*'`.
- Platform names should match Netmiko platform types used by Netpicker.

## Function Arguments

- `device`: The Netpicker device object. The examples use attributes such as `device.name`, `device.ipaddress`, and `device.platform`.
- Custom arguments: Any parameters after `device`, such as `vlan_id`, `interface_name`, `description`, or `next_hop`, are job inputs.

## Interacting With Devices

Netpicker exposes CLI access through `device.cli`.

### Show Commands

Use `device.cli("...")` for operational commands:

```python
output = device.cli("show vlan brief")
output = device.cli("show running-config interface GigabitEthernet0/1")
```

Use show commands for pre-checks, post-checks, and read-only jobs.

### Configuration Changes

Use `device.cli.send_config_set([...])` to send configuration commands:

```python
device.cli.send_config_set([
    "interface GigabitEthernet0/1",
    "description Uplink to Core Switch",
])
device.cli("write memory")
```

`send_config_set` automatically handles entering and exiting configuration mode. Save persistent changes with `device.cli("write memory")` after `send_config_set` completes.

## Logging and Output

- Use `print()` for execution messages. Netpicker captures this output in job execution details.
- Use clear status prefixes such as `[PRE-CHECK]`, `[EXEC]`, `[SUCCESS]`, `[SKIP]`, `[FAILED]`, and `[ERROR]` to make job output easy to scan.

## Return Values

Jobs may return values that Netpicker can use in workflows. If no return value is needed, rely on `print()` messages and exceptions to signal success or failure.

## Tests

The `tests/` directory contains YAML-based job test data. For example, `tests/ensure_acl_bound.yaml` defines mocked CLI responses and expected outcomes for `ensure_acl_bound`.

---

For more details on Netpicker, visit [netpicker.io](https://netpicker.io/).
For knowledge base articles on network automation jobs, see the [Netpicker Network Automation KB](https://netpicker.io/category/knowledge-base/network-automation/).
For in-depth Netmiko information, refer to the [official Netmiko documentation](https://ktbyers.github.io/netmiko/docs/netmiko/).
