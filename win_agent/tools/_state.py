"""Shared mutable state for tools (the audit handle).

Kept tiny and isolated so individual tool functions stay simple, testable
module-level functions while still being able to log write actions.
"""

from __future__ import annotations

from typing import Optional

# Set by tools.register_all() before the server serves traffic.
audit = None  # type: ignore[assignment]


def set_audit(a) -> None:
    global audit
    audit = a
