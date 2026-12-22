import re

from comfy.automate import job

# Job:       cisco_xe_step2_stage_image
# Purpose:   Copy the image, check its MD5 and run "install add". No reload, no config change.
#            An existing file with a wrong MD5 is never deleted or overwritten: remove it by hand.
#            Short on space? Run "install remove inactive" on the device by hand first.
# Platform:  Cisco IOS-XE 16.x/17.x in install mode (packages.conf)
# Variables: file_tag - tag of the uploaded .bin image
# Next:      cisco_xe_step3_activate

FLASH = "flash:"  # use "bootflash:" if flash: does not exist on your platform
TRANSFER_TIMEOUT = 3 * 60 * 60  # seconds
INSTALL_TIMEOUT = 60 * 60  # seconds


def version_of(text):
    """'cat9k_iosxe.17.09.04a.SPA.bin', 'isr4300-universalk9.17.09.04a.SPA.bin' or '17.9.4a.0.6' -> '17.09.04a'."""
    # Not directly after a letter or digit: the 9 of "universalk9" is not part of the version
    match = re.search(r"(?<![A-Za-z0-9])(\d+)\.(\d+)\.(\d+)([a-z]?)", text)
    return f"{int(match[1])}.{int(match[2]):02d}.{int(match[3]):02d}{match[4]}" if match else None


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"verify /md5 {path}", read_timeout=900)
    match = re.search(r"=\s*([0-9a-fA-F]{32})", output)
    return match.group(1).lower() if match else None


def install_state(device, target):
    """State of the target in 'show install summary': I (added), U (not committed), C (committed) or None."""
    for state, v in re.findall(r"^\s*IMG\s+([IUCD])\s+(\S+)", device.cli("show install summary"), flags=re.MULTILINE):
        if version_of(v) == target:
            return state
    return None


@job(platform=['cisco_xe', 'cisco_ios'], backup_before=False, backup_after=False)
def cisco_xe_step2_stage_image(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    expected = image.md5.lower()
    target = version_of(image.filename)
    if not target:
        raise ValueError(f"No IOS-XE version (like 17.09.04a) found in the filename {image.filename}.")

    # 1. Must be in install mode: the device booted packages.conf
    if not re.search(r'System image file is "[^"]*packages\.conf"', device.cli("show version")):
        raise RuntimeError("Step 1: device is not in install mode (system image is not packages.conf). Use the cisco_ios jobs.")

    # 2. Nothing to do if the target is already added or activated
    state = install_state(device, target)
    if state in ("I", "U", "C"):
        print(f"[SKIP] {target} is already in 'show install summary' (state {state}). Next: cisco_xe_step3_activate.")
        return

    # 3. Step 1 conditions, checked again in case step 1 was skipped
    flash = device.cli(f"dir {FLASH}")
    files = [line.split()[-1] for line in flash.splitlines() if line.split()]
    problems = []

    summary = device.cli("show install summary")
    if re.search(r"^\s*IMG\s+[UD]\s+", summary, flags=re.MULTILINE):
        problems.append("Step 1: an earlier install is not committed. Run 'install commit' or 'install abort' first.")
    if "no reload is scheduled" not in device.cli("show reload").lower():
        problems.append("Step 1: a reload is already scheduled.")
    free = re.search(r"\((\d+) bytes free\)", flash)
    size = getattr(image, "size", None)  # only in newer Netpicker versions
    if image.filename not in files and size and free and size > int(free.group(1)):
        problems.append("Step 1: not enough free flash space for the image.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Fix them, or run cisco_xe_step1_precheck. Nothing changed.")

    # 4. Is the image already on flash? (exact filename match)

    if image.filename in files:
        actual = calculated_md5(device, path)
        if actual != expected:
            print(f"[FAILED] {path} already exists with a different MD5.")
            print(f"         Expected: {expected}")
            print(f"         On flash: {actual or 'could not be calculated'}")
            raise RuntimeError(f"Not overwriting {path}. Delete it by hand ('delete /force {path}') and run this job again.")
        print(f"{path} is already on flash and its MD5 is correct ({actual}).")
    else:
        # 5. Not on flash yet: copy it (write_file runs the checksum check set up in Netpicker)
        print(f"{path} is not on flash. Copying...")
        try:
            copied = device.write_file(file_tag, image.filename, timeout=TRANSFER_TIMEOUT)
        except AttributeError as e:
            # Netpicker 2.8.4 can lose the result of a finished transfer ("'NoneType' object has no
            # attribute 'result'"). The MD5 check below then decides whether the copy is good.
            print(f"[WARNING] Netpicker did not return the transfer result ({e}). Checking the file on the device.")
            copied = True
        if not copied:
            raise RuntimeError("File transfer failed.")

        # Check the MD5 calculated by the device itself. Keep this: the copy above relies on it.
        actual = calculated_md5(device, path)
        if actual != expected:
            raise RuntimeError(f"MD5 after transfer is {actual or 'unknown'}, expected {expected}.")

    # 6. Unpack the image (takes 5-20 minutes)
    output = device.cli.send_command(f"install add file {path}", read_timeout=INSTALL_TIMEOUT)
    print(output)
    if "SUCCESS" not in output or "FAILED" in output:
        raise RuntimeError("install add failed. See the output above.")

    # 7. Check it is listed as added (Inactive)
    if install_state(device, target) != "I":
        raise RuntimeError(f"{target} is not listed as Inactive in 'show install summary' after install add.")

    print(f"[SUCCESS] {target} copied and added. Next: cisco_xe_step3_activate.")
