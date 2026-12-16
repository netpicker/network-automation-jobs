import re

from comfy.automate import job

# Job:       arista_eos_step4_reload
# Purpose:   Reload the switch NOW into the new image.
#            Use Netpicker job scheduling to run it in the maintenance window.
#            The upgrade is not finished when this job ends: run step 5 after the switch is back.
#            MLAG: reload ONE peer at a time, and only when the other peer is healthy.
#            The job stops (no reload) when:
#            - the config has unsaved changes: save or discard them yourself, then run again
#            - MLAG is active but not Connected / peer-link not Up, or EOS shows an MLAG warning
#            - EOS asks a question this job does not expect
# Platform:  Arista EOS on fixed-configuration switches (.swi images)
# Variables: file_tag - tag of the uploaded .swi image
# Rollback:  "boot system <previous image>", then reload.
# Next:      arista_eos_step5_postcheck (after the reload)

FLASH = "flash:"


def md5_ok(device, path, md5):
    output = device.cli.send_command(f"verify /md5 {path}", read_timeout=900)
    return md5.lower() in output.lower()


# Reloads the device: backup before only, the device is down when this job ends.
@job(platform=['arista_eos'], backup_before=True, backup_after=False)
def arista_eos_step4_reload(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{FLASH}{image.filename}"

    # 1. Already running the new version: no reload needed
    target = re.search(r"\d+\.\d+\.\d+[A-Z]+", image.filename)
    running = re.search(r"Software image version:\s*(\S+)", device.cli("show version"))
    if target and running and running.group(1) == target.group(0):
        print(f"[SKIP] Already running {target.group(0)}. Not reloading. Next: arista_eos_step5_postcheck.")
        return

    # 2. The boot image must be the new image (step 3), and it must be intact (step 2)
    boot = re.search(r"Software image:\s*(\S+:\S+)", device.cli("show boot-config"))
    if not boot or boot.group(1).replace(":/", ":") != path:
        raise RuntimeError(f"Step 3: boot image is not {path}. Run arista_eos_step3_activate. Not reloading.")
    if not md5_ok(device, path, image.md5):
        raise RuntimeError(f"Step 2: {path} is missing or its MD5 is wrong. Run arista_eos_step2_stage_image. Not reloading.")

    # 3. MLAG: show the status, and stop if MLAG is active but the peer is not healthy
    mlag = device.cli("show mlag")
    for line in mlag.splitlines():
        if re.match(r"\s*(state|negotiation status|peer-link status)\s*:", line):
            print(f"MLAG {line.strip()}")
    if re.search(r"^\s*state\s*:\s*Active", mlag, flags=re.MULTILINE):
        print("MLAG is active: make sure only this peer is being reloaded.")
        if not re.search(r"negotiation status\s*:\s*Connected", mlag) or not re.search(r"peer-link status\s*:\s*Up", mlag):
            raise RuntimeError("MLAG peer is not Connected or the peer-link is not Up. Not reloading.")

    # 4. Reload and answer only the prompts we expect
    print(f"Reloading {device.name} into {image.filename}.")
    confirmed = False
    stop = None
    try:
        output = device.cli.send_command_timing("reload")
        print(output)

        if "Save?" in output:
            device.cli.send_command_timing("cancel")
            stop = "The config has unsaved changes. Reload cancelled. Save or discard them by hand, then run again."
        elif "mlag" in output.lower():
            device.cli.send_command_timing("n")
            stop = "EOS showed an MLAG warning. Reload cancelled. Check MLAG by hand."
        elif "[confirm]" not in output:
            device.cli.send_command_timing("n")
            stop = "Unexpected question from EOS. Reload cancelled. Check the output above."
        else:
            confirmed = True
            output = device.cli.send_command_timing("")  # Enter = confirm
            print(output)
    except Exception as e:
        if not confirmed:
            raise RuntimeError(f"Connection lost before the reload was confirmed ({e}). Check the switch.")
        print(f"Connection lost after confirming the reload ({type(e).__name__}).")
        print("[INITIATED] The reload started; it is NOT confirmed that the switch came back.")
        print("When the switch is back, run arista_eos_step5_postcheck.")
        return

    if stop:
        raise RuntimeError(stop)

    print("[UNCONFIRMED] The reload was confirmed, but the connection is still open. Check the switch.")
    print("When the switch is back, run arista_eos_step5_postcheck.")
