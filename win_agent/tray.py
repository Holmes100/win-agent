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


def _copy_to_clipboard(text: str) -> None:
    """Copy text to the Windows clipboard via ctypes (no extra deps)."""
    try:
        import ctypes
        from ctypes import wintypes

        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        k32 = ctypes.windll.kernel32
        u32 = ctypes.windll.user32
        k32.GlobalAlloc.restype = wintypes.HGLOBAL
        k32.GlobalLock.restype = ctypes.c_void_p
        data = (text + "\0").encode("utf-16-le")
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return
        p = k32.GlobalLock(h)
        if p:
            ctypes.memmove(p, data, len(data))
            k32.GlobalUnlock(h)
            if u32.OpenClipboard(0):
                u32.EmptyClipboard()
                u32.SetClipboardData(CF_UNICODETEXT, h)
                u32.CloseClipboard()
    except Exception:
        pass


def build_icon(host: str, port: int, token: str, audit_path: str,
               on_stop: Callable[[], None]):
    import webbrowser
    from pystray import Icon, Menu, MenuItem

    url = f"http://{host}:{port}/mcp"
    connect_cmd = (f'claude mcp add --transport http win-agent {url} '
                   f'--header "Authorization: Bearer {token}"')

    def _open_info(icon, item):
        try:
            webbrowser.open(f"http://{host}:{port}/")
        except Exception:
            pass

    def _show_audit(icon, item):
        import os
        import subprocess
        try:
            if os.path.exists(audit_path):
                subprocess.Popen(["notepad.exe", audit_path])
        except Exception:
            pass

    def _quit(icon, item):
        try:
            on_stop()
        finally:
            icon.visible = False
            icon.stop()

    menu = Menu(
        MenuItem(f"win-agent  {host}:{port}", None, enabled=False),
        MenuItem(f"token  {token[:6]}……", None, enabled=False),
        Menu.SEPARATOR,
        MenuItem("Copy connect command", lambda i, it: _copy_to_clipboard(connect_cmd), default=True),
        MenuItem("Copy token", lambda i, it: _copy_to_clipboard(token)),
        MenuItem("Open info page", _open_info),
        MenuItem("Show audit log", _show_audit),
        Menu.SEPARATOR,
        MenuItem("Stop win-agent", _quit),
    )
    return Icon("win-agent", _icon_image(), "win-agent (running)", menu)


def run(host: str, port: int, token: str, audit_path: str,
        on_stop: Callable[[], None]) -> None:
    """Build and run the tray icon. Blocks until the user stops it."""
    icon = build_icon(host, port, token, audit_path, on_stop)
    icon.run()
