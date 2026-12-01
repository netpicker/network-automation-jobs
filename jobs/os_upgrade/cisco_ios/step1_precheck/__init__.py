import re

from comfy.automate import job

# Job:       cisco_ios_step1_precheck
# Purpose:   Read-only. Runs the automated prechecks for an IOS upgrade. Fails if one of them fails.
# Platform:  Cisco IOS, and IOS-XE in bundle mode (.bin)
# Scope:     Standalone devices that accept several "boot system" lines. Not supported:
#            switch stacks, install mode (use the cisco_xe jobs).
# Variables: file_tag - tag of the uploaded .bin image
# Manual:    Check before you continue:
#            - free flash space is larger than the image size shown in the Netpicker file uploader
#            - release notes: ROMMON, license and hardware requirements for the new image
#            - console access and a maintenance window for the reload
# Next:      cisco_ios_step2_stage_image

FLASH = "flash:"


@job(platform=['cisco_ios', 'cisco_xe'], backup_before=False, backup_after=False)
def cisco_ios_step1_precheck(device, file_tag: str):
    image = device.file(file_tag)
    problems = []
    manual = []

    # 1. Current software: compare the running image with the expected image
    version = device.cli("show version")
    running = re.search(r'System image file is "([^"]+)"', version)
    running_path = running.group(1) if running else "unknown"
    running_name = running_path.split(":")[-1].split("/")[-1]
    print(f"Expected image: {image.filename}")
    print(f"Running image:  {running_path}")

    if running_name == image.filename:
        print(f"[SKIP] Already running {image.filename}. No upgrade needed.")
        return

    # 2. Install mode devices need the cisco_xe jobs
    if "packages.conf" in running_path:
        problems.append("Device boots in install mode (packages.conf). Use the cisco_xe jobs.")

    # 3. Config-register must be 0x2102, otherwise the boot statements are ignored
    register = re.search(r"Configuration register is (0x\w+)", version)
    if register and register.group(1).lower() not in ("0x2102", "0x102"):
        problems.append(f"Config-register is {register.group(1)}, expected 0x2102.")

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

    # 6. Free flash space. Netpicker does not give the image size to jobs, so check it by hand
    flash = device.cli(f"dir {FLASH}")
    free = re.search(r"\((\d+) bytes free\)", flash)
    free_bytes = int(free.group(1)) if free else None
    size = getattr(image, "size", None)
    print(f"Free space on {FLASH} {free_bytes if free_bytes is not None else 'unknown'} bytes")

    if size and free_bytes is not None:
        if int(size) > free_bytes:
            problems.append(f"Not enough flash space: image is {size} bytes, {free_bytes} bytes free.")
    else:
        manual.append("Compare the free space above with the image size in the Netpicker file uploader.")

    # Result
    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError(f"Automated prechecks failed on {device.name}.")

    print(f"[SUCCESS] Automated prechecks passed on {device.name}.")
    for item in manual:
        print(f"[MANUAL] {item}")
    print("Complete the manual checks in this job's header, then run cisco_ios_step2_stage_image.")
