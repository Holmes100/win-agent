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
IMAGE_PREFIX = "win-agent"  # win-agent.exe, win-agent-win7.exe, win-agent-win7-<hash>.exe
GRACE_SECONDS = 5


def _is_agent_image(name: str) -> bool:
    return name.startswith(IMAGE_PREFIX)

# Release manifest: one JSON describing every published build of the same
# code version. Win7 needs its own PyInstaller build (python >=3.12 cannot
# even start on Win7), so the updater picks the right artifact per OS.
UPDATE_MANIFEST_URL = "https://winmcp.luqinyu.com/pub/win-agent/manifest.json"


def pick_update_artifact(manifest_url: str = UPDATE_MANIFEST_URL,
                         fetch_json: Any = None) -> dict[str, Any]:
    """Pick this machine's build from the release manifest.

    Returns {"url", "sha256", "version", "channel"} or {"error": ...}.
    The OS check runs on the *updating* machine, so one manifest serves
    the whole fleet: Win7 machines select the "win7" channel (python
    3.11 build), everything newer selects "win".
    """
    import json as _json
    import urllib.request

    if fetch_json is None:
        def fetch_json(u: str) -> dict[str, Any]:
            # proxies disabled: fleet machines reach the relay directly
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(u, timeout=60) as resp:
                return _json.loads(resp.read().decode("utf-8"))

    m = fetch_json(manifest_url)
    win7 = False
    if sys.platform == "win32":
        ver = sys.getwindowsversion()
        win7 = (ver.major, ver.minor) == (6, 1)
    key = "win7" if win7 else "win"
    url = (m.get("urls") or {}).get(key)
    if not url:
        return {"error": f"manifest has no build for channel '{key}'"}
    return {"url": url, "sha256": (m.get("sha256") or {}).get(key),
            "version": m.get("version"), "channel": key}


def stop_all_others(protect: Optional[set] = None) -> list[int]:
    """Terminate every win-agent process except the protected pids.

    ``stop`` subcommand entry: kills onefile parent+child pairs, orphans and
    other instances — everything matching the image name. Access-denied
    stragglers (elevated) are skipped with a note in the returned report.
    """
    import psutil

    protect = protect or set()
    killed: list[int] = []
    denied: list[int] = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = proc.info["pid"]
            name = (proc.info["name"] or "").lower()
            if pid in protect or not _is_agent_image(name):
                continue
            proc.terminate()
            killed.append(pid)
        except psutil.AccessDenied:
            denied.append(proc.info["pid"])
        except psutil.Error:
            continue
    for pid in denied:
        try:
            psutil.Process(pid).kill()
            killed.append(pid)
        except psutil.Error:
            continue
    return killed


def self_update(url: str, sha256_hex: Optional[str] = None,
                fetch: Optional[Any] = None) -> dict[str, Any]:
    """Download a new exe from ``url``, swap it with the running one and
    relaunch. The old image is renamed aside (never deleted), so a rollback
    is always one rename away.

    ``fetch(url, dest)`` is injectable for tests; the default uses urllib
    with proxies disabled (fleet machines talk to the relay directly).
    """
    import subprocess
    import urllib.request

    if not getattr(sys, "frozen", False):
        return {"error": "self-update requires the frozen exe (frozen builds only)"}
    exe = sys.executable
    dest_new = exe + ".update"

    def default_fetch(u: str, dest: str) -> None:
        # proxies disabled: fleet machines reach the relay directly, and a
        # system proxy (Clash et al) only ever breaks this hop
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(u, timeout=1800) as resp, open(dest, "wb") as out:
            while True:
                blk = resp.read(1 << 20)
                if not blk:
                    break
                out.write(blk)

    fetch = fetch or default_fetch
    fetch(url, dest_new)
    size = os.path.getsize(dest_new)
    if size < 1_000_000:
        os.remove(dest_new)
        return {"error": "downloaded file too small", "bytes": size}
    digest = _sha256_file(dest_new)
    if sha256_hex and digest != sha256_hex.strip().lower():
        os.remove(dest_new)
        return {"error": "sha256 mismatch", "expected": sha256_hex, "got": digest}

    # stop every OTHER instance (they hold image locks on the exe)
    stop_all_others(protect={os.getpid()})
    time.sleep(1)

    # rename-away swap: renaming a running image is legal on Windows, which
    # is exactly why we never overwrite in place
    bak = exe + ".bak"
    if os.path.exists(bak):
        os.remove(bak)
    os.rename(exe, bak)
    os.replace(dest_new, exe)

    # relaunch detached (the new instance acquires the singleton mutex itself)
    subprocess.Popen([exe], cwd=os.path.dirname(exe),
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    return {"ok": True, "bytes": size, "sha256": digest,
            "backup": bak, "relaunched": True}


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
        if not _is_agent_image(name):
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
