"""Append-only JSONL audit log.

Every write-capable tool and the ``run_command`` escape hatch log here, so
there is a record of what the agent did on the machine — the one safety net
this project keeps.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import threading
from typing import Any


class AuditLog:
    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def log(self, *, tool: str, command: str = "", args: dict[str, Any] | None = None,
            result: str = "", error: str = "") -> None:
        rec = {
            "ts": _dt.datetime.now().isoformat(timespec="seconds"),
            "tool": tool,
            "command": command,
            "args": args or {},
            "result": result,
            "error": error,
        }
        line = json.dumps(rec, ensure_ascii=False)
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def lines(self) -> list[dict[str, Any]]:
        if not os.path.exists(self.path):
            return []
        with self._lock:
            with open(self.path, "r", encoding="utf-8") as f:
                return [json.loads(ln) for ln in f if ln.strip()]
