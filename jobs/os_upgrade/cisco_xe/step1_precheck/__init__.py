import re

from comfy.automate import job

# Job:       cisco_xe_step1_precheck
# Purpose:   Read-only. Runs the automated prechecks for an IOS-XE install-mode upgrade.
#            Fails if one of them fails.
# Platform:  Cisco IOS-XE 16.x/17.x in install mode (packages.conf), e.g. Catalyst 9000,
#            ISR 4000, Catalyst 8000, CSR1000v/C8000v. Not every model or release is covered.
# Scope:     Not supported: bundle mode (use the cisco_ios jobs), ISSU, SMUs, ROMMON/FPGA upgrades.
# Variables: file_tag - tag of the uploaded .bin image
# Manual:    Check before you continue:
#            - free flash space is enough for "install add" (see the release notes for your
#              platform). The job checks the image itself fits when Netpicker gives its size.
#            - old packages: run "install remove inactive" by hand if you need space or
#              if other inactive packages are listed
#            - release notes: ROMMON, license and hardware requirements
#            - console access and a maintenance window for the reload
# Next:      cisco_xe_step2_stage_image

FLASH = "flash:"  # use "bootflash:" if flash: does not exist on your platform


def version_of(text):
    """'cat9k_iosxe.17.09.04a.SPA.bin', 'isr4300-universalk9.17.09.04a.SPA.bin' or '17.9.4a.0.6' -> '17.09.04a'."""
    # Not directly after a letter or digit: the 9 of "universalk9" is not part of the version
    match = re.search(r"(?<![A-Za-z0-9])(\d+)\.(\d+)\.(\d+)([a-z]?)", text)
    return f"{int(match[1])}.{int(match[2]):02d}.{int(match[3]):02d}{match[4]}" if match else None


@job(platform=['cisco_xe', 'cisco_ios'], backup_before=False, backup_after=False)
def cisco_xe_step1_precheck(device, file_tag: str):
    image = device.file(file_tag)
    target = version_of(image.filename)
    if not target:
        raise ValueError(f"No IOS-XE version (like 17.09.04a) found in the filename {image.filename}.")
    problems = []
    manual = []

    # 1. Current software and install mode (from the image the device actually booted)
    version = device.cli("show version")
    running = re.search(r"Cisco IOS XE Software, Version (\S+)", version)
    system_image = re.search(r'System image file is "([^"]+)"', version)
    system_image = system_image.group(1) if system_image else "unknown"
    print(f"Target version:  {target}")
    print(f"Running version: {running.group(1) if running else 'unknown'}")
    print(f"System image:    {system_image}")

    if not running:
        problems.append("Device is not running IOS-XE. Use the cisco_ios jobs.")
    if not system_image.endswith("packages.conf"):
        problems.append("Device is not in install mode (system image is not packages.conf). Use the cisco_ios jobs.")

    # 2. Install state: nothing left uncommitted, no other packages waiting
    summary = device.cli("show install summary")
    entries = re.findall(r"^\s*IMG\s+([IUCD])\s+(\S+)", summary, flags=re.MULTILINE)
    uncommitted = [v for state, v in entries if state in ("U", "D")]
    other_inactive = [v for state, v in entries if state == "I" and version_of(v) != target]

    if running and version_of(running.group(1)) == target:
        if uncommitted:
            raise RuntimeError(f"{target} is running but NOT committed. Run cisco_xe_step5_postcheck to check and commit.")
        print(f"[SKIP] Already running {target} and committed. No upgrade needed.")
        return
    if uncommitted:
        problems.append(f"An earlier install is not committed ({uncommitted}). Run 'install commit' or 'install abort' first.")
    if other_inactive:
        problems.append(f"Other inactive packages are present ({other_inactive}). Run 'install remove inactive' by hand.")

    # 3. No reload already scheduled
    if "no reload is scheduled" not in device.cli("show reload").lower():
        problems.append("A reload is already scheduled.")

    # 4. Stack members: every member must be Ready. Unknown output is not a healthy stack
    members = re.findall(r"^\s*\*?\s*(\d+)\s+(?:Active|Standby|Member)\s+\S+\s+\d+\s+\S+\s+(\S+)",
                         device.cli("show switch"), flags=re.MULTILINE)
    for number, state in members:
        if state != "Ready":
            problems.append(f"Stack member {number} is {state}, not Ready.")
    if members:
        print(f"Stack members: {len(members)}")
    else:
        manual.append("Could not read stack members from 'show switch'. On a switch, check the stack by hand.")

    # 5. Free flash space. The image itself must fit (checked when Netpicker gives the image size);
    #    "install add" needs more space on top, which depends on the platform
    flash = device.cli(f"dir {FLASH}")
    free = re.search(r"\((\d+) bytes free\)", flash)
    size = getattr(image, "size", None)
    on_flash = image.filename in [line.split()[-1] for line in flash.splitlines() if line.split()]
    print(f"Image size: {size or 'unknown'} bytes, free on {FLASH} {free.group(1) if free else 'unknown'} bytes")

    if not on_flash and size and free and size > int(free.group(1)):
        problems.append("Not enough free flash space for the image.")
    manual.append("Check the free space above is also enough for 'install add' on this platform.")

    # Result
    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError(f"Automated prechecks failed on {device.name}.")

    print(f"[SUCCESS] Automated prechecks passed on {device.name}.")
    for item in manual:
        print(f"[MANUAL] {item}")
    print("Complete the manual checks in this job's header, then run cisco_xe_step2_stage_image.")
