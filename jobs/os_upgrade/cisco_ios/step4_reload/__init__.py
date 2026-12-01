import re

from comfy.automate import job

# Job:       cisco_ios_step4_reload
# Purpose:   Schedule ("reload in N") or cancel the reload into the new image.
#            Scheduling a reload does not finish the upgrade: run step 5 after the reload.
# Platform:  Cisco IOS, and IOS-XE in bundle mode (.bin)
# Variables: file_tag       - tag of the uploaded .bin image (not used by "cancel")
#            action         - "schedule" or "cancel"
#            reload_minutes - minutes until the reload, 1-1440, e.g. 30
# Rollback:  Before the reload: run this job with action = "cancel".
# Next:      cisco_ios_step5_postcheck (after the reload)

FLASH = "flash:"


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"verify /md5 {path}", read_timeout=900)
    match = re.search(r"=\s*([0-9a-fA-F]{32})", output)
    return match.group(1).lower() if match else None


def reload_scheduled(device):
    return "no reload is scheduled" not in device.cli("show reload").lower()


# No config change here, so no backups. Step 3 already took them.
@job(platform=['cisco_ios', 'cisco_xe'], backup_before=False, backup_after=False)
def cisco_ios_step4_reload(device, file_tag: str, action: str = "schedule", reload_minutes: int = 30):
    action = str(action).strip().lower()
    minutes = str(reload_minutes).strip()

    # 1. Check the inputs
    if action not in ("schedule", "cancel"):
        raise ValueError(f"action must be 'schedule' or 'cancel', not '{action}'.")
    if action == "schedule" and not (minutes.isdigit() and 1 <= int(minutes) <= 1440):
        raise ValueError(f"reload_minutes must be a whole number from 1 to 1440, not '{minutes}'.")

    # 2. Cancel a scheduled reload
    if action == "cancel":
        if not reload_scheduled(device):
            print("[SKIP] No reload is scheduled.")
            return
        device.cli.send_command_timing("reload cancel")
        if reload_scheduled(device):
            raise RuntimeError("The reload is still scheduled. Run 'reload cancel' by hand.")
        print("[SUCCESS] The scheduled reload is cancelled.")
        return

    # 3. Do not replace a reload that is already scheduled
    if reload_scheduled(device):
        raise RuntimeError("A reload is already scheduled. Cancel it first (action = cancel).")

    # 4. The saved config must boot the new image first, and the image must be intact
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    saved = [line.split()[-1] for line in device.cli("show startup-config | include ^boot system").splitlines()
             if line.strip().startswith("boot system")]
    if not saved or saved[0] != path:
        raise RuntimeError(f"The saved config does not boot {path} first. Run cisco_ios_step3_activate first.")
    if calculated_md5(device, path) != image.md5.lower():
        raise RuntimeError(f"{path} is missing or its MD5 is wrong. Not reloading.")

    # 5. Schedule the reload and answer the prompts
    output = device.cli.send_command_timing(f"reload in {minutes}")
    if "[yes/no]" in output:
        output = device.cli.send_command_timing("no")  # do not save unchecked config changes
    if "[confirm]" in output:
        device.cli.send_command_timing("")

    # 6. Check it is scheduled
    status = device.cli("show reload")
    print(status)
    if "reload scheduled" not in status.lower():
        raise RuntimeError("The reload could not be scheduled.")

    print(f"[SUCCESS] Reload scheduled in {minutes} minutes, into {path}.")
    print("The upgrade is NOT complete yet: after the reload, run cisco_ios_step5_postcheck.")
