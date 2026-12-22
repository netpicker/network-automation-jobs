import re

from comfy.automate import job

# Job:       cisco_ios_step3_activate
# Purpose:   Make the staged image the first boot image, keep the old images as fallback, and save.
#            Does not reload. Changes nothing when the device already runs and boots this image.
# Platform:  Cisco IOS, and IOS-XE in bundle mode (.bin)
# Scope:     Devices that accept several "boot system" lines. Switches that keep a single
#            "boot system" line are not supported: the check in part 5 below fails and the
#            old boot statements are restored.
# Variables: file_tag - tag of the uploaded .bin image
# Rollback:  Put back the old boot statements printed in the log, then "write memory".
# Next:      cisco_ios_step4_reload

FLASH = "flash:"
MIN_IMAGE_SIZE = 3 * 1000 * 1000  # bytes. IOS images are larger; this catches test files and broken uploads
SHOW_RUNNING = "show running-config | include ^boot system"
SHOW_STARTUP = "show startup-config | include ^boot system"


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"verify /md5 {path}", read_timeout=900)
    match = re.search(r"=\s*([0-9a-fA-F]{32})", output)
    return match.group(1).lower() if match else None


def running_image(version):
    """Filename of the image the device booted, or None."""
    match = re.search(r'System image file is "([^"]+)"', version)
    return re.split(r"[:/]", match.group(1))[-1] if match else None


def device_family(version):
    """Image family of the device, e.g. 'c2960x' from '(C2960X-UNIVERSALK9-M)', or None if it cannot be compared."""
    match = re.search(r"Software \(([^)]+)\)", version)
    family = re.sub(r"_rp$", "", match.group(1).split("-")[0].lower()) if match else None
    # ISR 4000, ASR 1000, CSR1000v, ...: this name says nothing about the image filename
    return None if not family or "linux_iosd" in family else family


def image_problems(image, version):
    """Reasons why the uploaded file cannot be an IOS image for this device. The MD5 does not show this."""
    problems = []
    size = getattr(image, "size", None)  # only in newer Netpicker versions
    family = device_family(version)
    if not image.filename.lower().endswith(".bin"):
        problems.append(f"Step 1: {image.filename} is not a .bin image.")
    if size and size < MIN_IMAGE_SIZE:
        problems.append(f"Step 1: {image.filename} is only {size} bytes, too small for an IOS image.")
    if family and re.split(r"[-.]", image.filename.lower())[0] != family:
        problems.append(f"Step 1: {image.filename} is not an image for this device (its name must start with '{family}').")
    return problems


def boot_lines(device, command):
    """The 'boot system' lines, in order."""
    return [line.strip() for line in device.cli(command).splitlines() if line.strip().startswith("boot system")]


def images(lines):
    """Only the image paths, e.g. 'boot system switch all flash:x.bin' -> 'flash:x.bin'."""
    return [line.split()[-1] for line in lines]


# Changes the boot config: take a backup before and after.
@job(platform=['cisco_ios', 'cisco_xe'], backup_before=True, backup_after=True)
def cisco_ios_step3_activate(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"
    version = device.cli("show version")

    # 1. Already running the new image, and booting it first: nothing to change
    if running_image(version) == image.filename and all(
            images(boot_lines(device, command))[:1] == [path] for command in (SHOW_RUNNING, SHOW_STARTUP)):
        print(f"[SKIP] Already running {image.filename}, and it is the first boot image. Nothing changed.")
        return

    # 2. Step 1 and step 2 conditions, checked again in case a step was skipped
    problems = image_problems(image, version)
    if "packages.conf" in version:
        problems.append("Step 1: device boots in install mode (packages.conf). Use the cisco_xe jobs.")
    register = re.search(r"Configuration register is .*", version)
    if register and any(r.lower() not in ("0x2102", "0x102") for r in re.findall(r"0x\w+", register.group(0))):
        problems.append(f"Step 1: expected config-register 0x2102. Found: {register.group(0)}")
    if "no reload is scheduled" not in device.cli("show reload").lower():
        problems.append("Step 1: a reload is already scheduled.")
    if len(re.findall(r"^\s*\*?\s*\d+\s+(Active|Master|Member|Standby)\s", device.cli("show switch"), flags=re.MULTILINE)) > 1:
        problems.append("Step 1: device is a switch stack. Stacks are not supported.")
    if calculated_md5(device, path) != image.md5.lower():
        problems.append(f"Step 2: {path} is missing or its MD5 is wrong. Run cisco_ios_step2_stage_image.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Nothing changed.")

    # 3. Log the current boot statements
    old_boot = boot_lines(device, SHOW_RUNNING)
    print("Current boot statements:")
    for line in old_boot or ["(none)"]:
        print(f"  {line}")

    # 4. New image first, keep the old images as fallback
    new_boot = [f"boot system {path}"] + [line for line in old_boot if not line.endswith(image.filename)]
    if len(new_boot) == 1:
        print("[WARNING] No fallback boot image: if the new image fails, the device has nothing else to boot.")
    device.cli.send_config_set(["no boot system"] + new_boot)

    # 5. Check the running config, save, then check the saved config
    saved = False
    if images(boot_lines(device, SHOW_RUNNING)) == images(new_boot):
        device.cli("write memory")
        saved = True
        if images(boot_lines(device, SHOW_STARTUP)) == images(new_boot):
            print("New boot statements (running and saved):")
            for line in new_boot:
                print(f"  {line}")
            print(f"[SUCCESS] {path} is the first boot image. Next: cisco_ios_step4_reload.")
            return

    # 6. Something did not apply: put the old boot statements back and check that too
    print("[FAILED] The new boot statements were not applied as expected. Restoring the old ones.")
    device.cli.send_config_set(["no boot system"] + old_boot)
    if saved:
        device.cli("write memory")

    restored = images(boot_lines(device, SHOW_RUNNING)) == images(old_boot)
    if saved:
        restored = restored and images(boot_lines(device, SHOW_STARTUP)) == images(old_boot)

    if restored:
        raise RuntimeError("Boot change failed. The old boot statements are restored.")
    raise RuntimeError("Boot change failed AND the restore could not be verified. Check the boot statements by hand.")
