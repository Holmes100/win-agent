"""Network repair suite: inspect proxies/hosts/WiFi, then fix the stack.

Complements the read-only ``network`` module: ``test_connectivity`` /
``check_dns`` tell you *that* the network is broken; these tools find the usual
culprits (proxy leftovers, hosts hijacks, corrupted Winsock) and reset them.
"""

from __future__ import annotations

from typing import Any

from ..powershell import run_ps
from . import _state
from ._common import parse_json, quote

# Loopback targets in the hosts file — usually an ad-blocker, but also how some
# malware "hides" update/license servers.
_LOOPBACK = {"127.0.0.1", "0.0.0.0", "::1"}

_PROXY_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$k = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
$winhttp = netsh winhttp show proxy | Out-String
[PSCustomObject]@{
  proxy_enable   = [bool]$k.ProxyEnable
  proxy_server   = $k.ProxyServer
  autoconfig_url = $k.AutoConfigURL
  winhttp        = $winhttp.Trim()
} | ConvertTo-Json -Compress
"""

_WIFI_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$ifaces = netsh wlan show interfaces | Out-String
$profs  = netsh wlan show profiles | Out-String
[PSCustomObject]@{ interfaces = $ifaces.Trim(); profiles = $profs.Trim() } |
  ConvertTo-Json -Compress
"""


def summarize_hosts(text: str) -> dict[str, Any]:
    """Parse a hosts file: active entries + which hostnames are forced to loopback."""
    entries, loopback = [], []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        ip, hosts = parts[0], parts[1:]
        entries.append({"ip": ip, "hosts": hosts})
        if ip.lower() in _LOOPBACK:
            loopback.extend(hosts)
    return {"count": len(entries), "entries": entries, "loopback_redirects": loopback}


def classify_proxy(data: Any) -> dict[str, Any]:
    """Flag the classic 'why is nothing loading' proxy findings."""
    if not isinstance(data, dict):
        data = {}
    enabled = bool(data.get("proxy_enable"))
    server = (data.get("proxy_server") or "").strip()
    pac = (data.get("autoconfig_url") or "").strip()
    findings = []
    if enabled and not server:
        findings.append("proxy enabled but no ProxyServer set — browser traffic will fail")
    if pac:
        findings.append(f"PAC auto-config script set: {pac} (leftover from VPN/proxy software?)")
    return {"proxy_enabled": enabled, "proxy_server": server,
            "autoconfig_url": pac, "findings": findings}


async def get_proxy_config() -> dict[str, Any]:
    """WinINET (per-user) proxy settings + the machine-wide WinHTTP proxy."""
    r = await run_ps(_PROXY_SCRIPT)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    data = parse_json(r.stdout)
    out = classify_proxy(data)
    out["winhttp_raw"] = (data or {}).get("winhttp", "") if isinstance(data, dict) else ""
    return out


async def get_hosts_file() -> dict[str, Any]:
    """Read and parse C:\\Windows\\System32\\drivers\\etc\\hosts."""
    script = ("Get-Content 'C:\\Windows\\System32\\drivers\\etc\\hosts' "
              "-ErrorAction Stop | Out-String")
    r = await run_ps(script)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    return summarize_hosts(r.stdout)


async def get_wifi_status() -> dict[str, Any]:
    """WiFi connection state + saved profiles (raw netsh output; localized)."""
    r = await run_ps(_WIFI_SCRIPT)
    if not r.ok:
        return {"error": (r.stderr or r.stdout).strip() or "command failed"}
    data = parse_json(r.stdout)
    if not isinstance(data, dict):
        return {"error": "unexpected output"}
    out = {"interfaces": data.get("interfaces", ""), "profiles": data.get("profiles", "")}
    joined = (out["interfaces"] or "") + (out["profiles"] or "")
    if "not running" in joined.lower() or "找不到" in joined:
        out["note"] = "WLAN AutoConfig service may be stopped, or this PC has no WiFi adapter"
    return out


async def reset_winsock() -> dict[str, Any]:
    """Reset the Winsock catalog (``netsh winsock reset``). Needs elevation; reboot after."""
    cmd = "netsh winsock reset"
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="reset_winsock", command=cmd,
                         result=r.stdout[:500], error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "output": (r.stdout or r.stderr).strip()[-800:],
            "reboot_required": r.ok,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def reset_tcpip() -> dict[str, Any]:
    """Reset TCP/IP to defaults (``netsh int ip reset``). Needs elevation; reboot after."""
    cmd = "netsh int ip reset"
    r = await run_ps(cmd)
    if _state.audit:
        _state.audit.log(tool="reset_tcpip", command=cmd,
                         result=r.stdout[:500], error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "output": (r.stdout or r.stderr).strip()[-800:],
            "reboot_required": r.ok,
            "error": "" if r.ok else (r.stderr or r.stdout).strip()}


async def restart_adapter(name: str) -> dict[str, Any]:
    """Disable+re-enable a network adapter (``Restart-NetAdapter``). Needs elevation.

    Gets the interface name from ``get_wifi_status`` or
    ``Get-NetAdapter`` via run_command (e.g. 'WLAN', '以太网', 'Ethernet').
    """
    cmd = f"Restart-NetAdapter -Name {quote(name)} -Confirm:$false"
    r = await run_ps(cmd, timeout=120)
    if _state.audit:
        _state.audit.log(tool="restart_adapter", args={"name": name}, command=cmd,
                         result="", error="" if r.ok else r.stderr[:500])
    return {"ok": r.ok, "error": "" if r.ok else (r.stderr or r.stdout).strip()}


def register(mcp) -> None:
    mcp.add_tool(get_proxy_config, name="get_proxy_config",
                 description="Inspect WinINET (per-user) and WinHTTP (machine) proxy settings; "
                             "flags enabled-but-broken proxies and leftover PAC scripts — a "
                             "classic cause of 'no app can reach the internet'.")
    mcp.add_tool(get_hosts_file, name="get_hosts_file",
                 description="Read and parse the hosts file: active entries plus hostnames "
                             "forced to loopback (ad-blockers, or malware hiding servers).")
    mcp.add_tool(get_wifi_status, name="get_wifi_status",
                 description="WiFi connection state and saved profiles (netsh, raw localized "
                             "output). Use for 'WiFi won't connect' diagnosis.")
    mcp.add_tool(reset_winsock, name="reset_winsock",
                 description="Reset the Winsock catalog (fixes corrupted LSPs after malware or "
                             "uninstallers). Needs elevation + reboot. Audited.")
    mcp.add_tool(reset_tcpip, name="reset_tcpip",
                 description="Reset the TCP/IP stack to defaults (last resort for stubborn "
                             "'connected but no internet'). Needs elevation + reboot. Audited.")
    mcp.add_tool(restart_adapter, name="restart_adapter",
                 description="Disable + re-enable a network adapter by name (e.g. 'WLAN'). "
                             "Needs elevation. Audited.")
