import re

from comfy.automate import job

# Job:       cisco_nxos_step5_postcheck
# Purpose:   Read-only. After the reload, check the device runs the expected image
#            and will boot it again at the next reload.
# Platform:  Cisco NX-OS with a single image file (nxos*.bin), e.g. Nexus 9000 and Nexus 3000
# Variables: file_tag - tag of the uploaded .bin image
# Rollback:  Set the old boot statement (printed by step 3), save, reload.

FLASH = "bootflash:"


@job(platform=['cisco_nxos'], backup_before=False, backup_after=False)
def cisco_nxos_step5_postcheck(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    version = device.cli("show version")
    problems = []

    # 1. Show what is running
    running = re.search(r"(?:NXOS|system) image file is:\s*(\S+)", version, flags=re.IGNORECASE)
    running_path = running.group(1) if running else "unknown"
    uptime = re.search(r"Kernel uptime is (.+)", version)
    print(f"Expected image: {image.filename}")
    print(f"Running image:  {running_path}")
    print(f"Uptime:         {uptime.group(1).strip() if uptime else 'unknown'}")

    # 2. Show the saved boot statement
    saved = [line.strip() for line in device.cli("show startup-config | include ^boot").splitlines()
             if line.strip().startswith("boot nxos")]
    print("Saved boot statement:")
    print("\n".join(saved) or "  (none)")

    # 3. Step 3 and step 4 conditions
    if running_path.split("/")[-1] != image.filename:
        problems.append(f"Step 4: not running {image.filename}. Complete cisco_nxos_step4_reload and the reload.")
    if [line.split()[2].split(":")[-1].lstrip("/") for line in saved] != [image.filename]:
        problems.append(f"Step 3: the saved config does not boot {path}. Run cisco_nxos_step3_activate.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError(f"Postcheck failed on {device.name}.")

    print(f"[SUCCESS] {device.name} is running {image.filename}.")
