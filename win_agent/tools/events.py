"""Windows Event Log tools: blue screens, application crashes, errors.

The headline value of the project lives here — turning raw event messages into
structured, agent-friendly records so the agent can correlate "these crashes
all fault in the same module".
"""

from __future__ import annotations

import re
from typing import Any

from ..powershell import run_ps
from ._common import as_list, parse_json

# A small map of the most common bugcheck codes -> human names. Far from
# exhaustive; unknown codes fall through with their hex value.
BUGCHECK_NAMES = {
    "0x9f": "DRIVER_POWER_STATE_FAILURE",
    "0xd1": "DRIVER_IRQL_NOT_LESS_OR_EQUAL",
    "0x3b": "SYSTEM_SERVICE_EXCEPTION",
    "0x1a": "MEMORY_MANAGEMENT",
    "0x7e": "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED",
    "0x50": "PAGE_FAULT_IN_NONPAGED_AREA",
    "0x139": "KERNEL_SECURITY_CHECK_FAILURE",
    "0xc2": "BAD_POOL_CALLER",
    "0xef": "CRITICAL_PROCESS_DIED",
    "0xfc": "ATTEMPTED_EXECUTE_OF_NOEXECUTE_MEMORY",
    "0xa": "IRQL_NOT_LESS_OR_EQUAL",
    "0x44": "MULTIPLE_IRP_COMPLETE_REQUESTS",
    "0x19": "BAD_POOL_HEADER",
    "0x24": "NTFS_FILE_SYSTEM",
    "0x7b": "INACCESSIBLE_BOOT_DEVICE",
    "0x1000007e": "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED_M",
}

_BUGCHECK_RE = re.compile(r"bugcheck was:\s*(0x[0-9A-Fa-f]+)\s*\(([^)]*)\)", re.I)
_DUMP_RE = re.compile(r"A dump was saved in:\s*([^\s.]+\.dmp)", re.I)


def parse_bugcheck_message(msg: str) -> dict[str, Any]:
    """Extract bugcheck code, params and dump path from a WER BugCheck message.

    Example message:
        "The computer has rebooted from a bugcheck. The bugcheck was:
         0x000000D1 (0x0, 0x2, 0x8, 0xf7c0). A dump was saved in: ...\\x.dmp."
    """
    m = _BUGCHECK_RE.search(msg or "")
    if not m:
        return {}
    code_raw = m.group(1)
    code = code_raw.lower()
    # Normalise to the short hex form (0xd1) for the name lookup, since codes
    # arrive zero-padded (0x000000d1) but the table keys are short.
    try:
        name = BUGCHECK_NAMES.get(f"0x{int(code_raw, 16):x}", "UNKNOWN")
    except ValueError:
        name = "UNKNOWN"
    params = [p.strip() for p in m.group(2).split(",") if p.strip()]
    dump = _DUMP_RE.search(msg or "")
    return {
        "code": code,
        "name": name,
        "params": params,
        "dump": dump.group(1) if dump else None,
    }


def parse_app_crash(msg: str) -> dict[str, Any]:
    """Extract faulting app/module/exception from an Application Error (1000) message."""
    msg = msg or ""

    def grab(label: str) -> str | None:
        mm = re.search(label + r":\s*([^,]+)", msg, re.I)
        return mm.group(1).strip() if mm else None

    exc = re.search(r"Exception code:\s*(0x[0-9A-Fa-f]+)", msg, re.I)
    return {
        "faulting_application": grab("Faulting application name"),
        "faulting_module": grab("Faulting module name"),
        "exception_code": exc.group(1).lower() if exc else None,
    }


async def get_bugcheck_events(since_hours: int = 168, top: int = 20) -> dict[str, Any]:
    """Recent blue-screen (BugCheck) events from the System log."""
    script = f"""
$ErrorActionPreference='SilentlyContinue'
$ev = Get-WinEvent -FilterHashtable @{{LogName='System'; Id=1001; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'}} -MaxEvents 200 |
  Where-Object {{ $_.TimeCreated -gt (Get-Date).AddHours(-{int(since_hours)}) }} |
  Select-Object -First {int(top)} @{{n='TimeCreated';e={{$_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:sszzz')}}}}, @{{n='Message';e={{$_.Message}}}}
if ($ev) {{ $ev | ConvertTo-Json -Compress -Depth 3 }} else {{ '[]' }}
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    out = []
    for item in as_list(parse_json(r.stdout)):
        parsed = parse_bugcheck_message(item.get("Message", ""))
        out.append({"time": item.get("TimeCreated"), **parsed})
    return {"count": len(out), "bugchecks": out}


async def get_app_crashes(since_hours: int = 168, top: int = 20) -> dict[str, Any]:
    """Recent application-crash events (faulting app/module) from the Application log."""
    script = f"""
$ErrorActionPreference='SilentlyContinue'
$ev = Get-WinEvent -FilterHashtable @{{LogName='Application'; Id=1000; ProviderName='Application Error'}} -MaxEvents 200 |
  Where-Object {{ $_.TimeCreated -gt (Get-Date).AddHours(-{int(since_hours)}) }} |
  Select-Object -First {int(top)} @{{n='TimeCreated';e={{$_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:sszzz')}}}}, @{{n='Message';e={{$_.Message}}}}
if ($ev) {{ $ev | ConvertTo-Json -Compress -Depth 3 }} else {{ '[]' }}
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    out = []
    for item in as_list(parse_json(r.stdout)):
        parsed = parse_app_crash(item.get("Message", ""))
        out.append({"time": item.get("TimeCreated"), **parsed})
    return {"count": len(out), "crashes": out}


async def get_error_events(since_hours: int = 24, top: int = 50,
                           levels: str = "Critical,Error") -> dict[str, Any]:
    """Critical/Error events across System and Application logs."""
    level_map = {"Critical": 1, "Error": 2, "Warning": 3}
    nums = [str(level_map[p.strip()]) for p in levels.split(",") if p.strip() in level_map]
    nums = nums or ["1", "2"]
    level_filter = ",".join(nums)
    script = f"""
$ErrorActionPreference='SilentlyContinue'
$ev = Get-WinEvent -FilterHashtable @{{LogName='System','Application'; Level={level_filter}; StartTime=(Get-Date).AddHours(-{int(since_hours)})}} |
  Select-Object -First {int(top)} @{{n='TimeCreated';e={{$_.TimeCreated.ToString('yyyy-MM-ddTHH:mm:sszzz')}}}}, Id, ProviderName, LevelDisplayName, LogName, @{{n='Message';e={{$m=$_.Message -replace '\\r?\\n',' '; if($m.Length -gt 500){{$m.Substring(0,500)}}else{{$m}}}}}}
if ($ev) {{ $ev | ConvertTo-Json -Compress -Depth 3 }} else {{ '[]' }}
"""
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    events = as_list(parse_json(r.stdout))
    return {"count": len(events), "events": events}


def register(mcp) -> None:
    mcp.add_tool(get_bugcheck_events, name="get_bugcheck_events",
                 description="List recent blue-screen (BugCheck) events from the System log, "
                             "with the bugcheck code/name, parameters and dump path. "
                             "Params: since_hours (default 168=7d), top (default 20).")
    mcp.add_tool(get_app_crashes, name="get_app_crashes",
                 description="List recent application crashes (Application Error 1000) with the "
                             "faulting application and faulting module. Params: since_hours, top.")
    mcp.add_tool(get_error_events, name="get_error_events",
                 description="List recent Critical/Error events from System and Application logs. "
                             "Params: since_hours (default 24), top (default 50), "
                             "levels (default 'Critical,Error').")
