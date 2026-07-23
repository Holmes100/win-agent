"""Integration: tool functions exercised end-to-end against the DemoBackend.

These verify the wiring (script string -> backend -> JSON parse -> structured
result) without needing Windows or the MCP SDK.
"""

import asyncio

from win_agent.tools.events import get_bugcheck_events
from win_agent.tools.minidump_tool import list_minidumps
from win_agent.tools.performance import get_top_processes
from win_agent.tools.services import get_services
from win_agent.tools.system_info import get_system_info


def test_system_info(demo_backend):
    r = asyncio.run(get_system_info())
    assert r["hostname"] == "DESKTOP-ABC123"
    assert "build 22631" in r["os"]
    assert r["ram_gb"] == 32.0


def test_bugcheck_events(demo_backend):
    r = asyncio.run(get_bugcheck_events(since_hours=99999, top=5))
    assert r["count"] == 2
    first = r["bugchecks"][0]
    assert first["code"] == "0x000000d1"
    assert first["name"] == "DRIVER_IRQL_NOT_LESS_OR_EQUAL"
    assert len(first["params"]) == 4


def test_services(demo_backend):
    r = asyncio.run(get_services())
    assert r["count"] == 3
    names = [s["Name"] for s in r["services"]]
    assert "Spooler" in names
    # No 'Auto+Stopped' in the canned set -> suspicious empty.
    assert r["suspicious"] == []


def test_list_minidumps(demo_backend):
    r = asyncio.run(list_minidumps())
    assert r["count"] == 1
    assert r["dumps"][0]["Path"].endswith(".dmp")


def test_top_processes_real(demo_backend):
    # psutil runs for real even in demo mode; just assert shape.
    r = asyncio.run(get_top_processes(n=5))
    assert "top_cpu" in r and "top_memory" in r
    assert isinstance(r["top_cpu"], list)
