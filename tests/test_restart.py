"""Tests for the restart kill-decision: which listening processes are safe to treat as
a previous win-agent and stop. Pure logic — no Windows / mcp required."""

from win_agent.server import _is_own_pid


def _owner(pid, name, cmdline=""):
    return (pid, name, cmdline)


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
    assert not _is_own_pid(_owner(1234, "Code.exe", ""))


def test_none_and_empty_is_foreign():
    assert not _is_own_pid(None)
    assert not _is_own_pid(_owner(0, "", ""))


def test_name_match_is_case_insensitive():
    assert _is_own_pid(_owner(1, "WIN-AGENT.EXE", ""))
    assert _is_own_pid(_owner(1, "PythonW.EXE", "-m win_agent"))
