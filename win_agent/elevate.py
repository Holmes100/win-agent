"""Windows elevation helpers.

Three jobs, all optional and Windows-only (no-ops elsewhere):

- ``is_elevated()``          — is the current process running as admin?
- ``relaunch_as_admin()``    — restart the program elevated: shows ONE UAC
  prompt; after the user accepts, an elevated copy starts, takes over the
  port and the old unelevated copy exits. Everything the agent does from
  then on (uninstallers, system repairs) is already admin — no per-action
  prompts.
- Scheduled-task autostart   — the HKCU Run key cannot start a program
  elevated, but a logon Task Scheduler task with ``/RL HIGHEST`` can; these
  helpers let the tray's Autostart toggle pick the right mechanism for the
  instance it runs in.
"""

from __future__ import annotations

import sys

TASK_NAME = "win-agent"


def is_elevated() -> bool:
    """True when the current process runs with administrator rights."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(command_line: str | None = None) -> bool:
    """Re-launch this program with the "runas" verb (one UAC prompt).

    Returns True when the elevation request was handed to Windows (the user
    may still decline the UAC dialog). The elevated copy re-reads config and
    takes over the port; the old unelevated copy exits via port takeover.
    """
    if sys.platform != "win32":
        return False
    from .autostart import launch_argv
    argv = launch_argv() if command_line is None else None
    if argv is None:
        file, _, params = command_line.partition(" ")
    else:
        file = argv[0]
        params = " ".join(argv[1:]) if len(argv) > 1 else None
    import ctypes
    ret = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", file, params or None, None, 1  # SW_SHOWNORMAL
    )
    return ret > 32  # <=32 means declined/failed


# --- elevated logon autostart via Task Scheduler ---------------------------
# The HKCU Run key cannot start a program elevated; a logon task with
# /RL HIGHEST can. Registered only from elevated instances.

def schtasks_tr_arg(command_line: str) -> str:
    """/TR value: the whole command wrapped in quotes, inner quotes escaped
    per Task Scheduler conventions (\\")."""
    return '"' + command_line.replace('"', '\\"') + '"'


def scheduled_autostart_register(command_line: str, task_name: str = TASK_NAME) -> bool:
    """Create a logon task that starts win-agent with highest privileges."""
    if sys.platform != "win32":
        return False
    import subprocess
    r = subprocess.run(
        ["schtasks", "/Create", "/F", "/TN", task_name, "/SC", "ONLOGON",
         "/RL", "HIGHEST", "/TR", schtasks_tr_arg(command_line)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode == 0


def scheduled_autostart_enabled(task_name: str = TASK_NAME) -> bool:
    if sys.platform != "win32":
        return False
    import subprocess
    r = subprocess.run(["schtasks", "/Query", "/TN", task_name],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode == 0


def scheduled_autostart_remove(task_name: str = TASK_NAME) -> bool:
    if sys.platform != "win32":
        return False
    import subprocess
    r = subprocess.run(["schtasks", "/Delete", "/F", "/TN", task_name],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode == 0
