"""Command execution layer.

Everything that touches the OS goes through :func:`run_command`. The actual
"how do I run a shell command" is pluggable via :func:`set_backend`, so the
tool logic can be unit-tested on non-Windows machines by feeding canned
:class:`CommandResult` objects, and the server can run a :class:`DemoBackend`
for local smoke-testing.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from typing import Callable, Optional

IS_WINDOWS = sys.platform == "win32"
_IS_WIN7 = False
if IS_WINDOWS:
    _v = sys.getwindowsversion()
    _IS_WIN7 = (_v.major, _v.minor) == (6, 1)

# A backend turns (command, shell, timeout) into a CommandResult. It is the
# only seam between the tools and the real subprocess layer.
Backend = Callable[[str, str, float], "CommandResult"]

_backend: Optional[Backend] = None


def set_backend(fn: Optional[Backend]) -> None:
    """Install a backend (None restores the real subprocess backend)."""
    global _backend
    _backend = fn


def get_backend() -> Optional[Backend]:
    return _backend


@dataclass
class CommandResult:
    command: str
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


# PS 2.0 polyfill: defines ConvertTo-Json / ConvertFrom-Json and a
# Get-CimInstance shim (via Get-WmiObject) for Win7 boxes running the stock
# PowerShell 2.0. Injected once per invocation, zero cost on PS 3.0+ (the if
# guards skip everything when the real cmdlets exist).
_PS2_POLYFILL = r"""
# sshd/SSH sessions have no real console: PS2 formats output at the default
# 80-column width and inserts hard newlines mid-string, shredding long JSON
# lines. Widen the buffer first, and emit arrays one record per line (a
# newline between elements is legal JSON whitespace, so parsing still works).
try { $Host.UI.RawUI.BufferSize = New-Object System.Management.Automation.Host.Size(4096, 9999) } catch {}
if (-not (Get-Command ConvertTo-Json -ErrorAction SilentlyContinue)) {
    # Hand-rolled JSON writer for PS 2.0. JavaScriptSerializer is unusable
    # here: PS2 wraps every value in a PSObject and the serializer walks the
    # whole .NET graph (circular refs on PSParameterizedProperty). This
    # writer unwraps BaseObject first and only ever reads user properties.
    function global:_JsonEsc($s) {
        $s = ([string]$s).Replace('\', '\\').Replace('"', '\"')
        $sb = New-Object System.Text.StringBuilder
        foreach ($ch in $s.ToCharArray()) {
            $c = [int]$ch
            if ($c -lt 32) {
                if ($c -eq 10) { [void]$sb.Append('\n') }
                elseif ($c -eq 13) { [void]$sb.Append('\r') }
                elseif ($c -eq 9) { [void]$sb.Append('\t') }
                else { [void]$sb.Append(('\u{0:x4}' -f $c)) }
            } else { [void]$sb.Append($ch) }
        }
        return '"' + $sb.ToString() + '"'
    }
    function global:_JsonVal($v) {
        if ($null -eq $v) { return 'null' }
        if ($v -is [System.DateTime]) { return _JsonEsc ($v.ToString('yyyy-MM-ddTHH:mm:sszzz')) }
        if ($v -is [bool]) { if ($v) { return 'true' } else { return 'false' } }
        if ($v -is [int] -or $v -is [long] -or $v -is [double] -or $v -is [decimal] -or $v -is [single]) { return [string]$v }
        if ($v -is [enum]) { return _JsonEsc $v.ToString() }
        if ($v -is [string]) { return _JsonEsc $v }
        # strip the PSObject wrapper (PS2 wraps everything) — but keep
        # adapted PSCustomObject-backed objects intact: their BaseObject is
        # an EMPTY internal PSCustomObject while the wrapper's own
        # PSObject.Properties holds the selected NoteProperties.
        $b = $v.PSObject.BaseObject
        if ($null -ne $b -and -not ($b -is [System.Management.Automation.PSCustomObject]) -and "$b" -ne "$v") { return _JsonVal $b }
        if ($v -is [System.Collections.IDictionary]) {
            $parts = @()
            foreach ($k in $v.Keys) { $parts += (_JsonEsc ([string]$k)) + ':' + (_JsonVal $v[$k]) }
            return '{' + [string]::Join(',', $parts) + '}'
        }
        if ($v -is [System.Collections.IEnumerable]) {
            $parts = @()
            foreach ($e in $v) { $parts += (_JsonVal $e) }
            return '[' + [string]::Join(',', $parts) + ']'
        }
        $parts = @()
        foreach ($p in $v.PSObject.Properties) {
            if ($p -is [System.Management.Automation.PSParameterizedProperty]) { continue }
            $parts += (_JsonEsc ([string]$p.Name)) + ':' + (_JsonVal $p.Value)
        }
        return '{' + [string]::Join(',', $parts) + '}'
    }
    function global:ConvertTo-Json {
        param([Parameter(ValueFromPipeline=$true)]$InputObject, [int]$Depth = 10, [switch]$Compress)
        begin { $items = @() }
        process { $items += ,(_JsonVal $InputObject) }
        end {
            if ($items.Count -eq 1) { $items[0] } else { '[' + [string]::Join(",`n", $items) + ']' }
        }
    }
    Add-Type -AssemblyName System.Web.Extensions 2>$null
    function global:ConvertFrom-Json {
        param([Parameter(ValueFromPipeline=$true, Mandatory=$true)][string]$InputObject)
        $ser = New-Object System.Web.Script.Serialization.JavaScriptSerializer
        $ser.MaxJsonLength = [int]::MaxValue
        $ser.DeserializeObject($InputObject)
    }
}
if (-not (Get-Command Get-CimInstance -ErrorAction SilentlyContinue)) {
    function global:Get-CimInstance {
        param([Parameter(Position=0)][string]$ClassName, [string]$Filter)
        if ($Filter) { Get-WmiObject -Class $ClassName -Filter $Filter }
        else { Get-WmiObject -Class $ClassName }
    }
}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
""".strip()


def _build_argv(command: str, shell: str) -> list[str]:
    if shell == "powershell":
        exe = "powershell.exe" if IS_WINDOWS else "pwsh"
        utf8 = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8"
        if _IS_WIN7:
            # Win7 / PS 2.0: inject polyfill for missing cmdlets + UTF-8
            wrapped = _PS2_POLYFILL + "; " + command
        else:
            # Win8/10/11: native PowerShell, just force UTF-8 console
            wrapped = utf8 + "; " + command
        return [exe, "-NoProfile", "-NonInteractive", "-Command", wrapped]
    if shell == "cmd":
        return ["cmd.exe", "/C", command]
    # treat anything else as a posix shell (useful on the dev box)
    return ["sh", "-c", command]


def _real_run(command: str, shell: str, timeout: float) -> CommandResult:
    import subprocess
    import sys

    argv = _build_argv(command, shell)
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8-sig",  # PS2 emits a UTF-8 BOM on stdout; strip it
            errors="replace",
            timeout=timeout,
            env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
        )
        return CommandResult(
            command=" ".join(argv),
            returncode=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
        )
    except subprocess.TimeoutExpired as e:
        return CommandResult(
            command=" ".join(argv),
            returncode=-1,
            stdout=(e.stdout or "") if isinstance(e.stdout, str) else "",
            stderr=f"TIMEOUT after {timeout}s\n" + ((e.stderr or "") if isinstance(e.stderr, str) else ""),
        )
    except FileNotFoundError as e:
        return CommandResult(
            command=" ".join(argv),
            returncode=-1,
            stdout="",
            stderr=f"command not found: {e}",
        )


async def run_command(
    command: str, shell: str = "powershell", timeout: float = 120.0
) -> CommandResult:
    """Run a command and return its result.

    Honors an injected backend (tests / demo); otherwise runs the real
    subprocess in a worker thread so we never block the event loop.
    """
    backend = _backend if _backend is not None else _real_run
    return await asyncio.to_thread(backend, command, shell, timeout)


async def run_ps(script: str, timeout: float = 120.0) -> CommandResult:
    """Convenience: run a PowerShell script."""
    return await run_command(script, shell="powershell", timeout=timeout)


class DemoBackend:
    """Returns canned, plausible outputs for a few scripts.

    Lets the server run end-to-end on a non-Windows dev box so the MCP wiring,
    auth middleware and UI can be exercised without a real PC. Not for
    production. Cross-platform tools (psutil) are NOT mocked — they return real
    data about the dev machine.
    """

    def __init__(self) -> None:
        sysinfo = '{"hostname":"DESKTOP-ABC123","os":"Microsoft Windows 11 Pro (build 22631)","version":"10.0.22631","last_boot":"2026-07-23T08:12:00","uptime_hours":16.4,"manufacturer":"Dell Inc.","model":"XPS 15 9520","cpu":"12th Gen Intel(R) Core(TM) i7-12700H","ram_gb":32.0,"free_ram_gb":8.1}'
        bugcheck = (
            '[{"TimeCreated":"2026-07-22T21:44:10","Message":"The computer has rebooted from a '
            'bugcheck. The bugcheck was: 0x000000D1 (0x0000000000000000, 0x0000000000000002, '
            '0x0000000000000008, 0x000000000000f7c0). A dump was saved in: '
            'C:\\\\Windows\\\\Minidump\\\\072226-12345-01.dmp."},'
            '{"TimeCreated":"2026-07-20T10:02:55","Message":"The computer has rebooted from a '
            'bugcheck. The bugcheck was: 0x0000009f (0x0000000000000003, 0x0000000000000000, '
            '0x0000000000000000, 0x0000000000000000)."}]'
        )
        services = (
            '[{"Name":"Spooler","DisplayName":"Print Spooler","State":"Running","StartMode":"Auto"},'
            '{"Name":"wuauserv","DisplayName":"Windows Update","State":"Stopped","StartMode":"Manual"},'
            '{"Name":"bthserv","DisplayName":"Bluetooth Support Service","State":"Stopped","StartMode":"Manual"}]'
        )
        disks = '[{"DeviceId":"0","FriendlyName":"Samsung SSD 980","MediaType":"SSD","HealthStatus":"Healthy","OperationalStatus":"OK","SizeGB":953.9}]'
        dumps = '[{"Path":"C:\\\\Windows\\\\Minidump\\\\072226-12345-01.dmp","SizeKB":4096,"LastWrite":"2026-07-22T21:44:12"}]'
        self._canned: list[tuple[str, CommandResult]] = [
            ("Win32_OperatingSystem", CommandResult("ps", 0, sysinfo, "")),
            ("Microsoft-Windows-WER-SystemErrorReporting", CommandResult("ps", 0, bugcheck, "")),
            ("Win32_Service", CommandResult("ps", 0, services, "")),
            ("Get-PhysicalDisk", CommandResult("ps", 0, disks, "")),
            ("Minidump", CommandResult("ps", 0, dumps, "")),
        ]

    def __call__(self, command: str, shell: str, timeout: float) -> CommandResult:
        for needle, result in self._canned:
            if needle in command:
                return CommandResult(command=result.command, returncode=result.returncode,
                                     stdout=result.stdout, stderr=result.stderr)
        # Default: empty success so uncanned reads degrade gracefully.
        return CommandResult(command="demo", returncode=0, stdout="", stderr="")
