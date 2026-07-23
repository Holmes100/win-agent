"""Performance tools: top processes (psutil, cross-platform) and disk health."""

from __future__ import annotations

import time
from typing import Any

from ..powershell import run_ps
from ._common import as_list, parse_json


async def get_top_processes(n: int = 10) -> dict[str, Any]:
    """Top processes by CPU and memory usage."""
    import psutil

    # Prime cpu_percent counters, then sample after a short interval.
    for p in psutil.process_iter(["pid", "name"]):
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    time.sleep(0.25)

    rows = []
    for p in psutil.process_iter(["pid", "name", "memory_percent"]):
        try:
            rows.append({
                "pid": p.info["pid"],
                "name": p.info["name"],
                "cpu_percent": round(p.cpu_percent(None), 1),
                "memory_percent": round(p.info["memory_percent"] or 0.0, 2),
            })
        except Exception:
            continue

    top_cpu = sorted(rows, key=lambda x: x["cpu_percent"], reverse=True)[:n]
    top_mem = sorted(rows, key=lambda x: x["memory_percent"], reverse=True)[:n]
    load = psutil.getloadavg() if hasattr(psutil, "getloadavg") else None
    return {
        "cpu_percent_total": round(psutil.cpu_percent(interval=None), 1),
        "memory_percent_total": round(psutil.virtual_memory().percent, 1),
        "load_avg": list(load) if load else None,
        "top_cpu": top_cpu,
        "top_memory": top_mem,
    }


async def get_disk_health() -> dict[str, Any]:
    """Physical disk SMART/health status and volume free space."""
    script = r"""
$ErrorActionPreference='SilentlyContinue'
$phys = Get-PhysicalDisk | Select-Object DeviceId,FriendlyName,MediaType,HealthStatus,OperationalStatus,@{n='SizeGB';e={[Math]::Round($_.Size/1GB,1)}}
$vol = Get-Volume | Where-Object {$_.DriveLetter} | Select-Object DriveLetter,FileSystemLabel,FileSystem,@{n='SizeGB';e={[Math]::Round($_.Size/1GB,1)}},@{n='FreeGB';e={[Math]::Round($_.SizeRemaining/1GB,1)}}
[PSCustomObject]@{ physical = $phys; volumes = $vol } | ConvertTo-Json -Compress -Depth 4
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    data = parse_json(r.stdout)
    return {
        "physical": as_list(data.get("physical")) if isinstance(data, dict) else [],
        "volumes": as_list(data.get("volumes")) if isinstance(data, dict) else [],
    }


def register(mcp) -> None:
    mcp.add_tool(get_top_processes, name="get_top_processes",
                 description="Top processes by CPU and memory, plus overall CPU/memory usage. "
                             "Param: n (default 10).")
    mcp.add_tool(get_disk_health, name="get_disk_health",
                 description="Physical disk SMART/health/operational status and per-volume free "
                             "space. Look for HealthStatus != Healthy or low free space.")
