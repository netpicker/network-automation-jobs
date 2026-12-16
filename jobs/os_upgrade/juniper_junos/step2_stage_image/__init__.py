import re

from comfy.automate import job

# Job:       juniper_junos_step2_stage_image
# Purpose:   Copy the package to /var/tmp, check its MD5 and optionally validate it against
#            the current config. No install, no reboot.
#            An existing file with a wrong MD5 is never deleted or overwritten: remove it by hand.
#            Short on space? Run "request system storage cleanup" on the device by hand first.
# Platform:  Standalone Junos devices with a single Routing Engine, standard .tgz package install.
# Variables: file_tag - tag of the uploaded package (.tgz)
#            validate - yes to run "request system software validate" after the copy (default no)
# Next:      juniper_junos_step3_activate

IMAGE_DIR = "/var/tmp"  # the package is copied here (full path given to write_file)
TRANSFER_TIMEOUT = 3 * 60 * 60  # seconds
VALIDATE_TIMEOUT = 60 * 60  # seconds


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"file checksum md5 {path}", read_timeout=900)
    match = re.search(r"=\s*([0-9a-fA-F]{32})", output)
    return match.group(1).lower() if match else None


def free_bytes(storage):
    """Free space for /var/tmp from 'show system storage' ("Avail" column, e.g. 1.2G), or None.
    Uses the /var/tmp line, else the /var line. Approximate: Junos rounds the value."""
    units = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}
    for mount in ("/var/tmp", "/var"):
        for line in storage.splitlines():
            parts = line.split()
            avail = re.fullmatch(r"([\d.]+)([KMGT]?)", parts[3]) if len(parts) >= 6 else None
            if parts and parts[-1].endswith(mount) and avail:
                return int(float(avail.group(1)) * units[avail.group(2)])
    return None


@job(platform=['juniper_junos'], backup_before=False, backup_after=False)
def juniper_junos_step2_stage_image(device, file_tag: str, validate: bool = False):
    image = device.file(file_tag)
    path = f"{IMAGE_DIR}/{image.filename}"
    expected = image.md5.lower()

    listing = [line.strip() for line in device.cli(f"file list {path}").splitlines()]
    problems = []

    # 1. Step 1 conditions, checked again in case step 1 was skipped
    if len(re.findall(r"^\s*\d+\s+\(FPC\s+\d+\)", device.cli("show virtual-chassis"), flags=re.MULTILINE)) > 1:
        problems.append("Step 1: Virtual Chassis is not supported.")
    re_output = device.cli("show chassis routing-engine")
    if len(re.findall(r"Slot \d+:", re_output)) > 1 or "Routing Engine status" not in re_output:
        problems.append("Step 1: could not confirm a single Routing Engine.")
    if "no shutdown/reboot scheduled" not in device.cli("show system reboot").lower():
        problems.append("Step 1: a reboot is already scheduled.")
    size = getattr(image, "size", None)  # only in newer Netpicker versions
    free = free_bytes(device.cli("show system storage"))
    if path not in listing and size and free and size > free:
        problems.append(f"Step 1: not enough free space in {IMAGE_DIR} for the package. "
                        "Run 'request system storage cleanup' by hand.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Fix them, or run juniper_junos_step1_precheck. Nothing changed.")

    # 2. Is the package already in /var/tmp? (exact path match)

    if path in listing:
        actual = calculated_md5(device, path)
        if actual != expected:
            print(f"[FAILED] {path} already exists with a different MD5.")
            print(f"         Expected:  {expected}")
            print(f"         On device: {actual or 'could not be calculated'}")
            raise RuntimeError(f"Not overwriting {path}. Delete it by hand ('file delete {path}') and run this job again.")
        print(f"{path} is already on the device and its MD5 is correct ({actual}).")
    else:
        # 3. Not there yet: copy it to the full path. The restore YAML copies to exactly the
        #    destination given here; a bare filename would land in the user's home directory.
        print(f"{path} is not on the device. Copying...")
        if not device.write_file(file_tag, path, timeout=TRANSFER_TIMEOUT):
            raise RuntimeError("File transfer failed.")

        # Check the package is in /var/tmp and check the MD5 calculated by the device.
        # Keep the MD5 check: the Junos restore YAML does not reliably fail on a wrong checksum.
        if path not in [line.strip() for line in device.cli(f"file list {path}").splitlines()]:
            raise RuntimeError(f"{path} not found after the transfer.")
        actual = calculated_md5(device, path)
        if actual != expected:
            raise RuntimeError(f"MD5 after transfer is {actual or 'unknown'}, expected {expected}.")

    # 4. Optional: check the current config works with the new version
    if str(validate).lower() in ("true", "yes"):
        output = device.cli.send_command(f"request system software validate {path}", read_timeout=VALIDATE_TIMEOUT)
        print(output)
        if "validation succeeded" not in output.lower():
            raise RuntimeError("Validation did not report 'Validation succeeded'. See the output above.")

    print(f"[SUCCESS] {path} is staged. Next: juniper_junos_step3_activate.")
