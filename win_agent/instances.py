"""Single-instance arbitration + previous-instance cleanup.

The kill-previous-instances approach (v1) had a fatal flaw: when two instances
started together (autostart + manual), each terminated the other — mutual
assured destruction, the tunnel flapped forever (2026-12-26 HP incident).

v2: a named mutex arbitrates. The first instance to create
``Local\\win-agent-singleton-mutex`` wins and holds it for its lifetime (the
OS releases it on any exit, even a hard kill). Later starters see
ERROR_ALREADY_EXISTS and exit WITHOUT killing anyone. After winning, any
leftover straggler processes (old copies predating the mutex, hung orphans)
are still cleaned up by terminate_previous().
"""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Any, Optional

MUTEX_NAME = "Local\\win-agent-singleton-mutex"
MATCH_NAMES = {"win-agent.exe"}
GRACE_SECONDS = 5


def acquire_singleton(k32: Optional[Any] = None) -> Optional[Any]:
    """Create the single-instance mutex.

    Returns the handle to keep alive for the process lifetime (the OS releases
    it automatically on exit), or None when another instance already holds it
    — the caller should exit without touching anything.
    """
    if k32 is None:
        if not hasattr(ctypes, "windll"):
            return object()  # non-Windows (dev): pretend we acquired
        k32 = ctypes.windll.kernel32
    handle = k32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return None
    if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        k32.CloseHandle(handle)
        return None
    return handle


def find_previous(
    procs: list[dict[str, Any]], me_pid: int, exe_path: Optional[str]
) -> list[tuple[int, str, str]]:
    """[(pid, name, exe)] of stragglers to kill: our image name, not us, and —
    when we can read their image path — the same path as ours (a different
    install elsewhere on disk is somebody else's business). Only meaningful
    AFTER winning the mutex."""
    out: list[tuple[int, str, str]] = []
    mine = (exe_path or "").lower()
    for p in procs:
        pid = p.get("pid")
        if pid is None or pid == me_pid:
            continue
        name = (p.get("name") or "").lower()
        if name not in MATCH_NAMES:
            continue
        exe = (p.get("exe") or "").lower()
        if exe and mine and exe != mine:
            continue
        out.append((int(pid), name, exe))
    return out


def terminate_previous(
    procs_iter: Optional[Any] = None,
    me_pid: Optional[int] = None,
    exe_path: Optional[str] = None,
) -> list[int]:
    """Terminate leftover stragglers (call ONLY after winning the mutex);
    returns the pids killed, [] when none. No-op when running from source
    (python.exe cannot be matched safely)."""
    frozen = getattr(sys, "frozen", False) or me_pid is not None
    if not frozen:
        return []
    try:
        import psutil
    except ImportError:
        return []
    me = me_pid if me_pid is not None else os.getpid()
    exe = exe_path if exe_path is not None else sys.executable
    it = procs_iter if procs_iter is not None else psutil.process_iter(
        ["pid", "name", "exe"])
    procs = []
    for p in it:
        procs.append(p.info if isinstance(p, psutil.Process) else p)
    victims = find_previous(procs, me, exe)
    killed: list[int] = []
    for pid, _name, _exe in victims:
        try:
            proc = psutil.Process(pid)
            proc.terminate()
            proc.wait(timeout=GRACE_SECONDS)
            killed.append(pid)
        except psutil.Error:
            continue  # elevated straggler or already gone
    return killed
