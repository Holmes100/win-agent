"""Storage analysis + cleanup: what's eating the disk, and safe ways to shrink it.

Covers the "C: is full / PC is slow" family: scan the biggest space consumers,
inspect and clean the WinSxS component store, empty the recycle bin.
"""

from __future__ import annotations

from typing import Any

from ..powershell import run_command, run_ps
from . import _state
from ._common import as_list, parse_json, quote

_SCAN_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$root = Get-Item -LiteralPath __ROOT__ -ErrorAction Stop
$out = @()
Get-ChildItem -LiteralPath $root.FullName -Force -ErrorAction SilentlyContinue | ForEach-Object {
  if ($_.PSIsContainer) {
    $m = Get-ChildItem -LiteralPath $_.FullName -Recurse -Force -File -ErrorAction SilentlyContinue |
         Measure-Object -Sum Length
    $out += [PSCustomObject]@{ name = $_.Name; type = 'dir'; bytes = [int64]($m.Sum) }
  } else {
    $out += [PSCustomObject]@{ name = $_.Name; type = 'file'; bytes = [int64]$_.Length }
  }
}
if ($out) { $out | ConvertTo-Json -Compress -Depth 2 } else { '[]' }
"""


def rank_children(items: Any, top: int = 15) -> list[dict[str, Any]]:
    """Sort scanned children by size desc (GiB, PS ``/1GB`` convention), tolerate junk."""
    rows = []
    for it in as_list(items):
        if not isinstance(it, dict):
            continue
        try:
            size = int(it.get("bytes") or 0)
        except (TypeError, ValueError):
            size = 0
        rows.append({"name": it.get("name"), "type": it.get("type") or "?",
                     "bytes": size, "size_gb": round(size / (1024 ** 3), 2)})
    rows.sort(key=lambda r: r["bytes"], reverse=True)
    return rows[: max(1, int(top))]


def parse_component_store_info(text: str) -> dict[str, str]:
    """Pull the ``Key : Value`` lines DISM prints for /AnalyzeComponentStore.

    DISM output is localized — we keep whatever keys it printed; the raw text is
    returned alongside so the agent can read it either way.
    """
    info: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key, val = key.strip(), val.strip()
        if not val:
            continue
        low = key.lower()
        if any(word in low for word in ("size", "cache", "recommended", "shared", "hardlinked")):
            info[key] = val
    return info


async def scan_large_items(path: str = "C:\\", top: int = 15) -> dict[str, Any]:
    """Measure every immediate child of ``path`` (recursive size for dirs).

    Depth-1 only: ``C:\\`` itself comes back in ~a minute; drilling down into a
    huge subdir is a follow-up call with ``path`` pointed inside it.
    """
    top = max(1, min(int(top), 50))
    script = _SCAN_SCRIPT.replace("__ROOT__", quote(path))
    r = await run_ps(script, timeout=900)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    items = as_list(parse_json(r.stdout))
    return {"path": path, "count_scanned": len(items),
            "largest": rank_children(items, top=top)}


async def analyze_component_store() -> dict[str, Any]:
    """DISM /AnalyzeComponentStore — how big is WinSxS and is cleanup recommended?

    Needs elevation. Read-only; pair with ``clean_component_store`` if it says
    cleanup is recommended.
    """
    r = await run_command("Dism /Online /AnalyzeComponentStore", shell="cmd", timeout=1800)
    if _state.audit:
        _state.audit.log(tool="analyze_component_store",
                         command="Dism /Online /AnalyzeComponentStore",
                         result=r.stdout[-500:], error="" if r.ok else r.stderr[:500])
    tail = "\n".join((r.stdout or "").splitlines()[-25:])
    return {"ok": r.ok, "info": parse_component_store_info(r.stdout), "tail": tail,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def clean_component_store(reset_base: bool = False) -> dict[str, Any]:
    """DISM /StartComponentCleanup — shrink WinSxS (superseded update components).

    Needs elevation, runs 10-30+ min. ``reset_base=True`` also removes the
    ability to uninstall currently-installed updates (more space, less rollback)
    — only use when the user explicitly accepts that. Pair with
    ``create_restore_point`` first.
    """
    cmd = "DISM /Online /Cleanup-Image /StartComponentCleanup"
    if reset_base:
        cmd += " /ResetBase"
    r = await run_command(cmd, shell="cmd", timeout=3600)
    if _state.audit:
        _state.audit.log(tool="clean_component_store", args={"reset_base": bool(reset_base)},
                         command=cmd, result=r.stdout[-500:],
                         error="" if r.ok else r.stderr[:500])
    tail = "\n".join((r.stdout or "").splitlines()[-15:])
    return {"ok": r.ok, "tail": tail, "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def empty_recycle_bin() -> dict[str, Any]:
    """Empty the Recycle Bin on all drives. Audited."""
    cmd = "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="empty_recycle_bin", command=cmd,
                         result="", error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "error": "" if r.ok else (r.stderr or r.stdout).strip()}


def register(mcp) -> None:
    mcp.add_tool(scan_large_items, name="scan_large_items",
                 description="Find what's eating a drive: recursive size of each immediate "
                             "child, sorted desc. Params: path (default C:\\), top (default 15). "
                             "Drill into a big folder by calling again with a deeper path.")
    mcp.add_tool(analyze_component_store, name="analyze_component_store",
                 description="DISM /AnalyzeComponentStore: WinSxS size + whether cleanup is "
                             "recommended. Needs elevation, read-only.")
    mcp.add_tool(clean_component_store, name="clean_component_store",
                 description="DISM /StartComponentCleanup: shrink WinSxS. Needs elevation, "
                             "slow (10-30+ min). Param: reset_base (default False; True also "
                             "blocks uninstalling current updates). Audited.")
    mcp.add_tool(empty_recycle_bin, name="empty_recycle_bin",
                 description="Empty the Recycle Bin on all drives. Audited.")
