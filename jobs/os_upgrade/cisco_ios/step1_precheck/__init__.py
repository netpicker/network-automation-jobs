import re

from comfy.automate import job

# Job:       cisco_ios_step1_precheck
# Purpose:   Read-only. Runs the automated prechecks for an IOS upgrade. Fails if one of them fails.
#            The later steps repeat the checks they depend on, so a skipped step is caught.
# Platform:  Cisco IOS, and IOS-XE in bundle mode (.bin)
# Scope:     Standalone devices that accept several "boot system" lines. Not supported:
#            switch stacks, install mode (use the cisco_xe jobs).
# Variables: file_tag - tag of the uploaded .bin image
# Manual:    Check before you continue:
#            - release notes: ROMMON, license and hardware requirements for the new image
#            - console access and a maintenance window for the reload
# Next:      cisco_ios_step2_stage_image

FLASH = "flash:"


@job(platform=['cisco_ios', 'cisco_xe'], backup_before=False, backup_after=False)
def cisco_ios_step1_precheck(device, file_tag: str):
    image = device.file(file_tag)
    version = device.cli("show version")
    problems = []
    manual = []

    # 1. Current software: compare the running image with the expected image
    running = re.search(r'System image file is "([^"]+)"', version)
    running_path = running.group(1) if running else "unknown"
    print(f"Expected image: {image.filename}")
    print(f"Running image:  {running_path}")

    if running_path.split(":")[-1].split("/")[-1] == image.filename:
        print(f"[SKIP] Already running {image.filename}. No upgrade needed.")
        return

    # 2. Install mode devices need the cisco_xe jobs
    if "packages.conf" in version:
        problems.append("Device boots in install mode (packages.conf). Use the cisco_xe jobs.")

    # 3. Config-register must be 0x2102, now and at the next reload ("will be ...")
    register = re.search(r"Configuration register is .*", version)
    if register and any(r.lower() not in ("0x2102", "0x102") for r in re.findall(r"0x\w+", register.group(0))):
        problems.append(f"Expected config-register 0x2102. Found: {register.group(0)}")

    # 4. No reload already scheduled
    if "no reload is scheduled" not in device.cli("show reload").lower():
        problems.append("A reload is already scheduled.")

    # 5. Switch stacks are not supported. Only a single stack member counts as standalone;
    #    any other output (routers, unknown formats) needs a manual check
    members = re.findall(r"^\s*\*?\s*\d+\s+(Active|Master|Member|Standby)\s", device.cli("show switch"), flags=re.MULTILINE)
    if len(members) > 1:
        problems.append(f"Device is a switch stack ({len(members)} members). Stacks are not supported.")
    elif len(members) == 0:
        manual.append("Could not confirm from 'show switch' that this is not a switch stack.")

    # 6. Free flash space. Older Netpicker versions do not give the image size to jobs:
    #    then compare it by hand with the size in the Netpicker file uploader
    free = re.search(r"\((\d+) bytes free\)", device.cli(f"dir {FLASH}"))
    size = getattr(image, "size", None)
    print(f"Image size: {size or 'unknown'} bytes, free on {FLASH} {free.group(1) if free else 'unknown'} bytes")

    if size and free:
        if size > int(free.group(1)):
            problems.append("Not enough free flash space for the image.")
    else:
        manual.append("Compare the free space with the image size in the Netpicker file uploader.")

    # Result
    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError(f"Automated prechecks failed on {device.name}.")

    print(f"[SUCCESS] Automated prechecks passed on {device.name}.")
    for item in manual:
        print(f"[MANUAL] {item}")
    print("Complete the manual checks in this job's header, then run cisco_ios_step2_stage_image.")
