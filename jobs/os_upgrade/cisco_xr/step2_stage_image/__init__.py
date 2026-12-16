import re

from comfy.automate import job

# Job:       cisco_xr_step2_stage_image
# Purpose:   Copy the ISO to harddisk and check its MD5. No install and no reload.
#            An existing file with a wrong MD5 is never deleted or overwritten.
# Platform:  Modern Cisco IOS XR/eXR using one .iso or Golden ISO (GISO)
# Variables: file_tag - tag of the uploaded .iso image
# Next:      cisco_xr_step3_activate

IMAGE_DIR = "/harddisk:/"
TRANSFER_TIMEOUT = 3 * 60 * 60  # seconds


def calculated_md5(device, path):
    """MD5 calculated by the router, or None if it could not be calculated."""
    output = device.cli.send_command(f"show md5 file {path}", read_timeout=900)
    match = re.search(r"\b([0-9a-fA-F]{32})\b", output)
    return match.group(1).lower() if match else None


@job(platform=['cisco_xr'], backup_before=False, backup_after=False)
def cisco_xr_step2_stage_image(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{IMAGE_DIR}{image.filename}"
    expected = image.md5.lower()

    # 1. Validate the filename before using it in CLI commands.
    safe_name = re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.iso", image.filename, flags=re.IGNORECASE)
    if not safe_name or not re.search(r"(?<!\d)\d+\.\d+\.\d+(?!\d)", image.filename):
        raise ValueError(f"{image.filename} is not a supported IOS XR .iso image name.")

    # 2. Do not copy files while another IOS XR install operation is running.
    request = device.cli("show install request")
    if "no install operation in progress" not in request.lower():
        raise RuntimeError("Step 1: an install operation may already be in progress. "
                           "Wait for it, or run cisco_xr_step1_precheck. Nothing changed.")

    # 3. Check harddisk space when Netpicker provides the image size.
    storage = device.cli("dir harddisk:")
    files = [line.split()[-1].split("/")[-1] for line in storage.splitlines() if line.split()]
    free = re.search(r"(\d+)\s+bytes free", storage, flags=re.IGNORECASE)
    size = getattr(image, "size", None)
    if image.filename not in files and size and free and int(size) > int(free.group(1)):
        raise RuntimeError("Step 1: not enough free harddisk space for the ISO. "
                           "Free up space, or run cisco_xr_step1_precheck. Nothing changed.")

    # 4. If the ISO already exists, verify it instead of overwriting it.
    if image.filename in files:
        actual = calculated_md5(device, path)
        if actual == expected:
            print(f"[SKIP] {path} is already on the router and its MD5 is correct ({actual}).")
            return

        print(f"[FAILED] {path} already exists with a different MD5.")
        print(f"         Expected:  {expected}")
        print(f"         On router: {actual or 'could not be calculated'}")
        raise RuntimeError(
            f"Not overwriting {path}. Delete it by hand and run this job again."
        )

    # 5. Copy the ISO. The Cisco XR file-transfer setup places it on harddisk:.
    print(f"{path} is not on the router. Copying...")
    if not device.write_file(file_tag, image.filename, timeout=TRANSFER_TIMEOUT):
        raise RuntimeError("File transfer failed.")

    # 6. Check the transferred file using the router's own MD5 command.
    actual = calculated_md5(device, path)
    if actual != expected:
        raise RuntimeError(f"MD5 after transfer is {actual or 'unknown'}, expected {expected}.")

    print(f"[SUCCESS] {path} copied, MD5 {actual}. Next: cisco_xr_step3_activate.")
