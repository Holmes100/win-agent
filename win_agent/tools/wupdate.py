"""Windows Update: recent install history + reset the update components.

"Updates keep failing" is a top-tier complaint; the canonical fix is to stop the
update services, rename SoftwareDistribution / catroot2 (corrupted download
store + catalog), and let them rebuild. Read the history first to confirm the
failure pattern.
"""

from __future__ import annotations

import re
from typing import Any

from ..powershell import run_ps
from . import _state
from ._common import as_list, parse_json

# Services the update stack depends on (stopped/restarted around the reset).
UPDATE_SERVICES = ("wuauserv", "bits", "cryptsvc")

# (path, rename-to) — renamed rather than deleted so the evidence survives.
RENAME_TARGETS = (
    ("C:\\Windows\\SoftwareDistribution", "C:\\Windows\\SoftwareDistribution.old"),
    ("C:\\Windows\\System32\\catroot2", "C:\\Windows\\System32\\catroot2.old"),
)

KB_RE = re.compile(r"KB\d{6,7}\b", re.IGNORECASE)

_HISTORY_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$ev = Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-WindowsUpdateClient/Operational'; Id=19,20,43} -MaxEvents __LIMIT__ |
  Select-Object TimeCreated,Id,@{n='Message';e={($_.Message -split "`n")[0]}}
$hf = Get-HotFix | Sort-Object InstalledOn -Descending |
  Select-Object -First 10 HotFixID,Description,InstalledOn
[PSCustomObject]@{ events = $ev; hotfixes = $hf } | ConvertTo-Json -Compress -Depth 3
"""

_RESET_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$res = @{ stopped = @(); renamed = @(); started = @(); errors = @() }
foreach ($s in 'wuauserv','bits','cryptsvc') {
  try { Stop-Service -Name $s -Force -ErrorAction Stop; $res.stopped += $s }
  catch { $res.errors += ('stop:' + $s + ':' + $_.Exception.Message) }
}
foreach ($t in @(@('C:\Windows\SoftwareDistribution','C:\Windows\SoftwareDistribution.old'),
                 @('C:\Windows\System32\catroot2','C:\Windows\System32\catroot2.old'))) {
  try {
    if (Test-Path -LiteralPath $t[1]) { Remove-Item -LiteralPath $t[1] -Recurse -Force -ErrorAction Stop }
    if (Test-Path -LiteralPath $t[0]) {
      Rename-Item -LiteralPath $t[0] -NewName (Split-Path $t[1] -Leaf) -ErrorAction Stop
      $res.renamed += $t[1]
    }
  } catch { $res.errors += ('rename:' + $t[0] + ':' + $_.Exception.Message) }
}
foreach ($s in 'cryptsvc','bits','wuauserv') {
  try { Start-Service -Name $s -ErrorAction Stop; $res.started += $s }
  catch { $res.errors += ('start:' + $s + ':' + $_.Exception.Message) }
}
[PSCustomObject]$res | ConvertTo-Json -Compress -Depth 3
"""


def extract_kbs(text: str) -> list[str]:
    """KB numbers mentioned in a message, e.g. 'KB5034441'."""
    return KB_RE.findall(text or "")


def summarize_update_history(data: Any) -> dict[str, Any]:
    """Which KBs were touched recently, and how many installs failed."""
    events = as_list(data.get("events")) if isinstance(data, dict) else []
    kbs: list[str] = []
    failures = 0
    for e in events:
        if not isinstance(e, dict):
            continue
        if str(e.get("Id")) == "20":
            failures += 1
        for kb in extract_kbs(str(e.get("Message") or "")):
            if kb.upper() not in kbs:
                kbs.append(kb.upper())
    return {"recently_touched_kbs": kbs, "recent_failures": failures}


def validate_reset_result(data: Any) -> dict[str, Any]:
    """Check the reset actually stopped/renamed/restarted everything it should."""
    d = data if isinstance(data, dict) else {}
    errors = [str(e) for e in as_list(d.get("errors"))]
    started = [str(x) for x in as_list(d.get("started"))]
    not_restarted = [s for s in UPDATE_SERVICES if s not in started]
    return {"ok": not errors and not not_restarted,
            "renamed": [str(x) for x in as_list(d.get("renamed"))],
            "errors": errors, "not_restarted": not_restarted}


async def get_update_history(limit: int = 20) -> dict[str, Any]:
    """Recent update install events (success/failure) + latest installed hotfixes."""
    limit = max(1, min(int(limit), 100))
    r = await run_ps(_HISTORY_SCRIPT.replace("__LIMIT__", str(limit)))
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    data = parse_json(r.stdout)
    out = summarize_update_history(data)
    out["events"] = as_list(data.get("events")) if isinstance(data, dict) else []
    out["hotfixes"] = as_list(data.get("hotfixes")) if isinstance(data, dict) else []
    return out


async def reset_update_components() -> dict[str, Any]:
    """Stop the update services, rename SoftwareDistribution + catroot2, restart.

    Needs elevation; a reboot afterwards is recommended. The renamed folders are
    kept as .old so the previous state is recoverable. Audited. Call
    ``create_restore_point`` first if the user wants extra safety.
    """
    r = await run_ps(_RESET_SCRIPT, timeout=600)
    data = parse_json(r.stdout) if r.ok else None
    verdict = validate_reset_result(data)
    ok = r.ok and verdict["ok"]
    if _state.audit:
        _state.audit.log(tool="reset_update_components", command="stop svc; rename "
                         "SoftwareDistribution/catroot2 -> .old; start svc",
                         result="ok" if ok else str(verdict["errors"])[:500],
                         error="" if ok else (r.stderr or r.stdout).strip()[:500])
    return {"ok": ok, "reboot_recommended": True, **verdict,
            "error": "" if ok else (r.stderr or r.stdout).strip()[:500]}


def register(mcp) -> None:
    mcp.add_tool(get_update_history, name="get_update_history",
                 description="Recent Windows Update install events (Id 19=installed, "
                             "20=failed, 43=merged) plus the latest hotfixes. Confirms the "
                             "'updates keep failing' pattern before repairing. Param: limit.")
    mcp.add_tool(reset_update_components, name="reset_update_components",
                 description="Reset the Windows Update components: stop wuauserv/bits/cryptsvc, "
                             "rename SoftwareDistribution + catroot2 to .old, restart services. "
                             "Needs elevation + reboot. Audited.")
