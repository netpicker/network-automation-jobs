import re

from comfy.automate import job

# Job:       arista_eos_step5_postcheck
# Purpose:   Read-only. After the reload, check the switch runs the new version and will keep
#            booting it. Add your own health checks (interfaces, BGP, ...) in part 4 below.
# Platform:  Arista EOS on fixed-configuration switches (.swi images)
# Variables: file_tag - tag of the uploaded .swi image
# Rollback:  "boot system <previous image>", then reload.

FLASH = "flash:"


@job(platform=['arista_eos'], backup_before=False, backup_after=False)
def arista_eos_step5_postcheck(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"

    # 1. Target version from the filename
    target = re.search(r"\d+\.\d+\.\d+[A-Z]+", image.filename)
    if not image.filename.lower().endswith(".swi") or not target:
        raise ValueError(f"{image.filename} is not a valid EOS image name (expected e.g. EOS-4.31.2F.swi).")
    target = target.group(0)

    # 2. Show what is running
    version = device.cli("show version")
    running = re.search(r"Software image version:\s*(\S+)", version)
    uptime = re.search(r"Uptime:\s*(.+)", version)
    boot = re.search(r"Software image:\s*(\S+:\S+)", device.cli("show boot-config"))
    boot = boot.group(1).replace(":/", ":") if boot else "unknown"  # flash:/x.swi and flash:x.swi are the same
    print(f"Target version:  {target}")
    print(f"Running version: {running.group(1) if running else 'unknown'}")
    print(f"Uptime:          {uptime.group(1).strip() if uptime else 'unknown'}")
    print(f"Boot image:      {boot}")

    # 3. MLAG status, for review
    for line in device.cli("show mlag").splitlines():
        if re.match(r"\s*(state|negotiation status|peer-link status)\s*:", line):
            print(f"MLAG {line.strip()}")

    # 4. Add your own health checks here (interfaces, BGP neighbors, ...)

    # 5. Exact checks
    if not running or running.group(1) != target:
        raise RuntimeError(f"Step 4: {device.name} is not running {target}. "
                           f"Complete arista_eos_step4_reload and the reload.")
    if boot != path:
        raise RuntimeError(f"Step 3: boot image is {boot}, not {path}. The next reload would boot another image. "
                           f"Run arista_eos_step3_activate.")

    print(f"[SUCCESS] {device.name} is running {target} and boots {path}.")
