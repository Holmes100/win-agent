"""System restore points + pending-reboot detection.

The write-before-repair primitive: an agent should call ``create_restore_point``
before heavier fixes (service surgery, update-component resets, registry work),
and ``get_pending_reboot`` after servicing operations (sfc/dism/update resets)
to know whether a reboot is still owed.
"""

from __future__ import annotations

from typing import Any

from ..powershell import run_ps
from . import _state
from ._common import parse_json, quote

_PENDING_REBOOT_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$cbs = Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending'
$wu  = Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'
$sm  = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' -Name PendingFileRenameOperations -ErrorAction SilentlyContinue
[PSCustomObject]@{
  cbs_reboot_pending   = [bool]$cbs
  wu_reboot_required   = [bool]$wu
  pending_file_renames = [bool]$sm
} | ConvertTo-Json -Compress
"""

_RESTORE_STATUS_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$sr = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\SystemRestore' -ErrorAction SilentlyContinue
$last = Get-ComputerRestorePoint -ErrorAction SilentlyContinue |
  Sort-Object CreationTime -Descending |
  Select-Object -First 1 SequenceNumber,Description,CreationTime
[PSCustomObject]@{
  rps_enabled = if ($sr -and $sr.DisableSR -eq 1) { $false } else { $true }
  last        = $last
} | ConvertTo-Json -Compress -Depth 3
"""


def summarize_pending_reboot(flags: Any) -> dict[str, Any]:
    """Turn the raw registry booleans into a verdict the agent can act on."""
    if not isinstance(flags, dict):
        flags = {}
    reasons = []
    if flags.get("cbs_reboot_pending"):
        reasons.append("Component Based Servicing has pending operations (updates/servicing)")
    if flags.get("wu_reboot_required"):
        reasons.append("Windows Update requires a reboot")
    if flags.get("pending_file_renames"):
        reasons.append("file renames are queued for the next boot (PendingFileRenameOperations)")
    return {"reboot_pending": bool(reasons), "reasons": reasons}


def summarize_restore_status(data: Any) -> dict[str, Any]:
    """Normalize the status script output; unknown stays ``None``."""
    if not isinstance(data, dict):
        return {"rps_enabled": None, "last_restore_point": None}
    last = data.get("last") or None
    return {"rps_enabled": data.get("rps_enabled"), "last_restore_point": last}


async def get_pending_reboot() -> dict[str, Any]:
    """Report whether Windows still owes a reboot (CBS / Windows Update / queued file renames)."""
    r = await run_ps(_PENDING_REBOOT_SCRIPT)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    return summarize_pending_reboot(parse_json(r.stdout))


async def get_restore_status() -> dict[str, Any]:
    """Is SystemRestore enabled, and when was the last restore point taken?"""
    r = await run_ps(_RESTORE_STATUS_SCRIPT)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    return summarize_restore_status(parse_json(r.stdout))


async def create_restore_point(description: str = "win-agent checkpoint") -> dict[str, Any]:
    """Create a system restore point (MODIFY_SETTINGS). Needs elevation.

    Also sets SystemRestorePointCreationFrequency=0 so back-to-back checkpoints
    are not silently skipped by Windows' default one-per-24h throttle. Call this
    before heavier fixes so the user has a way back.
    """
    script = f"""
$ErrorActionPreference='Stop'
try {{
  Enable-ComputerRestore -Drive $env:SystemDrive -ErrorAction SilentlyContinue
  Set-ItemProperty -Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\SystemRestore' `
    -Name SystemRestorePointCreationFrequency -Type DWord -Value 0 -ErrorAction SilentlyContinue
  Checkpoint-Computer -Description {quote(description)} -RestorePointType MODIFY_SETTINGS -ErrorAction Stop
  'ok'
}} catch {{
  'error: ' + $_.Exception.Message
}}
"""
    r = await run_ps(script, timeout=300)
    out = (r.stdout or "").strip()
    ok = r.ok and out.startswith("ok")
    err = out[len("error:"):].strip() if out.startswith("error:") else (r.stderr or "").strip()
    if _state.audit:
        _state.audit.log(tool="create_restore_point", args={"description": description},
                         command="Checkpoint-Computer -RestorePointType MODIFY_SETTINGS",
                         result="ok" if ok else "", error=err[:500])
    return {"ok": ok, "error": "" if ok else (err or "checkpoint failed (needs elevation?)")}


def register(mcp) -> None:
    mcp.add_tool(get_pending_reboot, name="get_pending_reboot",
                 description="Report whether a reboot is still owed (CBS servicing, Windows "
                             "Update, queued file renames). Check this after sfc/dism/update "
                             "resets before declaring a fix complete.")
    mcp.add_tool(get_restore_status, name="get_restore_status",
                 description="Is System Restore enabled on the system drive, and when was the "
                             "last restore point taken?")
    mcp.add_tool(create_restore_point, name="create_restore_point",
                 description="Create a Windows system restore point. Needs elevation. Call this "
                             "BEFORE heavier fixes (service surgery, update-component resets, "
                             "registry writes) so the user has a rollback path. Audited.")
