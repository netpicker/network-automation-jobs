import re

from comfy.automate import job

# Job:       arista_eos_step3_activate
# Purpose:   Make the staged image the boot image ("boot system"). Does not reload.
#            EOS saves "boot system" to flash:boot-config straight away, so no "write memory".
# Platform:  Arista EOS on fixed-configuration switches (.swi images)
# Variables: file_tag - tag of the uploaded .swi image
# Rollback:  "boot system <previous image>" (printed in the log), then reload.
# Next:      arista_eos_step4_reload

FLASH = "flash:"


def md5_ok(device, path, md5):
    output = device.cli.send_command(f"verify /md5 {path}", read_timeout=900)
    return md5.lower() in output.lower()


def boot_image(device):
    """The configured boot image from 'show boot-config', e.g. 'flash:EOS-4.31.2F.swi', or None."""
    match = re.search(r"Software image:\s*(\S+:\S+)", device.cli("show boot-config"))
    return match.group(1).replace(":/", ":") if match else None  # flash:/x.swi and flash:x.swi are the same


# Changes the boot config: take a backup before and after.
@job(platform=['arista_eos'], backup_before=True, backup_after=True)
def arista_eos_step3_activate(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"

    # 1. The image must be on flash and intact
    if not md5_ok(device, path, image.md5):
        raise RuntimeError(f"{path} is missing or its MD5 is wrong. Run arista_eos_step2_stage_image first.")

    # 2. Find and log the current boot image. Stop if it is unknown: there would be nothing to roll back to
    previous = boot_image(device)
    if not previous:
        raise RuntimeError("Could not determine the current boot image from 'show boot-config'. Nothing changed.")
    print(f"Previous boot image: {previous}")
    if previous == path:
        print(f"[SKIP] {path} is already the boot image. Next: arista_eos_step4_reload.")
        return

    # 3. Set the new boot image
    try:
        device.cli.send_config_set([f"boot system {path}"])
    except Exception as e:
        print(f"[ERROR] The 'boot system' command failed: {e}")

    # 4. Check the configured boot image
    if boot_image(device) == path:
        print(f"[SUCCESS] Boot image is now {path} (was {previous}). Next: arista_eos_step4_reload.")
        return

    # 5. Not applied: put the previous boot image back and check that too
    print(f"[FAILED] Boot image is not {path}. Restoring {previous}.")
    try:
        device.cli.send_config_set([f"boot system {previous}"])
    except Exception as e:
        print(f"[ERROR] The restore command failed: {e}")

    current = boot_image(device)
    if current == previous:
        raise RuntimeError(f"Boot change failed. The previous boot image {previous} is restored.")
    raise RuntimeError(f"Boot change failed AND the restore could not be verified (boot image: {current}). Check by hand.")
