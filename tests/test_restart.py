"""Tests for restart / port-handling logic. Pure logic — no Windows / mcp required."""

from win_agent import server as _server
from win_agent.server import _is_own_pid


def _owner(pid, name, cmdline=""):
    return (pid, name, cmdline)


# --- kill decision: which listening processes are a previous win-agent? ---

def test_frozen_exe_is_ours():
    assert _is_own_pid(_owner(1234, "win-agent.exe", "C:\\dist\\win-agent.exe"))


def test_python_running_module_is_ours():
    assert _is_own_pid(_owner(1234, "python.exe", "C:\\py\\python.exe -m win_agent --port 8765"))


def test_pythonw_running_package_is_ours():
    assert _is_own_pid(_owner(1234, "pythonw.exe", "win_agent/__main__.py"))


def test_python_without_win_agent_is_foreign():
    assert not _is_own_pid(_owner(1234, "python.exe", "C:\\app\\other_server --port 8765"))


def test_unrelated_app_is_foreign():
    assert not _is_own_pid(_owner(1234, "chrome.exe", "..."))
    assert not _is_own_pid(_owner(1234, "baidupinyin.exe", "...--autorun"))


def test_none_and_empty_is_foreign():
    assert not _is_own_pid(None)
    assert not _is_own_pid(_owner(0, "", ""))


def test_name_match_is_case_insensitive():
    assert _is_own_pid(_owner(1, "WIN-AGENT.EXE", ""))
    assert _is_own_pid(_owner(1, "PythonW.EXE", "-m win_agent"))


# --- port fallback: when the default port is taken by a foreign app ---

def test_find_free_port_skips_busy(monkeypatch):
    busy = {8765, 8766, 8767}
    monkeypatch.setattr(_server, "_port_in_use", lambda p: p in busy)
    assert _server._find_free_port(8765) == 8768


def test_find_free_port_starts_at_next(monkeypatch):
    monkeypatch.setattr(_server, "_port_in_use", lambda p: p == 8765)
    assert _server._find_free_port(8765) == 8766


def test_find_free_port_none_when_all_busy(monkeypatch):
    monkeypatch.setattr(_server, "_port_in_use", lambda p: True)
    assert _server._find_free_port(8765, count=5) is None
