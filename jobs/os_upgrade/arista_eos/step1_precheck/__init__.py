import re

from comfy.automate import job

# Job:       arista_eos_step1_precheck
# Purpose:   Read-only. Runs the automated prechecks for an EOS upgrade. Fails if one of them fails.
# Platform:  Arista EOS on fixed-configuration switches (.swi images)
# Scope:     Standard EOS upgrade with a reload. Not supported: SSU, ISSU, dual supervisors.
#            MLAG: upgrade ONE peer at a time; the order is up to the operator.
# Variables: file_tag - tag of the uploaded .swi image, e.g. EOS-4.31.2F.swi
# Manual:    Check before you continue:
#            - release notes for the new version
#            - MLAG peer is healthy and is not being upgraded at the same time
#            - Netpicker versions without the image size: free flash space is larger than
#              the image size shown in the Netpicker file uploader
# Next:      arista_eos_step2_stage_image

FLASH = "flash:"


@job(platform=['arista_eos'], backup_before=False, backup_after=False)
def arista_eos_step1_precheck(device, file_tag: str):
    image = device.file(file_tag)
    problems = []
    manual = []

    # 1. Target version from the filename: must be a .swi image with a version in its name
    target = re.search(r"\d+\.\d+\.\d+[A-Z]+", image.filename)
    if not image.filename.lower().endswith(".swi") or not target:
        raise ValueError(f"{image.filename} is not a valid EOS image name (expected e.g. EOS-4.31.2F.swi).")
    target = target.group(0)

    # 2. Running version (exact comparison)
    running = re.search(r"Software image version:\s*(\S+)", device.cli("show version"))
    print(f"Target version:  {target}")
    print(f"Running version: {running.group(1) if running else 'unknown'}")

    if not running:
        problems.append("Could not determine the running EOS version from 'show version'.")
    elif running.group(1) == target:
        print(f"[SKIP] Already running {target}. No upgrade needed.")
        return

    # 3. Current boot image
    print(device.cli("show boot-config"))

    # 4. MLAG status: upgrade one peer at a time
    mlag = device.cli("show mlag")
    for line in mlag.splitlines():
        if re.match(r"\s*(state|negotiation status|peer-link status)\s*:", line):
            print(f"MLAG {line.strip()}")
    if re.search(r"^\s*state\s*:\s*Active", mlag, flags=re.MULTILINE):
        manual.append("MLAG is active: upgrade only one peer at a time, and only when the other peer is healthy.")

    # 5. Free flash space. Older Netpicker versions do not give the image size to jobs:
    #    then compare it by hand with the size in the Netpicker file uploader
    flash = device.cli(f"dir {FLASH}")
    free = re.search(r"\((\d+) bytes free\)", flash)
    size = getattr(image, "size", None)
    on_flash = image.filename in [line.split()[-1] for line in flash.splitlines() if line.split()]
    print(f"Image size: {size or 'unknown'} bytes, free on {FLASH} {free.group(1) if free else 'unknown'} bytes")

    if on_flash:
        print(f"{image.filename} is already on {FLASH}")
    elif size and free:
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
    print("Complete the manual checks in this job's header, then run arista_eos_step2_stage_image.")
