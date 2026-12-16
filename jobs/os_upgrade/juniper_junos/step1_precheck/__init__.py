import re

from comfy.automate import job

# Job:       juniper_junos_step1_precheck
# Purpose:   Read-only. Runs the automated prechecks for a Junos upgrade. Fails if one of them fails.
# Platform:  Standalone Junos devices with a single Routing Engine, standard .tgz package install.
# Scope:     Not supported: Virtual Chassis, dual Routing Engines, Junos OS Evolved, VM Host,
#            ISSU, NSSU.
# Variables: file_tag - tag of the uploaded package, e.g. junos-install-ex-x86-64-21.4R3-S5.4.tgz
# Manual:    Check before you continue:
#            - free space in /var/tmp is enough for the install (see the release notes). The job
#              checks the package itself fits when Netpicker gives its size. If short, run
#              "request system storage cleanup" by hand.
#            - release notes for the new version
#            - console access and a maintenance window for the reboot
# Next:      juniper_junos_step2_stage_image

IMAGE_DIR = "/var/tmp"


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
def juniper_junos_step1_precheck(device, file_tag: str):
    image = device.file(file_tag)
    problems = []

    # 1. Target version from the package name: standard .tgz packages only
    target = re.search(r"\d+\.\d[A-Z]\d+(-[SD]\d+)?(\.\d+)?", image.filename)
    name = image.filename.lower()
    if not name.endswith(".tgz") or "vmhost" in name or "evo" in name or not target:
        raise ValueError(f"{image.filename} is not a supported Junos package (expected e.g. junos-install-...-21.4R3-S5.4.tgz).")
    target = target.group(0)

    # 2. Running version and model
    version = device.cli("show version")
    running = re.search(r"Junos:\s*(\S+)", version)
    model = re.search(r"Model:\s*(\S+)", version)
    print(f"Target version:  {target}")
    print(f"Running version: {running.group(1) if running else 'unknown'}")
    print(f"Model:           {model.group(1) if model else 'unknown'}")

    if not running:
        problems.append("Could not determine the running Junos version from 'show version'.")
    elif running.group(1) == target:
        print(f"[SKIP] Already running {target}. No upgrade needed.")
        return
    if not model:
        problems.append("Could not determine the model from 'show version'.")
    if re.search(r"evolved|-evo\b|vm ?host", version, flags=re.IGNORECASE):
        problems.append("Junos OS Evolved or VM Host is not supported by these jobs.")

    # 3. Standalone with one Routing Engine (unknown output is NOT treated as supported)
    vc_members = re.findall(r"^\s*\d+\s+\(FPC\s+\d+\)", device.cli("show virtual-chassis"), flags=re.MULTILINE)
    if len(vc_members) > 1:
        problems.append(f"Virtual Chassis with {len(vc_members)} members is not supported.")

    re_output = device.cli("show chassis routing-engine")
    if len(re.findall(r"Slot \d+:", re_output)) > 1:
        problems.append("Two Routing Engines are not supported.")
    elif "Routing Engine status" not in re_output:
        problems.append("Could not confirm a single Routing Engine from 'show chassis routing-engine'.")

    # 4. No reboot already scheduled
    if "no shutdown/reboot scheduled" not in device.cli("show system reboot").lower():
        problems.append("A reboot is already scheduled.")

    # 5. Alarms (warning only)
    alarms = device.cli("show system alarms")
    if "no alarms currently active" not in alarms.lower():
        print(f"[WARNING] Active alarms, review them before upgrading:\n{alarms}")

    # 6. Storage. The package itself must fit in /var/tmp (checked when Netpicker gives the
    #    package size); the install needs more space on top, which depends on the platform
    storage = device.cli("show system storage")
    for line in storage.splitlines():
        if line.strip().endswith("/var") or line.strip().endswith("/var/tmp"):
            print(f"Storage: {line.strip()}")

    size = getattr(image, "size", None)
    free = free_bytes(storage)
    path = f"{IMAGE_DIR}/{image.filename}"
    on_device = path in [line.strip() for line in device.cli(f"file list {path}").splitlines()]  # exact line
    print(f"Package size: {size or 'unknown'} bytes, free for {IMAGE_DIR} about {free or 'unknown'} bytes")
    if not on_device and size and free and size > free:
        problems.append(f"Not enough free space in {IMAGE_DIR} for the package. Run 'request system storage cleanup' by hand.")

    # Result
    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError(f"Automated prechecks failed on {device.name}.")

    print(f"[SUCCESS] Automated prechecks passed on {device.name}.")
    print("[MANUAL] Check the storage above is also enough for the install (see the release notes).")
    print("Complete the manual checks in this job's header, then run juniper_junos_step2_stage_image.")
