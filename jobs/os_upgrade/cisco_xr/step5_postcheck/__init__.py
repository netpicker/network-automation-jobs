import re

from comfy.automate import job

# Job:       cisco_xr_step5_postcheck
# Purpose:   After the reload, check the new IOS XR version and optionally commit it.
#            commit = no (default) only checks. Set commit = yes to make it persistent.
#            Add your own health checks (interfaces, routing, ...) in part 4 below.
# Platform:  Modern Cisco IOS XR/eXR using one .iso or Golden ISO (GISO)
# Variables: file_tag - tag of the uploaded .iso image
#            commit   - yes to run "install commit synchronous" when checks pass
# Rollback:  Before commit, use the platform's documented "install rollback" procedure.

INSTALL_TIMEOUT = 60 * 60  # seconds


def software_id(output):
    """The hash or label printed by an IOS XR install summary."""
    match = (re.search(r"Software Hash\s*:\s*(\S+)", output, flags=re.IGNORECASE)
             or re.search(r"Label\s*:\s*(\S+)", output, flags=re.IGNORECASE))
    return match.group(1) if match else None


@job(platform=['cisco_xr'], backup_before=False, backup_after=False)
def cisco_xr_step5_postcheck(device, file_tag: str, commit: bool = False):
    image = device.file(file_tag)

    # 1. Target version from the ISO filename.
    safe_name = re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.iso", image.filename, flags=re.IGNORECASE)
    target = re.search(r"(?<!\d)(\d+\.\d+\.\d+)(?!\d)", image.filename)
    if not safe_name or not target:
        raise ValueError(f"{image.filename} is not a supported IOS XR .iso image name.")
    target = target.group(1)

    commit_value = str(commit).strip().lower()
    if commit_value not in ("true", "false", "yes", "no"):
        raise ValueError("commit must be yes or no.")
    do_commit = commit_value in ("true", "yes")

    # 2. The install operation (step 3) must have finished. Checked first: while it runs,
    #    the router may not have reloaded into the new version yet.
    request = device.cli("show install request")
    print("Install request status:")
    print(request)
    request_lower = request.lower()
    if "in progress" in request_lower and "no install operation in progress" not in request_lower:
        raise RuntimeError("Step 3: the install operation is still in progress. Run this job again later.")
    if re.search(r"State\s*:\s*Failure", request, flags=re.IGNORECASE):
        raise RuntimeError("Step 3: the install operation reports failure. Not committing.")

    # 3. The target version must be running.
    version = device.cli("show version")
    running = re.search(
        r"(?:Cisco IOS XR Software|IOS XR)\s*,?\s*Version\s*:?\s*(\d+\.\d+\.\d+)",
        version,
        flags=re.IGNORECASE,
    )
    running = running.group(1) if running else None
    print(f"Target version:  {target}")
    print(f"Running version: {running or 'unknown'}")
    if running != target:
        raise RuntimeError(f"Step 3: {device.name} is not running IOS XR {target}. "
                           f"Complete cisco_xr_step3_activate and the reload. Not committing.")

    # Show whether the running software is already persistent.
    active = software_id(device.cli("show install active summary"))
    committed = software_id(device.cli("show install committed summary"))
    print(f"Active software:    {active or 'unknown'}")
    print(f"Committed software: {committed or 'unknown'}")
    if not active or not committed:
        raise RuntimeError("Could not read the active and committed software sets. Not committing.")

    # 4. Platform status and a place for site-specific health checks.
    print("Platform status:")
    print(device.cli("show platform"))
    print("[MANUAL] Review platform, interfaces, routing and service health before committing.")
    # Add your own health checks here (interfaces, neighbors, routes, ...)

    # 5. Commit, or report the current state.
    if active == committed:
        print(f"[SUCCESS] {device.name} is running IOS XR {target} and it is committed.")
        return

    if not do_commit:
        print(f"[SUCCESS] Checks passed. IOS XR {target} is running but NOT committed (commit = no).")
        print("Review the router, then run this job with commit = yes to make the upgrade persistent.")
        return

    output = device.cli.send_command("install commit synchronous", read_timeout=INSTALL_TIMEOUT)
    print(output)
    if re.search(r"\b(failed|failure|error:)\b", output, flags=re.IGNORECASE):
        raise RuntimeError("Install commit reported an error. See the output above.")

    # Verify persistence instead of relying only on command text.
    request = device.cli("show install request")
    if "in progress" in request.lower() and "no install operation in progress" not in request.lower():
        raise RuntimeError("Install commit is still in progress. Run this job again when it finishes.")

    active = software_id(device.cli("show install active summary"))
    committed = software_id(device.cli("show install committed summary"))
    if not active or active != committed:
        raise RuntimeError("Active and committed software still differ after install commit.")

    print(f"[SUCCESS] {device.name} is running IOS XR {target} and the upgrade is committed.")
