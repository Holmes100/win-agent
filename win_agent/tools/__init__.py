"""Tool registration: wire every tool module onto the MCP server."""

from __future__ import annotations

from . import (
    command,
    events,
    files,
    fixes,
    minidump_tool,
    network,
    network_repair,
    performance,
    restore,
    services,
    startup,
    storage,
    system_info,
    wupdate,
)
from . import _state

_MODULES = [
    system_info,
    events,
    minidump_tool,
    performance,
    network,
    network_repair,
    services,
    startup,
    fixes,
    restore,
    storage,
    wupdate,
    files,
    command,
]


def register_all(mcp, audit=None) -> None:
    """Register every tool onto ``mcp``. If ``audit`` is given, write actions log to it."""
    _state.set_audit(audit)
    for mod in _MODULES:
        mod.register(mcp)
