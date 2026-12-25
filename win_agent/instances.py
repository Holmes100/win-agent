"""Kill previous win-agent processes at startup.

Port takeover only reclaims the listener port. Copies left behind by earlier
restarts on OTHER ports — or hung with dead tunnels — keep running forever and
answer relay traffic in rotation: on 2026-12-25 three instances on ports
8765/8766/8767 answered desktop-a3shdel's requests in turns, so every second
tool call landed on a stale build. The fix: every startup clears the deck
first — terminate every matching process except ourselves.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

MATCH_NAMES = {"win-agent.exe"}
GRACE_SECONDS = 5


def find_previous(
    procs: list[dict[str, Any]], me_pid: int, exe_path: Optional[str]
) -> list[tuple[int, str, str]]:
    """[(pid, name, exe)] to kill: our image name, not us, and — when we can
    read their image path — the same path as ours (a different install of
    win-agent.exe elsewhere on disk is somebody else's business)."""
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
    """Terminate previous instances; returns the pids killed, [] when none.

    No-op when running from source (python.exe cannot be matched safely — the
    guard keeps dev runs from killing unrelated interpreters). Injection hooks
    (procs_iter / me_pid / exe_path) exist for tests.
    """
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
            continue  # elevated straggler or already gone; port takeover still applies
    return killed
