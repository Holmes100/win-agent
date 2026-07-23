"""Common fix actions: DNS flush, temp cleanup, kill process, SFC, DISM.

All audited. None require approval — this server trusts its authenticated
caller by design.
"""

from __future__ import annotations

from typing import Any

from ..powershell import run_command, run_ps
from . import _state
from ._common import quote


async def flush_dns() -> dict[str, Any]:
    cmd = "Clear-DnsClientCache -Confirm:$false"
    r = await run_ps(cmd)
    # Clear-DnsClientCache prints nothing on success; fall back to ipconfig.
    if not r.ok:
        cmd = "ipconfig /flushdns"
        r2 = await run_command(cmd, shell="powershell")
        if _state.audit:
            _state.audit.log(tool="flush_dns", command=cmd, result=r2.stdout[:500])
        return {"ok": r2.ok, "output": (r2.stdout or r2.stderr).strip()}
    if _state.audit:
        _state.audit.log(tool="flush_dns", command=cmd, result="ok")
    return {"ok": True, "output": "dns cache cleared"}


async def clear_temp_files(older_than_days: int = 7) -> dict[str, Any]:
    days = int(older_than_days)
    cmd = (
        "$cut=(Get-Date).AddDays(-" + str(days) + "); $paths=@($env:TEMP,'C:\\Windows\\Temp'); "
        "$count=0; $bytes=0; foreach($p in $paths){ Get-ChildItem $p -Recurse -Force "
        "-ErrorAction SilentlyContinue | Where-Object{!$_.PSIsContainer -and "
        "$_.LastWriteTime -lt $cut} | ForEach-Object{ try{ $sz=$_.Length; "
        "Remove-Item $_.FullName -Force -ErrorAction Stop; $count++; $bytes+=$sz }catch{} } }; "
        "[PSCustomObject]@{removed=$count; bytes=$bytes} | ConvertTo-Json -Compress"
    )
    r = await run_ps(cmd, timeout=300)
    if _state.audit:
        _state.audit.log(tool="clear_temp_files", args={"older_than_days": days},
                         command="Remove-Item TEMP/Windows\\Temp older than cut",
                         result=r.stdout[:500], error="" if r.ok else r.stderr[:500])
    from ._common import parse_json
    data = parse_json(r.stdout) if r.ok else None
    return {"ok": r.ok, "summary": data, "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def kill_process(name: str = "", pid: int = 0) -> dict[str, Any]:
    if pid:
        cmd = f"Stop-Process -Id {int(pid)} -Force"
        arg = {"pid": int(pid)}
    elif name:
        cmd = f"Stop-Process -Name {quote(name)} -Force"
        arg = {"name": name}
    else:
        return {"ok": False, "error": "provide name or pid"}
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="kill_process", args=arg, command=cmd,
                         error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "returncode": r.returncode,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def run_sfc(timeout: float = 1800) -> dict[str, Any]:
    """Run 'sfc /scannow' (system file checker). Needs elevation."""
    r = await run_command("sfc /scannow", shell="cmd", timeout=timeout)
    if _state.audit:
        _state.audit.log(tool="run_sfc", command="sfc /scannow",
                         result=r.stdout[-500:], error="" if r.ok else r.stderr[:500])
    tail = "\n".join((r.stdout or "").splitlines()[-15:])
    return {"ok": r.ok, "returncode": r.returncode, "tail": tail}


async def run_dism(timeout: float = 1800) -> dict[str, Any]:
    """Run 'DISM /Online /Cleanup-Image /RestoreHealth'. Needs elevation."""
    r = await run_command("DISM /Online /Cleanup-Image /RestoreHealth", shell="cmd", timeout=timeout)
    if _state.audit:
        _state.audit.log(tool="run_dism", command="DISM /Online /Cleanup-Image /RestoreHealth",
                         result=r.stdout[-500:], error="" if r.ok else r.stderr[:500])
    tail = "\n".join((r.stdout or "").splitlines()[-15:])
    return {"ok": r.ok, "returncode": r.returncode, "tail": tail}


def register(mcp) -> None:
    mcp.add_tool(flush_dns, name="flush_dns", description="Flush the DNS resolver cache. Audited.")
    mcp.add_tool(clear_temp_files, name="clear_temp_files",
                 description="Delete files older than N days from %TEMP% and C:\\Windows\\Temp. "
                             "Param: older_than_days (default 7). Audited.")
    mcp.add_tool(kill_process, name="kill_process",
                 description="Kill a process by name or pid. Params: name (optional), pid (optional). Audited.")
    mcp.add_tool(run_sfc, name="run_sfc",
                 description="Run 'sfc /scannow' to repair system files. Slow (~minutes), needs elevation. Audited.")
    mcp.add_tool(run_dism, name="run_dism",
                 description="Run 'DISM /Online /Cleanup-Image /RestoreHealth' to repair the Windows image. "
                             "Slow (~minutes), needs elevation. Audited.")
