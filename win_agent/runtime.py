"""Headless self-identification.

A headless instance (started via SSH/``--no-tray`` or as a service) has no tray
and its stdout may be lost, so on startup we write a small runtime-state file
holding the URL/token/pid/etc. ``win-agent info`` reads it back — recovering the
connection details without the tray.
"""

from __future__ import annotations

import datetime
import json
import os
import sys

RUNTIME_PATH = os.path.join(os.path.expanduser("~"), ".win-agent", "runtime.json")


def write_runtime(*, pid: int, host: str, port: int, url: str, token: str,
                  log_path: str, tray: bool, relay_url: str = "",
                  relay_client_token: str = "", pc_hostname: str = "") -> None:
    try:
        os.makedirs(os.path.dirname(RUNTIME_PATH), exist_ok=True)
        data = {
            "pid": pid,
            "host": host,
            "port": port,
            "url": url,
            "token": token,
            "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "log_path": log_path,
            "tray": tray,
            "platform": sys.platform,
        }
        if relay_url:
            data["relay_url"] = relay_url
        if relay_client_token:
            data["relay_client_token"] = relay_client_token
        if pc_hostname:
            data["pc_hostname"] = pc_hostname
        with open(RUNTIME_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def read_runtime() -> dict | None:
    try:
        with open(RUNTIME_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def update_relay_token(relay_client_token: str) -> None:
    """Persist the relay-issued client token into the existing runtime state
    (merge, don't clobber the rest — this runs while the server is live)."""
    r = read_runtime() or {}
    if not r:
        return
    r["relay_client_token"] = relay_client_token
    try:
        with open(RUNTIME_PATH, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def update_token(token: str) -> None:
    """Persist a rotated access token into the existing runtime state (merge —
    runs while the server is live; old configs die, new ones use this)."""
    r = read_runtime()
    if r is None:
        return
    r["token"] = token
    try:
        with open(RUNTIME_PATH, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def update_host_code(code: str, relay_url: str = "",
                     pc_hostname: str = "") -> None:
    """Persist the final host code (the relay may assign name-2 on collision)
    plus the physical-machine anchor, so later restarts reuse the stable
    identity — and a move to another PC resets it."""
    r = read_runtime()
    if r is None:
        return
    r["host_code"] = code
    if relay_url:
        r["relay_url"] = relay_url
    if pc_hostname:
        r["pc_hostname"] = pc_hostname
    try:
        with open(RUNTIME_PATH, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def update_no_auth(no_auth: bool) -> None:
    """Persist the live auth toggle (tray switch) so the next restart starts
    in the same mode. Consulted only when neither --token nor --no-auth was
    given explicitly."""
    r = read_runtime()
    if r is None:
        return
    r["no_auth"] = bool(no_auth)
    try:
        with open(RUNTIME_PATH, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.OpenProcess.restype = ctypes.c_void_p
            h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            k.CloseHandle(h)
            return True
        except Exception:
            return True  # unknown → assume alive
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def print_runtime_info() -> None:
    r = read_runtime()
    if not r:
        text = (f"No win-agent runtime state found at {RUNTIME_PATH}.\n"
                "(Is the server running? Start it with: win-agent --host 0.0.0.0 --port 8765)")
    else:
        alive = _pid_alive(r.get("pid"))
        lines = ["win-agent runtime state" + ("" if alive else "  [process NOT running — stale state]")]
        for key in ("pid", "url", "token", "host", "port", "started_at", "log_path",
                    "tray", "relay_url", "relay_client_token"):
            if key in r:
                lines.append(f"  {key}: {r[key]}")
        text = "\n".join(lines)

    # Windowed .exe has no console (sys.stdout is None) — show a MessageBox there;
    # otherwise print to the terminal (python -m / console build).
    if sys.platform == "win32" and sys.stdout is None:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, "win-agent info", 0x40)
            return
        except Exception:
            pass
    print(text)
