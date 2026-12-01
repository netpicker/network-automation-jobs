import re

from comfy.automate import job

# Job:       juniper_junos_step5_postcheck
# Purpose:   Read-only. After the reboot, check the device runs the new version.
#            Add your own health checks (interfaces, BGP, ...) in part 3 below.
# Platform:  Standalone Junos devices with a single Routing Engine.
# Variables: file_tag - tag of the uploaded package (.tgz)
# Rollback:  See juniper_junos_step3_activate (depends on the platform and release).


@job(platform=['juniper_junos'], backup_before=False, backup_after=False)
def juniper_junos_step5_postcheck(device, file_tag: str):
    image = device.file(file_tag)

    # 1. Target version from the package name
    target = re.search(r"\d+\.\d[A-Z]\d+(-[SD]\d+)?(\.\d+)?", image.filename)
    if not image.filename.lower().endswith(".tgz") or not target:
        raise ValueError(f"{image.filename} is not a supported Junos package (expected e.g. junos-install-...-21.4R3-S5.4.tgz).")
    target = target.group(0)

    # 2. Show expected and actual version, uptime and alarms
    running = re.search(r"Junos:\s*(\S+)", device.cli("show version"))
    booted = re.search(r"System booted:\s*(.+)", device.cli("show system uptime"))
    print(f"Expected version: {target}")
    print(f"Running version:  {running.group(1) if running else 'unknown'}")
    print(f"System booted:    {booted.group(1).strip() if booted else 'unknown'}")
    print(device.cli("show system alarms"))

    # 3. Add your own health checks here (interfaces, BGP neighbors, ...)

    # 4. Exact version check
    if not running or running.group(1) != target:
        raise RuntimeError(f"{device.name} is not running {target}.")

    print(f"[SUCCESS] {device.name} is running {target}.")
