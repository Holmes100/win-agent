"""Shared helpers for tools."""

from __future__ import annotations

import json
from typing import Any


def parse_json(stdout: str) -> Any:
    """Parse PowerShell ``ConvertTo-Json`` output.

    Returns ``[]`` for empty/null output (PowerShell emits ``'null'`` or
    nothing when there are no records), so callers always get a list-like
    value for collection tools.
    """
    s = (stdout or "").strip()
    if not s or s.lower() == "null":
        return []
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return []


def as_list(v: Any) -> list[Any]:
    """Wrap a single JSON object into a list; pass lists through."""
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return [v]


def quote(s: str) -> str:
    """Single-quote a string for PowerShell (doubles internal quotes)."""
    return "'" + (str(s).replace("'", "''")) + "'"
