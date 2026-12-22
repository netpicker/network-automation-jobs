import re

from comfy.automate import job

# Job:       cisco_ios_step5_postcheck
# Purpose:   Read-only. After the reload, check the device runs the expected image
#            and will boot it again at the next reload.
#            Run it in its own pipeline or job, when the devices are back.
# Platform:  Cisco IOS, and IOS-XE in bundle mode (.bin)
# Variables: file_tag - tag of the uploaded .bin image
# Rollback:  The old image is still in the boot statements: put it first, save, reload.

FLASH = "flash:"


@job(platform=['cisco_ios', 'cisco_xe'], backup_before=False, backup_after=False)
def cisco_ios_step5_postcheck(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    version = device.cli("show version")
    problems = []

    # 1. Show what is running
    running = re.search(r'System image file is "([^"]+)"', version)
    running_path = running.group(1) if running else "unknown"
    uptime = re.search(r"uptime is (.+)", version)
    print(f"Expected image: {image.filename}")
    print(f"Running image:  {running_path}")
    print(f"Uptime:         {uptime.group(1).strip() if uptime else 'unknown'}")

    # 2. Show the saved boot statements
    saved = device.cli("show startup-config | include ^boot system")
    print("Saved boot statements:")
    print(saved or "  (none)")

    # 3. Step 3 and step 4 conditions
    if "no reload is scheduled" not in device.cli("show reload").lower():
        problems.append("Step 4: a reload is still scheduled. Wait for the reload, then run this job again.")
    if running_path.split(":")[-1].split("/")[-1] != image.filename:
        problems.append(f"Step 4: not running {image.filename}. Complete cisco_ios_step4_reload and the reload.")
    boot = [line.split()[-1] for line in saved.splitlines() if line.strip().startswith("boot system")]
    if not boot or boot[0] != path:
        problems.append(f"Step 3: the saved config does not boot {path} first. Run cisco_ios_step3_activate.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError(f"Postcheck failed on {device.name}.")

    print(f"[SUCCESS] {device.name} is running {image.filename}.")
