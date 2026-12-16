import re

from comfy.automate import job

# Job:       arista_eos_step2_stage_image
# Purpose:   Copy the image to flash and check its MD5. No config change, no reload.
#            An existing file with a wrong MD5 is never deleted or overwritten: remove it by hand.
# Platform:  Arista EOS on fixed-configuration switches (.swi images)
# Variables: file_tag - tag of the uploaded .swi image
# Next:      arista_eos_step3_activate

FLASH = "flash:"
TRANSFER_TIMEOUT = 3 * 60 * 60  # seconds


def calculated_md5(device, path):
    """MD5 calculated by the switch, or None if it could not be calculated."""
    output = device.cli.send_command(f"verify /md5 {path}", read_timeout=900)
    match = re.search(r"=\s*([0-9a-fA-F]{32})", output)
    return match.group(1).lower() if match else None


@job(platform=['arista_eos'], backup_before=False, backup_after=False)
def arista_eos_step2_stage_image(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    expected = image.md5.lower()

    # 1. Is the image already on flash? (exact filename match, before any MD5 check)
    flash = device.cli(f"dir {FLASH}")
    files = [line.split()[-1] for line in flash.splitlines() if line.split()]

    if image.filename in files:
        actual = calculated_md5(device, path)
        if actual == expected:
            print(f"[SKIP] {path} is already on flash and its MD5 is correct ({actual}).")
            return
        print(f"[FAILED] {path} already exists with a different MD5.")
        print(f"         Expected: {expected}")
        print(f"         On flash: {actual or 'could not be calculated'}")
        raise RuntimeError(f"Not overwriting {path}. Delete it by hand ('delete {path}') and run this job again.")

    # 2. Enough free space? (the image size is only available in newer Netpicker versions)
    free = re.search(r"\((\d+) bytes free\)", flash)
    size = getattr(image, "size", None)
    if size and free and size > int(free.group(1)):
        raise RuntimeError("Step 1: not enough free flash space for the image. Free up space, "
                           "or run arista_eos_step1_precheck. Nothing changed.")

    # 3. Not on flash yet: copy it (write_file runs the checksum check set up in Netpicker)
    print(f"{path} is not on flash. Copying...")
    if not device.write_file(file_tag, image.filename, timeout=TRANSFER_TIMEOUT):
        raise RuntimeError("File transfer failed.")

    # 4. Check the MD5 calculated by the switch itself.
    #    You can remove this step if your Netpicker setup always verifies the checksum in write_file.
    actual = calculated_md5(device, path)
    if actual != expected:
        raise RuntimeError(f"MD5 after transfer is {actual or 'unknown'}, expected {expected}.")

    print(f"[SUCCESS] {path} copied, MD5 {actual}. Next: arista_eos_step3_activate.")
