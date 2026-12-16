import re

from comfy.automate import job

# Job:       cisco_nxos_step4_reload
# Purpose:   !!! RELOADS THE DEVICE IMMEDIATELY when the checks pass. There is no delay and
#            no cancel: NX-OS has no "reload in". Run it only inside the maintenance window.
#            Unsaved config changes are lost (the boot statement is checked to be saved).
#            The reload does not finish the upgrade: run step 5 after the device is back.
# Platform:  Cisco NX-OS with a single image file (nxos*.bin), e.g. Nexus 9000 and Nexus 3000
# Variables: file_tag - tag of the uploaded .bin image
# Rollback:  After the reload: set the old boot statement (printed by step 3), save, reload.
# Next:      cisco_nxos_step5_postcheck (after the reload)

FLASH = "bootflash:"


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"show file {path} md5sum", read_timeout=900)
    match = re.search(r"\b([0-9a-fA-F]{32})\b", output)
    return match.group(1).lower() if match else None


def boot_images(device, command):
    """The image names of the 'boot nxos' lines, e.g. 'boot nxos bootflash:/x.bin' -> 'x.bin'."""
    return [line.split()[2].split(":")[-1].lstrip("/")
            for line in device.cli(command).splitlines() if line.strip().startswith("boot nxos")]


# No config change here, so no backups. Step 3 already took them.
@job(platform=['cisco_nxos'], backup_before=False, backup_after=False)
def cisco_nxos_step4_reload(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    version = device.cli("show version")
    problems = []

    # 1. Already running the new image: no reload needed
    running = re.search(r"(?:NXOS|system) image file is:\s*(\S+)", version, flags=re.IGNORECASE)
    if running and running.group(1).split("/")[-1] == image.filename:
        print(f"[SKIP] Already running {image.filename}. Not reloading. Next: cisco_nxos_step5_postcheck.")
        return

    # 2. Step 1, 2 and 3 conditions, checked again right before the reload
    if "kickstart image file is" in version.lower():
        problems.append("Step 1: device uses a kickstart + system image pair. Not supported by these jobs.")
    if "ha-standby" in device.cli("show module"):
        problems.append("Step 1: device has a standby supervisor. Dual supervisors are not supported.")
    if calculated_md5(device, path) != image.md5.lower():
        problems.append(f"Step 2: {path} is missing or its MD5 is wrong. Run cisco_nxos_step2_stage_image.")
    if boot_images(device, "show startup-config | include ^boot") != [image.filename]:
        problems.append(f"Step 3: the saved config does not boot {path}. Run cisco_nxos_step3_activate.")
    if boot_images(device, "show running-config | include ^boot") != [image.filename]:
        problems.append(f"Step 3: the running config does not boot {path}. Run cisco_nxos_step3_activate.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Not reloading.")

    # 3. Reload now and answer the prompt "This command will reboot the system. (y/n)?"
    print(f"[WARNING] All checks passed. {device.name} reloads NOW into {path}.")
    output = device.cli.send_command_timing("reload")
    if "y/n" not in output.lower():
        raise RuntimeError(f"Unexpected answer to 'reload', not reloading:\n{output}")
    try:
        device.cli.send_command_timing("y")
    except Exception:
        pass  # expected: the session closes when the device reloads

    print(f"[SUCCESS] Reload started on {device.name}.")
    print("The upgrade is NOT complete yet: when the device is back, run cisco_nxos_step5_postcheck.")
