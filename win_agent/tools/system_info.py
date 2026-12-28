"""System overview tool."""

from __future__ import annotations

from typing import Any

from ..powershell import run_ps
from ._common import parse_json


async def get_system_info() -> dict[str, Any]:
    """OS version, uptime, hostname and hardware summary."""
    script = r"""
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
# PS2/Get-WmiObject path returns WMI datetime strings, PS3+ CIM returns DateTime
$bt = $os.LastBootUpTime
if ($bt -is [string]) { $bt = [System.Management.ManagementDateTimeConverter]::ToDateTime($bt) }
[PSCustomObject]@{
  hostname        = $env:COMPUTERNAME
  os              = ($os.Caption + ' (build ' + $os.BuildNumber + ')')
  version         = $os.Version
  last_boot       = $bt.ToString('yyyy-MM-ddTHH:mm:sszzz')
  uptime_hours    = [Math]::Round(((Get-Date) - $bt).TotalHours, 1)
  manufacturer    = $cs.Manufacturer
  model           = $cs.Model
  cpu             = $cpu.Name
  ram_gb          = [Math]::Round($cs.TotalPhysicalMemory/1GB, 1)
  free_ram_gb     = [Math]::Round($os.FreePhysicalMemory/1MB, 1)
} | ConvertTo-Json -Compress
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    data = parse_json(r.stdout)
    return data if isinstance(data, dict) else {"raw": r.stdout}


def register(mcp) -> None:
    mcp.add_tool(get_system_info, name="get_system_info",
                 description="OS version/build, uptime, hostname, CPU, RAM and free RAM. "
                             "Call this first to orient yourself on the machine.")
