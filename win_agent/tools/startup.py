"""Startup / autorun items: enumerate and disable."""

from __future__ import annotations

from typing import Any

from ..powershell import run_ps
from . import _state
from ._common import as_list, parse_json, quote


async def get_startup_items() -> dict[str, Any]:
    """Autoruns from the registry Run keys and the Startup folders."""
    script = r"""
$ErrorActionPreference='SilentlyContinue'
$paths = @(
 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run',
 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run',
 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'
)
$out = @()
foreach ($p in $paths) {
  $k = Get-ItemProperty -Path $p -ErrorAction SilentlyContinue
  if ($k) {
    foreach ($prop in $k.PSObject.Properties) {
      if ($prop.Name -notlike 'PS*') { $out += [PSCustomObject]@{Location=$p; Name=$prop.Name; Command=$prop.Value} }
    }
  }
}
$dirs = @("$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup", "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Startup")
foreach ($d in $dirs) {
  Get-ChildItem $d -ErrorAction SilentlyContinue | ForEach-Object { $out += [PSCustomObject]@{Location=$d; Name=$_.Name; Command=$_.FullName} }
}
if ($out) { $out | ConvertTo-Json -Compress -Depth 2 } else { '[]' }
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    items = as_list(parse_json(r.stdout))
    return {"count": len(items), "items": items}


async def disable_startup_item(name: str, scope: str = "HKCU") -> dict[str, Any]:
    """Remove an autorun entry from a registry Run key.

    scope is HKCU (default) or HKLM (needs elevation). Only the registry Run
    keys are supported — Startup-folder shortcuts must be deleted by path via
    run_command.
    """
    scope = scope.upper()
    root = {"HKCU": "HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run",
            "HKLM": "HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Run"}.get(scope)
    if not root:
        return {"ok": False, "error": "scope must be HKCU or HKLM"}
    cmd = f"Remove-ItemProperty -Path {quote(root)} -Name {quote(name)} -ErrorAction Stop"
    r = await run_ps(f"try {{ {cmd} }} catch {{ $_.Exception.Message }}")
    if _state.audit:
        _state.audit.log(tool="disable_startup_item", args={"name": name, "scope": scope},
                         command=cmd, result=r.stdout[:500], error="" if r.ok else "")
    return {"ok": r.ok, "returncode": r.returncode,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


def register(mcp) -> None:
    mcp.add_tool(get_startup_items, name="get_startup_items",
                 description="List autorun entries from registry Run keys and Startup folders "
                             "(name, command, location).")
    mcp.add_tool(disable_startup_item, name="disable_startup_item",
                 description="Remove an autorun entry from a registry Run key. "
                             "Params: name, scope (HKCU default, or HKLM for elevation). Audited.")
