import re

from comfy.automate import job

# Job:       cisco_ios_step5_postcheck
# Purpose:   Read-only. After the reload, check the device runs the expected image.
# Platform:  Cisco IOS, and IOS-XE in bundle mode (.bin)
# Variables: file_tag - tag of the uploaded .bin image
# Rollback:  The old image is still in the boot statements: put it first, save, reload.


@job(platform=['cisco_ios', 'cisco_xe'], backup_before=False, backup_after=False)
def cisco_ios_step5_postcheck(device, file_tag: str):
    image = device.file(file_tag)
    version = device.cli("show version")

    # 1. Show what is running
    running = re.search(r'System image file is "([^"]+)"', version)
    running_path = running.group(1) if running else "unknown"
    uptime = re.search(r"uptime is (.+)", version)
    print(f"Expected image: {image.filename}")
    print(f"Running image:  {running_path}")
    print(f"Uptime:         {uptime.group(1).strip() if uptime else 'unknown'}")

    # 2. Show the saved boot statements
    print("Saved boot statements:")
    print(device.cli("show startup-config | include ^boot system") or "  (none)")

    # 3. Compare the running image with the expected image (exact filename)
    if running_path.split(":")[-1].split("/")[-1] != image.filename:
        raise RuntimeError(f"{device.name} is not running {image.filename}.")

    print(f"[SUCCESS] {device.name} is running {image.filename}.")
