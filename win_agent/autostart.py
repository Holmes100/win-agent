"""Windows autostart (HKCU Run key): optional, per-user, no admin needed.

The Run entry reproduces the CURRENT launch (executable + arguments), so
autostart brings up exactly the setup it was enabled from — relay, host-code,
token, --no-tray, all of it. Managed from the tray menu toggle, the
``--autostart`` launch flag, or the ``win-agent autostart off|status``
subcommand. Non-Windows platforms: everything is a no-op.
"""

from __future__ import annotations

import sys

VALUE_NAME = "win-agent"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def current_command(value_name: str = VALUE_NAME) -> str:
    """The registered command line, or '' when absent / not on Windows."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, value_name)[0]
    except (FileNotFoundError, OSError):
        return ""


def is_enabled(value_name: str = VALUE_NAME) -> bool:
    return bool(current_command(value_name))


def launch_argv() -> list[str]:
    """Rebuild this launch as an argv list.

    Frozen exe: ``[exe, args…]``. From source: ``[python, -m, win_agent, args…]``
    (argv[0] points at __main__.py, which only works with package context).
    """
    if getattr(sys, "frozen", False):
        return [sys.executable] + sys.argv[1:]
    return [sys.executable, "-m", "win_agent"] + sys.argv[1:]


def current_launch_command_line() -> str:
    """Rebuild this launch as a quotable command line."""
    from subprocess import list2cmdline
    return " ".join(list2cmdline(a) for a in launch_argv())


def enable(args: str | None = None, value_name: str = VALUE_NAME) -> bool:
    """Register autostart with ``args`` (default: this launch's command line)."""
    if sys.platform != "win32":
        return False
    cmd = current_launch_command_line() if args is None else args
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, value_name, 0, winreg.REG_SZ, cmd)
    return True


def disable(value_name: str = VALUE_NAME) -> bool:
    """Remove the autostart entry. False when there was nothing to remove."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.DeleteValue(k, value_name)
        return True
    except FileNotFoundError:
        return False
