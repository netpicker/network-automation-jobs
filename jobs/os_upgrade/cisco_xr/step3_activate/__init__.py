import re

from comfy.automate import job

# Job:       cisco_xr_step3_activate
# Purpose:   Run "install replace" with the staged ISO. THE ROUTER MAY RELOAD.
#            Run this job only in the maintenance window. There is no step 4.
# Platform:  Modern Cisco IOS XR/eXR using one .iso or Golden ISO (GISO)
# Scope:     A standard ISO upgrade on a router with one active RP.
#            Not supported: classic PIE installs, SMUs/RPMs, ISSU, dual RPs.
# Variables: file_tag - tag of the uploaded .iso image
# Important: After the router returns, run step 5 to verify and commit the upgrade.
# Rollback:  Before commit, use the platform's documented "install rollback" procedure.
# Next:      cisco_xr_step5_postcheck (after the reload)

IMAGE_DIR = "/harddisk:/"


def calculated_md5(device, path):
    """MD5 calculated by the router, or None if it could not be calculated."""
    output = device.cli.send_command(f"show md5 file {path}", read_timeout=900)
    match = re.search(r"\b([0-9a-fA-F]{32})\b", output)
    return match.group(1).lower() if match else None


# install replace can reload the router: backup before only.
@job(platform=['cisco_xr'], backup_before=True, backup_after=False)
def cisco_xr_step3_activate(device, file_tag: str):
    image = device.file(file_tag)
    path = f"{IMAGE_DIR}{image.filename}"

    # 1. Validate the filename before using it in a CLI command.
    safe_name = re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.iso", image.filename, flags=re.IGNORECASE)
    target = re.search(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)", image.filename)
    if not safe_name or not target:
        raise ValueError(f"{image.filename} is not a supported IOS XR .iso image name.")
    target = target.group(1)

    # 2. Do not reinstall the version that is already running.
    version = device.cli("show version")
    running = re.search(
        r"(?:Cisco IOS XR Software|IOS XR)\s*,?\s*Version\s*:?\s*(\d+\.\d+\.\d+)",
        version,
        flags=re.IGNORECASE,
    )
    running = running.group(1) if running else None
    if not running:
        raise RuntimeError("Could not determine the running IOS XR version. Nothing changed.")
    if running == target:
        print(f"[SKIP] Already running IOS XR {target}. Run cisco_xr_step5_postcheck.")
        return

    # 3. Nothing else may be installing, and the current software must be committed.
    request = device.cli("show install request")
    if "no install operation in progress" not in request.lower():
        raise RuntimeError("Step 1: an install operation may already be in progress. "
                           "Wait for it, or run cisco_xr_step1_precheck. Nothing changed.")

    active = device.cli("show install active summary")
    committed = device.cli("show install committed summary")
    active_id = (re.search(r"Software Hash\s*:\s*(\S+)", active, flags=re.IGNORECASE)
                 or re.search(r"Label\s*:\s*(\S+)", active, flags=re.IGNORECASE))
    committed_id = (re.search(r"Software Hash\s*:\s*(\S+)", committed, flags=re.IGNORECASE)
                    or re.search(r"Label\s*:\s*(\S+)", committed, flags=re.IGNORECASE))
    if not active_id or not committed_id or active_id.group(1) != committed_id.group(1):
        raise RuntimeError("Step 1: the active software is not confirmed as committed. "
                           "Commit or roll it back, or run cisco_xr_step1_precheck. Nothing changed.")

    # 4. This example does not automate a redundant-RP upgrade.
    if re.search(r"\bis in standby role\b", device.cli("show redundancy"), flags=re.IGNORECASE):
        raise RuntimeError("Step 1: a standby RP was detected. Dual-RP upgrades are not supported. Nothing changed.")

    # 5. The staged ISO must have the expected MD5.
    actual = calculated_md5(device, path)
    if actual != image.md5.lower():
        raise RuntimeError(
            f"Step 2: {path} is missing or its MD5 is wrong. "
            "Run cisco_xr_step2_stage_image first. Nothing changed."
        )

    # 6. Start install replace and answer only the expected confirmation.
    print(f"Starting install replace for IOS XR {target} on {device.name}.")
    print("The operation can take a long time and may reload the router.")
    confirmed = False
    try:
        output = device.cli.send_command_timing(
            f"install replace {path}", read_timeout=300, last_read=10
        )
        print(output)

        if "continue?" not in output.lower() or "[yes/no]" not in output.lower():
            raise RuntimeError("The expected confirmation was not seen. Check the output above.")

        confirmed = True
        output = device.cli.send_command_timing("yes", read_timeout=600, last_read=30)
        print(output)
    except Exception as e:
        if not confirmed:
            raise RuntimeError(f"Install replace was not confirmed ({e}). Check 'show install request'.")
        print(f"Connection lost after confirming install replace ({type(e).__name__}).")
        print(f"[INITIATED] Upgrade to IOS XR {target} started; the reload is not yet verified.")
        print("When the router is back, run cisco_xr_step5_postcheck and commit the upgrade.")
        return

    # 7. IOS XR normally starts the operation in the background.
    if re.search(r"\b(failed|failure|error:)\b", output, flags=re.IGNORECASE):
        raise RuntimeError("Install replace reported an error. Check the output and 'show install request'.")
    if "operation" not in output.lower() or "started" not in output.lower():
        raise RuntimeError("Install replace was confirmed, but its start could not be verified.")

    print(f"[INITIATED] Upgrade to IOS XR {target} started in the background.")
    print("Monitor 'show install request'. After the reload, run cisco_xr_step5_postcheck and commit.")
