import re

from comfy.automate import job

# Job:       juniper_junos_step3_activate
# Purpose:   Install the staged package with "request system software add ... no-copy".
#            The new version is used after the next reboot. This job does NOT reboot.
# Platform:  Standalone Junos devices with a single Routing Engine, standard .tgz package install.
# Variables: file_tag - tag of the uploaded package (.tgz)
# Rollback:  Before the reboot, "request system software rollback" removes the pending install on
#            many platforms, but not on all (it depends on the platform and release). Check the
#            Juniper documentation for your platform; this job does not roll back automatically.
# Next:      juniper_junos_step4_reload, only after this job reported [SUCCESS]

IMAGE_DIR = "/var/tmp"
INSTALL_TIMEOUT = 60 * 60  # seconds; increase it for slow platforms


def calculated_md5(device, path):
    """MD5 calculated by the device, or None if it could not be calculated."""
    output = device.cli.send_command(f"file checksum md5 {path}", read_timeout=900)
    match = re.search(r"=\s*([0-9a-fA-F]{32})", output)
    return match.group(1).lower() if match else None


# Installs new software: take a backup before and after.
@job(platform=['juniper_junos'], backup_before=True, backup_after=True)
def juniper_junos_step3_activate(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{IMAGE_DIR}/{image.filename}"

    # 1. Already running the target version: nothing to install
    target = re.search(r"\d+\.\d[A-Z]\d+(-[SD]\d+)?(\.\d+)?", image.filename)
    running = re.search(r"Junos:\s*(\S+)", device.cli("show version"))
    if target and running and running.group(1) == target.group(0):
        print(f"[SKIP] Already running {target.group(0)}. Nothing to install. Next: juniper_junos_step5_postcheck.")
        return

    # 2. Step 1 and step 2 conditions, checked again in case a step was skipped
    problems = []
    if len(re.findall(r"^\s*\d+\s+\(FPC\s+\d+\)", device.cli("show virtual-chassis"), flags=re.MULTILINE)) > 1:
        problems.append("Step 1: Virtual Chassis is not supported.")
    re_output = device.cli("show chassis routing-engine")
    if len(re.findall(r"Slot \d+:", re_output)) > 1 or "Routing Engine status" not in re_output:
        problems.append("Step 1: could not confirm a single Routing Engine.")
    if "no shutdown/reboot scheduled" not in device.cli("show system reboot").lower():
        problems.append("Step 1: a reboot is already scheduled. Cancel it first.")
    if calculated_md5(device, path) != image.md5.lower():
        problems.append(f"Step 2: {path} is missing or its MD5 is wrong. Run juniper_junos_step2_stage_image.")

    if problems:
        for problem in problems:
            print(f"[FAILED] {problem}")
        raise RuntimeError("Checks failed. Nothing installed.")

    # 3. Install (takes 10-30 minutes, nothing reboots)
    output = device.cli.send_command(f"request system software add {path} no-copy", read_timeout=INSTALL_TIMEOUT)
    print(output)

    # 4. Only report success when Junos says a reboot is needed to finish the install
    if re.search(r"\berror\b|\babort|\bfailed\b", output, flags=re.IGNORECASE):
        raise RuntimeError("The install reported an error. See the output above. Nothing was rebooted.")
    if not re.search(r"reboot is required to (install|complete)", output, flags=re.IGNORECASE):
        raise RuntimeError("Installation NOT confirmed: the expected 'A reboot is required ...' message is missing. "
                           "Check 'show system software' / the output above before rebooting.")

    print(f"[SUCCESS] {image.filename} is installed and is used after the next reboot.")
    print("Next: juniper_junos_step4_reload.")
