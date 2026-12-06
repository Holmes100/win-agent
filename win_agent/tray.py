"""Optional system-tray icon for the Windows server.

Gives a visible "it's running" presence plus quick actions: copy the connect
command / token, open the info page, view the audit log, stop the server. Only
used on Windows with a desktop; the server falls back to headless otherwise.
"""

from __future__ import annotations

import sys
from typing import Callable


def has_deps() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def _icon_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((10, 14, 54, 44), radius=4, fill=(40, 40, 48),
                        outline=(120, 200, 255))
    d.rectangle((28, 44, 36, 50), fill=(120, 120, 130))
    d.rectangle((20, 50, 44, 53), fill=(120, 120, 130))
    d.ellipse((22, 22, 30, 30), fill=(120, 220, 170))  # status LED
    return img


def copy_to_clipboard(text: str) -> bool:
    """Copy text to the Windows clipboard. ctypes first (fast), PowerShell fallback.
    Returns True on success."""
    if _copy_ctypes(text):
        return True
    try:
        import subprocess
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "[Console]::In.ReadToEnd() | Set-Clipboard"],
            input=text, text=True, timeout=5, check=True,
        )
        return True
    except Exception:
        return False


def connect_command(host: str, port: int, token: str) -> str:
    """Client-agnostic connect info for the tray menu / status popup: any MCP
    client just needs the endpoint URL and the Authorization header."""
    url = f"http://{host}:{port}/mcp"
    return f"URL: {url}\nAuthorization: Bearer {token}"


def build_connect_info(lan_url: str, relay_url: str, token: str,
                       relay_only_auth: bool = False) -> str:
    """The agent-facing connect instruction: every reachable URL — LAN first,
    relay as fallback — and the credential that applies:

    - ``token`` present, ``relay_only_auth=False``: the PC's own access token;
      one credential works on the LAN and through the relay.
    - ``relay_only_auth=True`` (--no-auth PC): the token is the relay's edge
      gate; it applies ONLY to the relay URL — the LAN URL needs no auth.
    - ``token`` empty: the setup needs no auth at all.
    """
    if lan_url and relay_url:
        lines = [
            f"URL (LAN, try first): {lan_url}",
            f"URL (relay, fallback): {relay_url}",
        ]
        if token and relay_only_auth:
            lines.append(f"Authorization: Bearer {token}")
            lines.append("(the token is required for the relay URL only; "
                         "the LAN URL needs no auth)")
        elif token:
            lines.append(f"Authorization: Bearer {token}")
            lines.append("Try the LAN URL first; if unreachable, use the relay URL. "
                         "Same token for both.")
        else:
            lines.append("(no auth required)")
    else:
        url = lan_url or relay_url
        lines = ([f"URL: {url}"] if url else [])
        if token:
            lines.append(f"Authorization: Bearer {token}")
    return "\n".join(lines)


def _guarded(fn):
    """Menu handlers must NEVER raise: one exception inside a pystray callback
    can kill the icon's message loop (right-click stops responding)."""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            import traceback
            traceback.print_exc(file=sys.stderr)
    return wrapper


def _copy_ctypes(text: str) -> bool:
    """Robust ctypes clipboard write. Returns True on success.

    The handle-returning functions MUST have c_void_p restype/argtypes — with
    ctypes' default c_int, 64-bit handles get truncated and the copy silently
    fails (GlobalLock returns 0).
    """
    try:
        import ctypes
        k = ctypes.windll.kernel32
        u = ctypes.windll.user32
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002

        k.GlobalAlloc.restype = ctypes.c_void_p
        k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k.GlobalFree.restype = ctypes.c_void_p
        k.GlobalFree.argtypes = [ctypes.c_void_p]
        u.OpenClipboard.restype = ctypes.c_int
        u.OpenClipboard.argtypes = [ctypes.c_void_p]
        u.EmptyClipboard.restype = ctypes.c_int
        u.SetClipboardData.restype = ctypes.c_void_p
        u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        u.CloseClipboard.restype = ctypes.c_int

        data = (text + "\0").encode("utf-16-le")
        h = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = k.GlobalLock(h)
        if not p:
            k.GlobalFree(h)
            return False
        ctypes.memmove(p, data, len(data))
        k.GlobalUnlock(h)
        if not u.OpenClipboard(0):
            k.GlobalFree(h)
            return False
        u.EmptyClipboard()
        ok = u.SetClipboardData(CF_UNICODETEXT, h)  # system owns h on success
        u.CloseClipboard()
        if not ok:
            k.GlobalFree(h)
            return False
        return True
    except Exception:
        return False


def build_icon(host: str, port: int, token: str, audit_path: str,
               on_stop: Callable[[], None], connect_info_getter=None,
               rotate_token_fn=None, auth_toggle_fn=None,
               auth_state_getter=None, setup_fn=None):
    import webbrowser
    from pystray import Icon, Menu, MenuItem

    def _current_connect_text() -> str:
        # Live at click time: after the relay issues a token, this yields the
        # LAN-first/relay-fallback info with the CURRENT token, not the
        # startup snapshot.
        if connect_info_getter:
            try:
                return connect_info_getter()
            except Exception:
                pass
        return connect_command(host, port, token)

    def _open_info(*_args):
        try:
            webbrowser.open(f"http://127.0.0.1:{port}/")
        except Exception:
            pass

    def _show_audit(*_args):
        import os
        import subprocess
        try:
            if os.path.exists(audit_path):
                subprocess.Popen(["notepad.exe", audit_path])
        except Exception:
            pass

    def _quit(*_args):
        try:
            on_stop()
        finally:
            icon = _active_icon
            if icon is not None:
                icon.visible = False
                icon.stop()

    from . import __version__
    from . import elevate
    _admin_badge = (" [admin]" if sys.platform == "win32"
                    and elevate.is_elevated() else "")
    items = [
        MenuItem(f"win-agent v{__version__}{_admin_badge}  {host}:{port}", None, enabled=False),
        MenuItem(f"token  {token[:6]}……", None, enabled=False),
        Menu.SEPARATOR,
    ]
    if setup_fn is not None:
        def _setup(*_args):
            setup_fn()

        items.append(MenuItem("Setup relay… (name / server / passkey)",
                              _guarded(_setup), default=True))
    items += [
        MenuItem("Copy connect command", _guarded(lambda *_a: copy_to_clipboard(_current_connect_text()))),
        MenuItem("Copy token", _guarded(lambda *_a: copy_to_clipboard(token))),
        MenuItem("Open info page", _guarded(_open_info)),
        MenuItem("Show audit log", _guarded(_show_audit)),
    ]
    if sys.platform == "win32":
        admin = elevate.is_elevated()

        def _autostart_enabled(*_args):
            # pystray calls checked= with the menu item as argument
            from . import autostart
            return autostart.is_enabled() or elevate.scheduled_autostart_enabled()

        def _toggle_autostart(*_args):
            # elevated instance -> logon task with /RL HIGHEST (autostarts as
            # admin); unelevated -> plain HKCU Run key
            from . import autostart
            if elevate.scheduled_autostart_enabled():
                elevate.scheduled_autostart_remove()
            if autostart.is_enabled():
                autostart.disable()
            elif admin:
                elevate.scheduled_autostart_register(
                    autostart.current_launch_command_line())
            else:
                autostart.enable()  # reproduces THIS launch (args included)

        items.append(MenuItem("Autostart at logon"
                              + (" (elevated)" if admin else ""),
                              _guarded(_toggle_autostart),
                              checked=_autostart_enabled))
    if auth_toggle_fn is not None and auth_state_getter is not None:
        def _auth_enabled(*_args):
            # pystray calls checked= with the menu item as argument
            return bool(auth_state_getter())

        def _toggle_auth(*_args):
            auth_toggle_fn(not _auth_enabled(*_args))

        items.append(MenuItem("Require access token", _guarded(_toggle_auth),
                              checked=_auth_enabled))
    if sys.platform == "win32":
        if admin:
            items.append(MenuItem("Running as administrator", None, enabled=False))
        else:
            def _restart_admin(*_args):
                # ONE UAC prompt: the elevated copy takes over the port and
                # this unelevated instance exits via port takeover.
                elevate.relaunch_as_admin()

            items.append(MenuItem("Restart as administrator… (one UAC)",
                                  _guarded(_restart_admin)))
    if rotate_token_fn is not None:
        def _rotate(*_args):
            rotate_token_fn()

        items.append(MenuItem("Rotate access token (old configs die)", _guarded(_rotate)))
    menu = Menu(*items, Menu.SEPARATOR, MenuItem("Stop win-agent", _quit))
    return Icon("win-agent", _icon_image(), "win-agent (running)", menu)


def run(host: str, port: int, token: str, audit_path: str,
        on_stop: Callable[[], None], connect_info_getter=None,
        rotate_token_fn=None, auth_toggle_fn=None,
        auth_state_getter=None, setup_fn=None) -> None:
    """Build and run the tray icon. Blocks until the user stops it."""
    global _active_icon
    icon = build_icon(host, port, token, audit_path, on_stop,
                      connect_info_getter=connect_info_getter,
                      rotate_token_fn=rotate_token_fn,
                      auth_toggle_fn=auth_toggle_fn,
                      auth_state_getter=auth_state_getter,
                      setup_fn=setup_fn)
    _active_icon = icon
    icon.run()


_active_icon = None  # set by run(); lets notify() fire balloon tips later


def notify(title: str, message: str) -> None:
    """Best-effort tray balloon; silent no-op when no tray is running."""
    icon = _active_icon
    if icon is None:
        return
    try:
        icon.notify(message, title)
    except Exception:
        pass
