import re

from comfy.automate import job

# Job:       cisco_nxos_step3_activate
# Purpose:   Check the image is compatible, make it the boot image ("boot nxos") and save.
#            Does not reload. The old image stays on bootflash as the rollback image.
# Platform:  Cisco NX-OS with a single image file (nxos*.bin), e.g. Nexus 9000 and Nexus 3000
# Variables: file_tag - tag of the uploaded .bin image
# Rollback:  Put back the old boot statement printed in the log, then "copy running-config startup-config".
# Next:      cisco_nxos_step4_reload

FLASH = "bootflash:"
SHOW_RUNNING = "show running-config | include ^boot"
SHOW_STARTUP = "show startup-config | include ^boot"


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"show file {path} md5sum", read_timeout=900)
    match = re.search(r"\b([0-9a-fA-F]{32})\b", output)
    return match.group(1).lower() if match else None


def boot_lines(device, command):
    """The 'boot nxos' lines, in order."""
    return [line.strip() for line in device.cli(command).splitlines() if line.strip().startswith("boot nxos")]


def images(lines):
    """Only the image names, e.g. 'boot nxos bootflash:/x.bin sup-1' -> 'x.bin'."""
    return [line.split()[2].split(":")[-1].lstrip("/") for line in lines]


def save(device):
    device.cli.send_command("copy running-config startup-config", read_timeout=300)


# Changes the boot config: take a backup before and after.
@job(platform=['cisco_nxos'], backup_before=True, backup_after=True)
def cisco_nxos_step3_activate(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    version = device.cli("show version")
    problems = []

    # 1. Step 1 and step 2 conditions, checked again in case a step was skipped
    if "kickstart image file is" in version.lower():
        problems.append("Step 1: device uses a kickstart + system image pair. Not supported by these jobs.")
    if "ha-standby" in device.cli("show module"):
        problems.append("Step 1: device has a standby supervisor. Dual supervisors are not supported.")
    if calculated_md5(device, path) != image.md5.lower():
        problems.append(f"Step 2: {path} is missing or its MD5 is wrong. Run cisco_nxos_step2_stage_image.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Nothing changed.")

    # 2. Compatibility check by the device itself (read-only, takes a few minutes).
    #    Every module must report the image as bootable ("yes").
    impact = device.cli.send_command(f"show install all impact nxos {path}", read_timeout=1800)
    print(impact)
    bootable = re.findall(r"^\s*\d+\s+(yes|no)\s+", impact, flags=re.MULTILINE)
    if not bootable or "no" in bootable:
        raise RuntimeError("The compatibility check does not report the image as bootable on every module. Nothing changed.")

    # 3. Log the current boot statement
    old_boot = boot_lines(device, SHOW_RUNNING)
    print("Current boot statement:")
    for line in old_boot or ["(none)"]:
        print(f"  {line}")

    # 4. Set the new boot image (the device verifies the image, this can take a while)
    device.cli.send_config_set(["no boot nxos", f"boot nxos {path}"], read_timeout=600)

    # 5. Check the running config, save, then check the saved config
    saved = False
    if images(boot_lines(device, SHOW_RUNNING)) == [image.filename]:
        save(device)
        saved = True
        if images(boot_lines(device, SHOW_STARTUP)) == [image.filename]:
            print(f"New boot statement (running and saved): boot nxos {path}")
            print(f"[SUCCESS] {path} is the boot image. Next: cisco_nxos_step4_reload.")
            return

    # 6. Something did not apply: put the old boot statement back and check that too
    print("[FAILED] The new boot statement was not applied as expected. Restoring the old one.")
    device.cli.send_config_set(["no boot nxos"] + old_boot, read_timeout=600)
    if saved:
        save(device)

    restored = images(boot_lines(device, SHOW_RUNNING)) == images(old_boot)
    if saved:
        restored = restored and images(boot_lines(device, SHOW_STARTUP)) == images(old_boot)

    if restored:
        raise RuntimeError("Boot change failed. The old boot statement is restored.")
    raise RuntimeError("Boot change failed AND the restore could not be verified. Check the boot statement by hand.")
