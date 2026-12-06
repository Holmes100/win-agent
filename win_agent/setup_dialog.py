"""Graphical relay setup — a small Tk dialog so users never touch JSON.

Opened from the tray menu ("Setup relay…"). Three fields: relay URL, host
code, relay passkey. Saving merges them into win-agent.json next to the exe
and restarts the server (the caller spawns a replacement process and exits).

Runs in its own thread with its own Tk mainloop, so it coexists with the
pystray icon loop.
"""

from __future__ import annotations

import sys
from typing import Callable

FIELDS = [
    ("relay", "Relay URL (wss://…)"),
    ("host-code", "Host code (e.g. mom-pc)"),
    ("relay-passkey", "Relay passkey (leave empty if none)"),
]


def relay_setup_dialog(current: dict) -> dict | None:
    """Show the dialog prefilled with ``current``. Returns the entered values
    (normalized keys) or None when cancelled / Tk unavailable."""
    try:
        import tkinter as tk
    except Exception as e:
        raise RuntimeError(f"setup window unavailable ({e})") from e

    result: dict | None = None

    root = tk.Tk()
    root.title("win-agent — relay setup")
    root.resizable(False, False)
    root.attributes("-topmost", True)

    entries: dict[str, tk.Entry] = {}
    for row, (key, label) in enumerate(FIELDS):
        tk.Label(root, text=label + ":").grid(row=row, column=0, sticky="e",
                                              padx=(12, 6), pady=(10, 2))
        ent = tk.Entry(root, width=46)
        ent.insert(0, str(current.get(key, "")))
        ent.grid(row=row, column=1, sticky="w", padx=(0, 12), pady=(10, 2))
        entries[key] = ent

    note = tk.Label(root, foreground="#666", justify="left", wraplength=420,
                    text="Saving restarts win-agent with the new settings.\n"
                         "Advanced options (token, autostart, …) live in "
                         "win-agent.json next to the exe.")
    note.grid(row=len(FIELDS), column=0, columnspan=2, padx=12, pady=(8, 0),
              sticky="w")

    def _save(*_args) -> None:
        nonlocal result
        result = {k: e.get().strip() for k, e in entries.items() if e.get().strip()}
        root.destroy()

    def _cancel(*_args) -> None:
        root.destroy()

    btns = tk.Frame(root)
    btns.grid(row=len(FIELDS) + 1, column=0, columnspan=2, pady=12)
    save_btn = tk.Button(btns, text="Save & restart", width=16, command=_save,
                         default=tk.ACTIVE)
    save_btn.pack(side="left", padx=8)
    tk.Button(btns, text="Cancel", width=12, command=_cancel).pack(side="left", padx=8)

    # Keyboard: Enter = save & restart, Esc = cancel, Tab walks the fields.
    root.bind("<Return>", _save)
    root.bind("<KP_Enter>", _save)   # numpad Enter
    root.bind("<Escape>", _cancel)

    if entries:
        first = next(iter(entries.values()))
        first.focus_set()

    root.protocol("WM_DELETE_WINDOW", _cancel)
    root.mainloop()
    return result
