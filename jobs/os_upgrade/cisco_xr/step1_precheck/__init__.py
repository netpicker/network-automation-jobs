import re

from comfy.automate import job

# Job:       cisco_xr_step1_precheck
# Purpose:   Read-only. Runs the automated prechecks for an IOS XR upgrade.
# Platform:  Modern Cisco IOS XR/eXR using one .iso or Golden ISO (GISO)
# Scope:     A standard ISO upgrade on a router with one active RP.
#            Not supported: classic PIE installs, SMUs/RPMs, ISSU, dual RPs.
# Variables: file_tag - tag of the uploaded .iso image
# Manual:    Check before you continue:
#            - Cisco's supported upgrade path and any intermediate release
#            - release notes, hardware support, FPD and ROMMON requirements
#            - configuration backup, console access and a maintenance window
#            - routing and service health
#            - enough working space to unpack and install the ISO
# Next:      cisco_xr_step2_stage_image

IMAGE_DIR = "harddisk:"


def software_id(output):
    """The hash or label printed by an IOS XR install summary."""
    match = (re.search(r"Software Hash\s*:\s*(\S+)", output, flags=re.IGNORECASE)
             or re.search(r"Label\s*:\s*(\S+)", output, flags=re.IGNORECASE))
    return match.group(1) if match else None


@job(platform=['cisco_xr'], backup_before=False, backup_after=False)
def cisco_xr_step1_precheck(device, file_tag: str):
    image = device.file(file_tag)
    problems = []
    manual = []

    # 1. The job supports a single ISO/GISO image. The filename must also be safe
    #    to use in a CLI command in the later jobs.
    safe_name = re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.iso", image.filename, flags=re.IGNORECASE)
    target = re.search(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)", image.filename)
    if not safe_name or not target:
        raise ValueError(
            f"{image.filename} is not a supported IOS XR image name "
            "(expected a .iso filename containing a version such as 7.11.2)."
        )
    target = target.group(1)

    # 2. Running IOS XR version
    version = device.cli("show version")
    running = re.search(
        r"(?:Cisco IOS XR Software|IOS XR)\s*,?\s*Version\s*:?\s*(\d+\.\d+\.\d+)",
        version,
        flags=re.IGNORECASE,
    )
    running = running.group(1) if running else None
    print(f"Target version:  {target}")
    print(f"Running version: {running or 'unknown'}")
    if not running:
        problems.append("Could not determine the IOS XR version from 'show version'.")

    # 3. Only one install operation can run at a time.
    request = device.cli("show install request")
    print("Install request status:")
    print(request)
    if "no install operation in progress" not in request.lower():
        problems.append("Could not confirm that no install operation is in progress.")

    # 4. Active and committed software must match. Otherwise a reload can roll
    #    the router back to the previously committed software set.
    active = software_id(device.cli("show install active summary"))
    committed = software_id(device.cli("show install committed summary"))
    print(f"Active software:    {active or 'unknown'}")
    print(f"Committed software: {committed or 'unknown'}")
    if not active or not committed:
        problems.append("Could not verify the active and committed software sets.")
    elif active != committed and running == target:
        problems.append(f"IOS XR {target} is running but NOT committed. Run cisco_xr_step5_postcheck to check and commit.")
    elif active != committed:
        problems.append("Active software is not committed. Commit or roll it back before upgrading.")

    # 5. This example does not automate upgrades with two route processors.
    redundancy = device.cli("show redundancy")
    print("Redundancy status:")
    print(redundancy)
    if re.search(r"\bis in standby role\b", redundancy, flags=re.IGNORECASE):
        problems.append("A standby RP was detected. Dual-RP upgrades are not supported.")
    else:
        manual.append("Confirm that the router has only one RP requiring upgrade handling.")

    # 6. Platform state is shown for operator review because healthy output differs
    #    between IOS XR hardware families.
    print("Platform status:")
    print(device.cli("show platform"))
    manual.append("Review 'show platform' and resolve unhealthy nodes before continuing.")

    # 7. Check space for the ISO file. IOS XR may need additional working space,
    #    which must be checked in the release notes.
    storage = device.cli(f"dir {IMAGE_DIR}")
    free = re.search(r"(\d+)\s+bytes free", storage, flags=re.IGNORECASE)
    size = getattr(image, "size", None)
    on_disk = image.filename in [line.split()[-1] for line in storage.splitlines() if line.split()]
    print(
        f"Image size: {size or 'unknown'} bytes, free on {IMAGE_DIR} "
        f"{free.group(1) if free else 'unknown'} bytes"
    )

    if on_disk:
        print(f"{image.filename} is already on {IMAGE_DIR}")
    elif size and free:
        if int(size) > int(free.group(1)):
            problems.append(f"Not enough free space on {IMAGE_DIR} for the ISO file.")
    else:
        manual.append("Compare free harddisk space with the ISO size in the Netpicker file uploader.")

    # Result
    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError(f"Automated prechecks failed on {device.name}.")

    if running == target:
        print(f"[SKIP] Already running IOS XR {target}, and the software is committed.")
        return

    print(f"[SUCCESS] Automated prechecks passed on {device.name}.")
    for item in manual:
        print(f"[MANUAL] {item}")
    print("Complete the manual checks in this job's header, then run cisco_xr_step2_stage_image.")
