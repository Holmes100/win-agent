"""Network connectivity tooling."""

from __future__ import annotations

from typing import Any

from ..powershell import run_ps
from ._common import parse_json, quote


async def test_connectivity(host: str, port: int = 0) -> dict[str, Any]:
    """Ping and (optionally) TCP-port-test a host.

    ``port=0`` does an ICMP ping only; ``port>0`` adds a TCP connect test.
    """
    host_q = quote(host)
    if port and int(port) > 0:
        port_arg = f"-Port {int(port)}"
        remote_port = int(port)
    else:
        port_arg = ""
        remote_port = None
    script = f"""
$ErrorActionPreference='SilentlyContinue'
$r = Test-NetConnection -ComputerName {host_q} {port_arg} -InformationLevel Detailed
[PSCustomObject]@{{
  ComputerName      = $r.ComputerName
  RemoteAddress     = if ($r.RemoteAddress) {{ $r.RemoteAddress.ToString() }} else {{ $null }}
  RemotePort        = {remote_port if remote_port is not None else '$null'}
  PingSucceeded     = $r.PingSucceeded
  PingReplyDetails  = if ($r.PingReplyDetails.IPAddress) {{ $r.PingReplyDetails.IPAddress.ToString() }} else {{ $null }}
  TcpTestSucceeded  = $r.TcpTestSucceeded
}} | ConvertTo-Json -Compress
"""
    r = await run_ps(script)
    if not r.ok:
        return {"host": host, "port": remote_port,
                "error": (r.stderr or r.stdout).strip() or "command failed"}
    data = parse_json(r.stdout)
    return data if isinstance(data, dict) else {"raw": r.stdout}


async def check_dns(name: str, server: str = "") -> dict[str, Any]:
    """Resolve a DNS name (optionally via a specific server)."""
    server_arg = f"-Server {quote(server)}" if server else ""
    script = f"""
$ErrorActionPreference='SilentlyContinue'
$r = Resolve-DnsName -Name {quote(name)} {server_arg} -ErrorAction SilentlyContinue |
  Select-Object Name,Type,IPAddress,NameHost | ConvertTo-Json -Compress -Depth 3
if (-not $r) {{ '[]' }} else {{ $r }}
"""
    r = await run_ps(script)
    if not r.ok:
        return {"name": name, "error": (r.stderr or r.stdout).strip() or "resolution failed"}
    from ._common import as_list
    return {"name": name, "records": as_list(parse_json(r.stdout))}


def register(mcp) -> None:
    mcp.add_tool(test_connectivity, name="test_connectivity",
                 description="Ping a host and optionally test a TCP port (Test-NetConnection). "
                             "Params: host, port (0 = ping only).")
    mcp.add_tool(check_dns, name="check_dns",
                 description="Resolve a DNS name to IPs (Resolve-DnsName). "
                             "Params: name, optional server.")
