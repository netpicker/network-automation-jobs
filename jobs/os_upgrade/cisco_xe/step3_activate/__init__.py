import re

from comfy.automate import job

# Job:       cisco_xe_step3_activate
# Purpose:   "install activate" the added version. THE DEVICE RELOADS. Run it in the maintenance window.
#            There is no step 4: activating already reloads the device.
#            IMPORTANT: run cisco_xe_step5_postcheck and commit before the auto-abort timer
#            expires, or the device rolls back to the old version.
# Platform:  Cisco IOS-XE 16.x/17.x in install mode (packages.conf)
# Variables: file_tag           - tag of the uploaded .bin image
#            auto_abort_minutes - minutes before an uncommitted upgrade rolls back, 30-1200, e.g. 120
# Rollback:  Before commit: "install abort", or let the auto-abort timer expire.
# Next:      cisco_xe_step5_postcheck (after the reload)


def version_of(text):
    """'cat9k_iosxe.17.09.04a.SPA.bin' or '17.9.4a.0.6' -> '17.09.04a'."""
    match = re.search(r"(\d+)\.(\d+)\.(\d+)([a-z]?)", text)
    return f"{int(match[1])}.{int(match[2]):02d}.{int(match[3]):02d}{match[4]}" if match else None


# Reloads the device: backup before only, the device is down when this job ends.
@job(platform=['cisco_xe', 'cisco_ios'], backup_before=True, backup_after=False)
def cisco_xe_step3_activate(device, file_tag: str, auto_abort_minutes: int = 120):
    image = device.file(file_tag)
    target = version_of(image.filename)
    minutes = str(auto_abort_minutes).strip()

    # 1. Check the inputs
    if not target:
        raise ValueError(f"No IOS-XE version (like 17.09.04a) found in the filename {image.filename}.")
    if not (minutes.isdigit() and 30 <= int(minutes) <= 1200):
        raise ValueError(f"auto_abort_minutes must be a whole number from 30 to 1200, not '{minutes}'.")

    # 2. Must be in install mode: the device booted packages.conf
    if not re.search(r'System image file is "[^"]*packages\.conf"', device.cli("show version")):
        raise RuntimeError("Device is not in install mode (system image is not packages.conf). Nothing changed.")

    # 3. The target must be the only added (Inactive) package, and nothing may be uncommitted
    entries = re.findall(r"^\s*IMG\s+([IUCD])\s+(\S+)", device.cli("show install summary"), flags=re.MULTILINE)
    uncommitted = [v for state, v in entries if state in ("U", "D")]
    inactive = [v for state, v in entries if state == "I"]
    if uncommitted:
        raise RuntimeError(f"An install is not committed ({uncommitted}). Commit or abort it first. Nothing changed.")
    if not any(version_of(v) == target for v in inactive):
        raise RuntimeError(f"{target} is not added. Run cisco_xe_step2_stage_image first. Nothing changed.")
    if len(inactive) > 1:
        raise RuntimeError(f"Other packages are added too ({inactive}). Run 'install remove inactive' by hand first.")

    # 4. Activate and answer the confirmation prompt(s) with "y"
    print(f"Activating {target} with a {minutes} minute auto-abort timer. {device.name} will reload.")
    confirmed = False
    try:
        output = device.cli.send_command_timing(f"install activate auto-abort-timer {minutes}", read_timeout=300, last_read=10)
        print(output)
        for _ in range(3):  # some releases ask more than once
            if "[y/n]" not in output.lower() or "FAILED" in output:
                break
            confirmed = True
            output = device.cli.send_command_timing("y", read_timeout=1800, last_read=60)
            print(output)
    except Exception as e:
        if not confirmed:
            raise RuntimeError(f"Connection lost before activation was confirmed ({e}). Check 'show install summary'.")
        print(f"Connection lost after confirming the activation ({type(e).__name__}).")
        print(f"[INITIATED] Activation of {target} started; the reload is expected but NOT confirmed.")
        print(f"When the device is back, run cisco_xe_step5_postcheck and commit within {minutes} minutes.")
        return

    # 5. No connection loss: decide from the output
    if "FAILED" in output:
        raise RuntimeError("install activate failed. See the output above.")
    if not confirmed:
        raise RuntimeError("No activation prompt was seen. Activation is NOT confirmed. Check 'show install summary'.")

    print(f"[UNCONFIRMED] Activation of {target} was confirmed on the device, but no reload was seen yet.")
    print(f"Check the device. When it is back on {target}, run cisco_xe_step5_postcheck within {minutes} minutes.")
