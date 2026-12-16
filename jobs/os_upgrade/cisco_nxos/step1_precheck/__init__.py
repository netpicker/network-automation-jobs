import re

from comfy.automate import job

# Job:       cisco_nxos_step1_precheck
# Purpose:   Read-only. Runs the automated prechecks for an NX-OS upgrade. Fails if one of them fails.
# Platform:  Cisco NX-OS with a single image file (nxos*.bin), e.g. Nexus 9000 and Nexus 3000
# Scope:     Not supported: kickstart + system image pairs (Nexus 5000/6000/7000),
#            dual supervisors, ISSU, EPLD upgrades.
#            vPC: upgrade ONE peer at a time; the order is up to the operator.
# Variables: file_tag - tag of the uploaded .bin image, e.g. nxos64-cs.10.3.4a.M.bin
# Manual:    Check before you continue:
#            - the upgrade path: some releases need an intermediate version (see the
#              Cisco NX-OS upgrade/downgrade matrix)
#            - release notes: EPLD, license and hardware requirements for the new image
#            - vPC peer is healthy and is not being upgraded at the same time
#            - console access and a maintenance window for the reload
#            - Netpicker versions without the image size: free bootflash space is larger
#              than the image size shown in the Netpicker file uploader
# Next:      cisco_nxos_step2_stage_image

FLASH = "bootflash:"


@job(platform=['cisco_nxos'], backup_before=False, backup_after=False)
def cisco_nxos_step1_precheck(device, file_tag: str):
    image = device.file(file_tag)
    version = device.cli("show version")
    problems = []
    manual = []

    # 1. Current software: compare the running image with the expected image
    #    e.g. "NXOS image file is: bootflash:///nxos64-cs.10.3.4a.M.bin"
    running = re.search(r"(?:NXOS|system) image file is:\s*(\S+)", version, flags=re.IGNORECASE)
    running_path = running.group(1) if running else "unknown"
    print(f"Expected image: {image.filename}")
    print(f"Running image:  {running_path}")

    if running_path.split("/")[-1] == image.filename:
        print(f"[SKIP] Already running {image.filename}. No upgrade needed.")
        return

    # 2. Kickstart + system image pairs (Nexus 5000/6000/7000) are not supported
    if "kickstart image file is" in version.lower():
        problems.append("Device uses a kickstart + system image pair. Not supported by these jobs.")

    # 3. Dual supervisors are not supported
    if "ha-standby" in device.cli("show module"):
        problems.append("Device has a standby supervisor. Dual supervisors are not supported.")

    # 4. vPC: only one peer at a time
    vpc = device.cli("show vpc brief")
    if "vPC domain id" in vpc:
        for line in vpc.splitlines():
            if re.match(r"\s*(vPC domain id|Peer status|vPC keep-alive status)\s*:", line):
                print(f"vPC {line.strip()}")
        manual.append("vPC is configured: upgrade only one peer at a time, and only when the other peer is healthy.")

    # 5. Current boot variables (for the log)
    print(device.cli("show boot"))

    # 6. Free bootflash space. Older Netpicker versions do not give the image size to jobs:
    #    then compare it by hand with the size in the Netpicker file uploader
    flash = device.cli(f"dir {FLASH}")
    free = re.search(r"(\d+) bytes free", flash)
    size = getattr(image, "size", None)
    on_flash = image.filename in [line.split()[-1] for line in flash.splitlines() if line.split()]
    print(f"Image size: {size or 'unknown'} bytes, free on {FLASH} {free.group(1) if free else 'unknown'} bytes")

    if on_flash:
        print(f"{image.filename} is already on {FLASH}")
    elif size and free:
        if size > int(free.group(1)):
            problems.append("Not enough free bootflash space for the image.")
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
    print("Complete the manual checks in this job's header, then run cisco_nxos_step2_stage_image.")
