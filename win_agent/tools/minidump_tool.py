"""Crash dump (minidump) tools — the deepest layer of crash analysis.

``list_minidumps`` enumerates dump files; ``parse_minidump`` extracts the
faulting module from a dump using the ``minidump`` library. The module-matching
logic is a pure, unit-tested function.
"""

from __future__ import annotations

from typing import Any

from ..powershell import run_ps
from ._common import as_list, parse_json, quote


def find_module_for_address(modules: list[dict[str, Any]], addr: int) -> str | None:
    """Return the name of the module whose address range contains ``addr``.

    Each module is ``{"name": str, "baseaddress": int, "size": int}``.
    """
    for mod in modules:
        base = int(mod.get("baseaddress", 0) or 0)
        size = int(mod.get("size", 0) or 0)
        if size and base <= addr < base + size:
            return mod.get("name")
    return None


async def list_minidumps() -> dict[str, Any]:
    """List crash dump files in C:\\Windows\\Minidump and MEMORY.DMP."""
    script = r"""
$ErrorActionPreference='SilentlyContinue'
$items = @()
Get-ChildItem 'C:\Windows\Minidump\*.dmp' -ErrorAction SilentlyContinue | ForEach-Object {
  $items += [PSCustomObject]@{Path=$_.FullName; SizeKB=[Math]::Round($_.Length/1KB); LastWrite=$_.LastWriteTime.ToString('yyyy-MM-ddTHH:mm:sszzz')}
}
$mem = Get-Item 'C:\Windows\MEMORY.DMP' -ErrorAction SilentlyContinue
if ($mem) { $items += [PSCustomObject]@{Path=$mem.FullName; SizeKB=[Math]::Round($mem.Length/1KB); LastWrite=$mem.LastWriteTime.ToString('yyyy-MM-ddTHH:mm:sszzz')} }
if ($items) { $items | ConvertTo-Json -Compress -Depth 2 } else { '[]' }
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    dumps = as_list(parse_json(r.stdout))
    return {"count": len(dumps), "dumps": dumps}


async def parse_minidump(path: str) -> dict[str, Any]:
    """Parse a crash dump and report the faulting module (best-effort).

    Requires the ``minidump`` Python package and read access to the dump
    (typically needs elevation). Falls back to a clear error otherwise.
    """
    try:
        from minidump.minidumpfile import MinidumpFile
    except Exception as e:  # pragma: no cover - import guard
        return {"error": f"minidump library unavailable: {e}"}

    try:
        mf = MinidumpFile.parse(path)
    except Exception as e:
        return {"error": f"failed to parse dump: {e}", "path": path}

    modules: list[dict[str, Any]] = []
    try:
        for mod in getattr(mf.modules, "modules", []) or []:
            modules.append({
                "name": getattr(mod, "name", None) or getattr(mod, "fullname", None),
                "baseaddress": int(getattr(mod, "baseaddress", 0) or 0),
                "size": int(getattr(mod, "size", 0) or 0),
            })
    except Exception:
        pass

    exception_address = None
    try:
        recs = getattr(mf.exception, "exception_records", []) or []
        if recs:
            exception_address = int(getattr(recs[0], "ExceptionAddress", 0) or 0)
    except Exception:
        pass

    faulting = find_module_for_address(modules, exception_address) if exception_address else None
    return {
        "path": path,
        "exception_address": hex(exception_address) if exception_address else None,
        "faulting_module": faulting,
        "module_count": len(modules),
        "modules": [m["name"] for m in modules if m.get("name")][:50],
    }


def register(mcp) -> None:
    mcp.add_tool(list_minidumps, name="list_minidumps",
                 description="List crash dump files (.dmp) under C:\\Windows\\Minidump and "
                             "C:\\Windows\\MEMORY.DMP with sizes and timestamps.")
    mcp.add_tool(parse_minidump, name="parse_minidump",
                 description="Parse a crash dump (.dmp) to find the faulting module and exception "
                             "address. Pass a path from list_minidumps. Needs elevation + the "
                             "'minidump' package. Param: path.")
