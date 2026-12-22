import re

from comfy.automate import job

# Job:       cisco_xe_step5_postcheck
# Purpose:   After the reload, check the new version runs and the stack is healthy, then
#            optionally "install commit". Run it BEFORE the auto-abort timer expires.
#            commit = no (default) only checks, and FAILS while the upgrade is not committed, so an
#            upgrade that is about to roll back never shows as successful.
#            Set commit = yes to make the upgrade permanent.
#            Run it in its own pipeline or job, when the devices are back.
#            Add your own health checks (interfaces, routing, ...) in part 4 below.
# Platform:  Cisco IOS-XE 16.x/17.x in install mode (packages.conf)
# Variables: file_tag - tag of the uploaded .bin image
#            commit   - yes to run "install commit" when the checks pass
# Rollback:  Before commit: "install abort". After commit: "install rollback to id <id>".

INSTALL_TIMEOUT = 60 * 60  # seconds


def version_of(text):
    """'cat9k_iosxe.17.09.04a.SPA.bin', 'isr4300-universalk9.17.09.04a.SPA.bin' or '17.9.4a.0.6' -> '17.09.04a'."""
    # Not directly after a letter or digit: the 9 of "universalk9" is not part of the version
    match = re.search(r"(?<![A-Za-z0-9])(\d+)\.(\d+)\.(\d+)([a-z]?)", text)
    return f"{int(match[1])}.{int(match[2]):02d}.{int(match[3]):02d}{match[4]}" if match else None


def install_state(summary, target):
    """State of the target in 'show install summary': I (added), U (not committed), C (committed) or None."""
    for state, v in re.findall(r"^\s*IMG\s+([IUCD])\s+(\S+)", summary, flags=re.MULTILINE):
        if version_of(v) == target:
            return state
    return None


@job(platform=['cisco_xe', 'cisco_ios'], backup_before=False, backup_after=False)
def cisco_xe_step5_postcheck(device, file_tag: str, commit: bool = False):
    image = device.file(file_tag)
    target = version_of(image.filename)
    if not target:
        raise ValueError(f"No IOS-XE version (like 17.09.04a) found in the filename {image.filename}.")

    # 1. Show the install state, including the auto-abort timer line
    summary = device.cli("show install summary")
    print(summary)
    timer = re.search(r"Auto abort timer:\s*(.+)", summary)
    timer = timer.group(1).strip() if timer else "not shown"
    rollback_note = (f"Auto-abort timer: {timer}. If it is active the device rolls back when it expires; "
                     "otherwise run 'install abort' to roll back.")

    # 2. Running the new version, in install mode?
    version = device.cli("show version")
    running = re.search(r"Cisco IOS XE Software, Version (\S+)", version)
    print(f"Target version:  {target}")
    print(f"Running version: {running.group(1) if running else 'unknown'}")
    if not running or version_of(running.group(1)) != target:
        raise RuntimeError(f"Step 3: not running {target}. Complete cisco_xe_step3_activate and the reload. "
                           f"Not committing. {rollback_note}")
    if not re.search(r'System image file is "[^"]*packages\.conf"', version):
        raise RuntimeError("Step 1: device is not in install mode (system image is not packages.conf). Not committing.")

    state = install_state(summary, target)
    if state not in ("U", "C"):
        raise RuntimeError(f"Step 3: {target} is running but its install state is {state}, not activated. "
                           f"Check 'show install summary'. Not committing.")

    # 3. Stack health: every member Ready (also checked when already committed)
    members = re.findall(r"^\s*\*?\s*(\d+)\s+(?:Active|Standby|Member)\s+\S+\s+\d+\s+\S+\s+(\S+)",
                         device.cli("show switch"), flags=re.MULTILINE)
    not_ready = [f"member {number} is {s}" for number, s in members if s != "Ready"]
    if not_ready:
        raise RuntimeError(f"Stack not healthy: {not_ready}. Not committing. {rollback_note}")
    if not members:
        print("[MANUAL] Could not read stack members from 'show switch'. On a switch, check the stack by hand.")

    # 4. Add your own health checks here (interfaces, neighbors, routes, ...)

    # 5. Commit, or report
    if state == "C":
        print(f"[SUCCESS] {device.name} is running {target} and it is committed.")
        return
    if str(commit).strip().lower() not in ("true", "yes"):
        print(f"Checks passed: {device.name} is healthy on {target}.")
        print(f"[FAILED] The upgrade is NOT committed (commit = no). Auto-abort timer: {timer}.")
        raise RuntimeError(f"{target} is not committed. Run this job with commit = yes before the auto-abort timer "
                           "expires, or the device rolls back.")

    output = device.cli.send_command("install commit", read_timeout=INSTALL_TIMEOUT)
    print(output)
    if "SUCCESS" not in output or "FAILED" in output:
        raise RuntimeError(f"install commit failed. See the output above. {rollback_note}")
    if install_state(device.cli("show install summary"), target) != "C":
        raise RuntimeError(f"{target} is not Committed after install commit. Check 'show install summary'.")

    print(f"[SUCCESS] {device.name} is running {target} and the upgrade is committed.")
