import re

from comfy.automate import job

# Job:       cisco_ios_step2_stage_image
# Purpose:   Copy the image to flash and check its MD5. No config change, no reload.
#            An existing file with a wrong MD5 is never deleted or overwritten: remove it by hand.
# Platform:  Cisco IOS, and IOS-XE in bundle mode (.bin)
# Variables: file_tag - tag of the uploaded .bin image
# Next:      cisco_ios_step3_activate

FLASH = "flash:"
MIN_IMAGE_SIZE = 3 * 1000 * 1000  # bytes. IOS images are larger; this catches test files and broken uploads
TRANSFER_TIMEOUT = 3 * 60 * 60  # seconds


def running_image(version):
    """Filename of the image the device booted, or None."""
    match = re.search(r'System image file is "([^"]+)"', version)
    return re.split(r"[:/]", match.group(1))[-1] if match else None


def device_family(version):
    """Image family of the device, e.g. 'c2960x' from '(C2960X-UNIVERSALK9-M)', or None if it cannot be compared."""
    match = re.search(r"Software \(([^)]+)\)", version)
    family = re.sub(r"_rp$", "", match.group(1).split("-")[0].lower()) if match else None
    # ISR 4000, ASR 1000, CSR1000v, ...: this name says nothing about the image filename
    return None if not family or "linux_iosd" in family else family


def image_problems(image, version):
    """Reasons why the uploaded file cannot be an IOS image for this device. The MD5 does not show this."""
    problems = []
    size = getattr(image, "size", None)  # only in newer Netpicker versions
    family = device_family(version)
    if not image.filename.lower().endswith(".bin"):
        problems.append(f"Step 1: {image.filename} is not a .bin image.")
    if size and size < MIN_IMAGE_SIZE:
        problems.append(f"Step 1: {image.filename} is only {size} bytes, too small for an IOS image.")
    if family and re.split(r"[-.]", image.filename.lower())[0] != family:
        problems.append(f"Step 1: {image.filename} is not an image for this device (its name must start with '{family}').")
    return problems


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"verify /md5 {path}", read_timeout=900)
    match = re.search(r"=\s*([0-9a-fA-F]{32})", output)
    return match.group(1).lower() if match else None


@job(platform=['cisco_ios', 'cisco_xe'], backup_before=False, backup_after=False)
def cisco_ios_step2_stage_image(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    expected = image.md5.lower()
    version = device.cli("show version")

    # 1. Already running the new image: nothing to copy
    if running_image(version) == image.filename:
        print(f"[SKIP] Already running {image.filename}. Nothing to copy.")
        return

    flash = device.cli(f"dir {FLASH}")
    files = [line.split()[-1] for line in flash.splitlines() if line.split()]
    problems = image_problems(image, version)

    # 2. Step 1 conditions, checked again in case step 1 was skipped
    if "packages.conf" in version:
        problems.append("Step 1: device boots in install mode (packages.conf). Use the cisco_xe jobs.")
    if "no reload is scheduled" not in device.cli("show reload").lower():
        problems.append("Step 1: a reload is already scheduled.")
    if len(re.findall(r"^\s*\*?\s*\d+\s+(Active|Master|Member|Standby)\s", device.cli("show switch"), flags=re.MULTILINE)) > 1:
        problems.append("Step 1: device is a switch stack. Stacks are not supported.")

    free = re.search(r"\((\d+) bytes free\)", flash)
    size = getattr(image, "size", None)  # only in newer Netpicker versions
    if image.filename not in files and size and free and size > int(free.group(1)):
        problems.append("Step 1: not enough free flash space for the image.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Fix them, or run cisco_ios_step1_precheck. Nothing changed.")

    # 3. Is the image already on flash? (exact filename match)
    if image.filename in files:
        actual = calculated_md5(device, path)
        if actual == expected:
            print(f"[SKIP] {path} is already on flash and its MD5 is correct ({actual}).")
            return
        print(f"[FAILED] {path} already exists with a different MD5.")
        print(f"         Expected: {expected}")
        print(f"         On flash: {actual or 'could not be calculated'}")
        raise RuntimeError(f"Not overwriting {path}. Delete it by hand ('delete /force {path}') and run this job again.")

    # 4. Not on flash yet: copy it (write_file runs the checksum check set up in Netpicker)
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

    # 5. Check the MD5 calculated by the device itself. Keep this: part 4 relies on it.
    actual = calculated_md5(device, path)
    if actual != expected:
        raise RuntimeError(f"MD5 after transfer is {actual or 'unknown'}, expected {expected}.")

    print(f"[SUCCESS] {path} copied, MD5 {actual}. Next: cisco_ios_step3_activate.")
