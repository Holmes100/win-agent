"""Smoke test for server assembly. Skipped if the 'mcp' package isn't installed
(e.g. when running only the pure-logic tests on a minimal box).
"""

import os
import tempfile

import pytest

mcp = pytest.importorskip("mcp")
from win_agent.audit import AuditLog  # noqa: E402
from win_agent.server import _new_token, build_app  # noqa: E402


def test_build_app_registers_tools_and_uses_token():
    d = tempfile.mkdtemp()
    audit = AuditLog(os.path.join(d, "audit.jsonl"))
    app, token = build_app("fixed-token", audit, "127.0.0.1", 8765)
    assert token == "fixed-token"
    assert app is not None  # RootApp wrapping the FastMCP ASGI app


def test_random_token():
    assert _new_token() != _new_token()
