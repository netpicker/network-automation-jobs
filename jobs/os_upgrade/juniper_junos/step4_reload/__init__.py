from comfy.automate import job

# Job:       juniper_junos_step4_reload
# Purpose:   Schedule ("request system reboot in N") or cancel a reboot.
#            This is a generic reboot job: run it only after juniper_junos_step3_activate
#            reported [SUCCESS], so the device boots the new version.
#            Cancelling the reboot does NOT undo the installed software: it is still used at
#            the next reboot. See step 3 for rollback.
# Platform:  Standalone Junos devices with a single Routing Engine.
# Variables: action         - "schedule" or "cancel"
#            reboot_minutes - minutes until the reboot, 1-1440, e.g. 30 (not used by "cancel")
# Next:      juniper_junos_step5_postcheck (after the reboot)


def reboot_scheduled(device):
    return "no shutdown/reboot scheduled" not in device.cli("show system reboot").lower()


# No config change here, so no backups. Step 3 already took them.
@job(platform=['juniper_junos'], backup_before=False, backup_after=False)
def juniper_junos_step4_reload(device, action: str = "schedule", reboot_minutes: int = 30):
    action = str(action).strip().lower()
    minutes = str(reboot_minutes).strip()

    # 1. Check the inputs
    if action not in ("schedule", "cancel"):
        raise ValueError(f"action must be 'schedule' or 'cancel', not '{action}'.")
    if action == "schedule" and not (minutes.isdigit() and 1 <= int(minutes) <= 1440):
        raise ValueError(f"reboot_minutes must be a whole number from 1 to 1440, not '{minutes}'.")

    # 2. Cancel a scheduled reboot
    if action == "cancel":
        if not reboot_scheduled(device):
            print("[SKIP] No reboot is scheduled.")
            return
        output = device.cli.send_command_timing("clear system reboot")
        if "[yes,no]" in output:
            output = device.cli.send_command_timing("yes")
        print(output)
        if reboot_scheduled(device):
            raise RuntimeError("The reboot is still scheduled. Run 'clear system reboot' by hand.")
        print("[SUCCESS] The scheduled reboot is cancelled. The installed software is NOT removed.")
        return

    # 3. Do not replace a reboot that is already scheduled
    if reboot_scheduled(device):
        raise RuntimeError("A reboot is already scheduled. Cancel it first (action = cancel).")

    # 4. Schedule the reboot and answer the expected prompt only
    output = device.cli.send_command_timing(f"request system reboot in {minutes}")
    print(output)
    if "[yes,no]" not in output:
        raise RuntimeError("The expected 'Reboot the system ... [yes,no]' question did not appear. Nothing scheduled.")
    print(device.cli.send_command_timing("yes"))

    # 5. Check it is scheduled
    status = device.cli("show system reboot")
    print(status)
    if "reboot requested" not in status.lower():
        raise RuntimeError("The reboot could not be confirmed as scheduled. Check 'show system reboot'.")

    print(f"[SUCCESS] Reboot scheduled in {minutes} minutes. The upgrade is NOT complete yet.")
    print("After the reboot, run juniper_junos_step5_postcheck.")
