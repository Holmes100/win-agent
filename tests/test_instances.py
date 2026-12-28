"""Tests for previous-instance cleanup (instances.py)."""

import win_agent.instances as instances


def test_find_previous_matches_same_image():
    procs = [
        {"pid": 100, "name": "win-agent.exe", "exe": r"C:\x\win-agent.exe"},
        {"pid": 101, "name": "win-agent.exe", "exe": r"C:\x\win-agent.exe"},
        {"pid": 102, "name": "explorer.exe", "exe": r"C:\Windows\explorer.exe"},
    ]
    out = instances.find_previous(procs, me_pid=101, exe_path=r"C:\x\win-agent.exe")
    assert out == [(100, "win-agent.exe", r"c:\x\win-agent.exe")]


def test_find_previous_skips_other_install():
    procs = [
        {"pid": 200, "name": "win-agent.exe", "exe": r"C:\OTHER\win-agent.exe"},
    ]
    assert instances.find_previous(procs, me_pid=1, exe_path=r"C:\x\win-agent.exe") == []


def test_find_previous_matches_by_name_when_exe_unreadable():
    # elevated processes may deny exe reads: fall back to name-only match
    procs = [{"pid": 300, "name": "win-agent.exe", "exe": None}]
    out = instances.find_previous(procs, me_pid=1, exe_path=r"C:\x\win-agent.exe")
    assert out == [(300, "win-agent.exe", "")]


def test_find_previous_case_insensitive_name():
    procs = [{"pid": 400, "name": "WIN-AGENT.EXE", "exe": None}]
    assert instances.find_previous(procs, me_pid=1, exe_path=None)


def test_terminate_noop_from_source(monkeypatch):
    # dev runs (python.exe) never kill anything — the guard protects
    # unrelated interpreters
    called = {"iter": False}

    def fake_iter(*a, **k):
        called["iter"] = True
        return iter([])

    import psutil
    monkeypatch.setattr(psutil, "process_iter", fake_iter)
    assert instances.terminate_previous() == []
    assert called["iter"] is False  # guard returns before touching psutil


def test_terminate_kills_victims(monkeypatch):
    import psutil

    killed = []

    class FakeProc:
        def __init__(self, pid):
            self.pid = pid

        def terminate(self):
            killed.append(self.pid)

        def wait(self, timeout=None):
            return 0

    procs = [
        {"pid": 111, "name": "win-agent.exe", "exe": r"C:\x\win-agent.exe"},
        {"pid": 222, "name": "win-agent.exe", "exe": r"C:\x\win-agent.exe"},
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda *a, **k: iter(procs))
    monkeypatch.setattr(psutil, "Process", FakeProc)
    monkeypatch.setattr(instances, "GRACE_SECONDS", 0)
    out = instances.terminate_previous(procs_iter=procs, me_pid=999,
                                       exe_path=r"C:\x\win-agent.exe")
    assert sorted(out) == [111, 222]
    assert sorted(killed) == [111, 222]


def test_terminate_survives_access_denied(monkeypatch):
    import psutil

    class AngryProc:
        def __init__(self, pid):
            self.pid = pid

        def terminate(self):
            raise psutil.AccessDenied(self.pid)

        def wait(self, timeout=None):
            return 0

    procs = [{"pid": 333, "name": "win-agent.exe", "exe": r"C:\x\win-agent.exe"}]
    monkeypatch.setattr(psutil, "process_iter", lambda *a, **k: iter(procs))
    monkeypatch.setattr(psutil, "Process", AngryProc)
    monkeypatch.setattr(instances, "GRACE_SECONDS", 0)
    assert instances.terminate_previous(procs_iter=procs, me_pid=1,
                                        exe_path=r"C:\x\win-agent.exe") == []


def test_find_previous_matches_win7_image_name():
    procs = [{"pid": 7, "name": "win-agent-win7.exe", "exe": r"C:\Users\Administrator\wa-build\dist\win-agent-win7.exe"}]
    out = instances.find_previous(procs, me_pid=1, exe_path=r"C:\Users\Administrator\wa-build\dist\win-agent-win7.exe")
    assert [pid for pid, _n, _e in out] == [7]


def test_find_previous_matches_hashed_image_name():
    procs = [{"pid": 9, "name": "win-agent-win7-196d73ac.exe", "exe": ""}]
    out = instances.find_previous(procs, me_pid=1, exe_path=None)
    assert [pid for pid, _n, _e in out] == [9]


def test_find_previous_skips_non_agent_image():
    procs = [{"pid": 11, "name": "notwin-agent.exe", "exe": ""}]
    assert instances.find_previous(procs, me_pid=1, exe_path=None) == []
