"""run_shell long-output policy: head+tail default, out_offset paging."""

import json

import pytest

from win_agent.powershell import CommandResult, set_backend
from win_agent.tools.command import HEAD, TAIL, run_shell

LONG = "H" * 12000 + "M" * 6000 + "T" * 8000  # 26000 chars


@pytest.fixture
def long_output_backend():
    def backend(command, shell, timeout):
        return CommandResult(command, 0, LONG, "")
    set_backend(backend)
    yield
    set_backend(None)


@pytest.fixture
def failing_backend():
    def backend(command, shell, timeout):
        return CommandResult(command, 3, "partial", "boom\ndetail")
    set_backend(backend)
    yield
    set_backend(None)


def run(**kw):
    import asyncio
    return asyncio.run(run_shell("gen-long", **kw))


def test_short_output_passes_through_whole():
    import os
    set_backend(lambda c, s, t: CommandResult(c, 0, "hello", ""))
    r = run()
    assert r["stdout"] == "hello" and r["total_bytes"] == 5
    assert not r["truncated"] and r["has_more"] is False
    assert "next_offset" not in r


def test_long_default_returns_head_and_tail(long_output_backend):
    r = run()
    assert r["total_bytes"] == 26000 and r["truncated"] is True
    assert r["has_more"] is True
    assert r["stdout"].startswith("H" * 10) and r["stdout"].endswith("T" * 10)
    assert "out_offset=12000" in r["stdout_hint"]


def test_page_middle_segment(long_output_backend):
    r = run(out_offset=12000, out_limit=9000)
    assert r["stdout"] == "M" * 6000 + "T" * 3000  # slice of LONG at 12000
    assert r["total_bytes"] == 26000 and r["truncated"] is True
    assert r["next_offset"] == 21000


def test_page_last_segment_has_no_next(long_output_backend):
    r = run(out_offset=18000, out_limit=9000)
    assert r["stdout"] == "T" * 8000
    assert r["has_more"] is False and "next_offset" not in r


def test_page_offset_clamped_beyond_end(long_output_backend):
    r = run(out_offset=999999, out_limit=9000)
    assert r["stdout"] == "" and "next_offset" not in r


def test_limit_is_clamped_to_sane_max(long_output_backend):
    r = run(out_limit=10_000_000)
    assert r["total_bytes"] == 26000 and len(r["stdout"]) == 26000  # no truncation path


def test_stderr_tail_kept_on_failure(failing_backend):
    r = run(out_offset=0, out_limit=9000)
    assert r["ok"] is False and r["returncode"] == 3
    assert "boom" in r["stderr"]


def test_keys_stable_for_short_output():
    """Back-compat: short outputs carry the same keys as before paging."""
    import os
    set_backend(lambda c, s, t: CommandResult(c, 0, "ok-output", ""))
    r = run()
    assert set(r) >= {"ok", "returncode", "stdout", "stderr"}
    assert "stdout_hint" not in r
