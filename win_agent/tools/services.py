"""Windows services: read status + write actions (restart/stop/start/startmode)."""

from __future__ import annotations

from typing import Any

from ..powershell import run_ps
from . import _state
from ._common import as_list, parse_json, quote

_VALID_STARTMODES = {"Automatic", "Manual", "Disabled", "Boot", "System"}


def classify_failed_services(services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag services that look misconfigured: Auto-start but Stopped."""
    out = []
    for svc in services:
        if str(svc.get("StartMode", "")).lower() == "auto" \
                and str(svc.get("State", "")).lower() == "stopped":
            out.append({"name": svc.get("Name"),
                        "display_name": svc.get("DisplayName"),
                        "state": svc.get("State"),
                        "start_mode": svc.get("StartMode")})
    return out


async def get_services(failed_only: bool = False) -> dict[str, Any]:
    """List services (Name/DisplayName/State/StartMode). Optionally only suspicious ones."""
    script = r"""
$ErrorActionPreference='SilentlyContinue'
Get-CimInstance Win32_Service | Select-Object Name,DisplayName,State,StartMode,StartName |
  ConvertTo-Json -Compress -Depth 2
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    services = as_list(parse_json(r.stdout))
    result = {"count": len(services), "services": services}
    result["suspicious"] = classify_failed_services(services)
    if failed_only:
        return {"count": len(result["suspicious"]), "services": result["suspicious"]}
    return result


async def restart_service(name: str) -> dict[str, Any]:
    """Restart a service by name."""
    cmd = f"Restart-Service -Name {quote(name)} -Force -PassThru | Select-Object Name,State | ConvertTo-Json -Compress"
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="restart_service", args={"name": name}, command=cmd,
                         result=r.stdout[:500], error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "returncode": r.returncode,
            "service": parse_json(r.stdout) if r.ok else None,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def stop_service(name: str) -> dict[str, Any]:
    cmd = f"Stop-Service -Name {quote(name)} -Force -PassThru | Select-Object Name,State | ConvertTo-Json -Compress"
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="stop_service", args={"name": name}, command=cmd,
                         result=r.stdout[:500], error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "returncode": r.returncode,
            "service": parse_json(r.stdout) if r.ok else None,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def start_service(name: str) -> dict[str, Any]:
    cmd = f"Start-Service -Name {quote(name)} -PassThru | Select-Object Name,State | ConvertTo-Json -Compress"
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="start_service", args={"name": name}, command=cmd,
                         result=r.stdout[:500], error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "returncode": r.returncode,
            "service": parse_json(r.stdout) if r.ok else None,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def set_service_startmode(name: str, mode: str) -> dict[str, Any]:
    """Set a service's startup type. mode in {Automatic, Manual, Disabled}."""
    mode = mode.capitalize()
    if mode not in {"Automatic", "Manual", "Disabled"}:
        return {"ok": False, "error": f"invalid mode '{mode}' (use Automatic/Manual/Disabled)"}
    cmd = f"Set-Service -Name {quote(name)} -StartupType {mode}"
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="set_service_startmode", args={"name": name, "mode": mode},
                         command=cmd, result="", error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "returncode": r.returncode,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


def register(mcp) -> None:
    mcp.add_tool(get_services, name="get_services",
                 description="List Windows services with state and start mode, plus a "
                             "'suspicious' subset (Auto-start but Stopped). "
                             "Param: failed_only (default false) to return only suspicious.")
    mcp.add_tool(restart_service, name="restart_service",
                 description="Restart a Windows service by name. Audited.")
    mcp.add_tool(stop_service, name="stop_service",
                 description="Stop a Windows service by name. Audited.")
    mcp.add_tool(start_service, name="start_service",
                 description="Start a Windows service by name. Audited.")
    mcp.add_tool(set_service_startmode, name="set_service_startmode",
                 description="Set a service startup type. Params: name, mode "
                             "(Automatic/Manual/Disabled). Audited.")
