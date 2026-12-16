import re

from comfy.automate import job

# Job:       cisco_nxos_step2_stage_image
# Purpose:   Copy the image to bootflash and check its MD5. No config change, no reload.
#            An existing file with a wrong MD5 is never deleted or overwritten: remove it by hand.
# Platform:  Cisco NX-OS with a single image file (nxos*.bin), e.g. Nexus 9000 and Nexus 3000
# Variables: file_tag - tag of the uploaded .bin image
# Next:      cisco_nxos_step3_activate

FLASH = "bootflash:"
TRANSFER_TIMEOUT = 3 * 60 * 60  # seconds


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"show file {path} md5sum", read_timeout=900)
    match = re.search(r"\b([0-9a-fA-F]{32})\b", output)
    return match.group(1).lower() if match else None


@job(platform=['cisco_nxos'], backup_before=False, backup_after=False)
def cisco_nxos_step2_stage_image(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    expected = image.md5.lower()
    version = device.cli("show version")
    flash = device.cli(f"dir {FLASH}")
    files = [line.split()[-1] for line in flash.splitlines() if line.split()]
    problems = []

    # 1. Step 1 conditions, checked again in case step 1 was skipped
    if "kickstart image file is" in version.lower():
        problems.append("Step 1: device uses a kickstart + system image pair. Not supported by these jobs.")
    if "ha-standby" in device.cli("show module"):
        problems.append("Step 1: device has a standby supervisor. Dual supervisors are not supported.")

    free = re.search(r"(\d+) bytes free", flash)
    size = getattr(image, "size", None)  # only in newer Netpicker versions
    if image.filename not in files and size and free and size > int(free.group(1)):
        problems.append("Step 1: not enough free bootflash space for the image.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Fix them, or run cisco_nxos_step1_precheck. Nothing changed.")

    # 2. Is the image already on bootflash? (exact filename match)
    if image.filename in files:
        actual = calculated_md5(device, path)
        if actual == expected:
            print(f"[SKIP] {path} is already on bootflash and its MD5 is correct ({actual}).")
            return
        print(f"[FAILED] {path} already exists with a different MD5.")
        print(f"         Expected:     {expected}")
        print(f"         On bootflash: {actual or 'could not be calculated'}")
        raise RuntimeError(f"Not overwriting {path}. Delete it by hand ('delete {path} no-prompt') and run this job again.")

    # 3. Not on bootflash yet: copy it (write_file runs the checksum check set up in Netpicker)
    print(f"{path} is not on bootflash. Copying...")
    if not device.write_file(file_tag, image.filename, timeout=TRANSFER_TIMEOUT):
        raise RuntimeError("File transfer failed.")

    # 4. Check the MD5 calculated by the device itself.
    #    You can remove this step if your Netpicker setup always verifies the checksum in write_file.
    actual = calculated_md5(device, path)
    if actual != expected:
        raise RuntimeError(f"MD5 after transfer is {actual or 'unknown'}, expected {expected}.")

    print(f"[SUCCESS] {path} copied, MD5 {actual}. Next: cisco_nxos_step3_activate.")
