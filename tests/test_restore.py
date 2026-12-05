import asyncio
import json

from win_agent.tools.restore import (
    get_pending_reboot,
    summarize_pending_reboot,
    summarize_restore_status,
)


# --- pure logic ---

def test_pending_none():
    out = summarize_pending_reboot({"cbs_reboot_pending": False,
                                    "wu_reboot_required": False,
                                    "pending_file_renames": False})
    assert out["reboot_pending"] is False
    assert out["reasons"] == []


def test_pending_all_reasons():
    out = summarize_pending_reboot({"cbs_reboot_pending": True,
                                    "wu_reboot_required": True,
                                    "pending_file_renames": True})
    assert out["reboot_pending"] is True
    assert len(out["reasons"]) == 3


def test_pending_garbage_is_safe():
    out = summarize_pending_reboot("not a dict")
    assert out["reboot_pending"] is False


def test_restore_status_missing_key():
    out = summarize_restore_status({"rps_enabled": True, "last": None})
    assert out["rps_enabled"] is True
    assert out["last_restore_point"] is None


def test_restore_status_garbage():
    out = summarize_restore_status(None)
    assert out == {"rps_enabled": None, "last_restore_point": None}


# --- wiring: script -> backend -> parse -> verdict ---

def test_get_pending_reboot(fake_backend):
    canned = json.dumps({"cbs_reboot_pending": True, "wu_reboot_required": False,
                         "pending_file_renames": False})
    fake_backend({"RebootPending": canned})
    r = asyncio.run(get_pending_reboot())
    assert r["reboot_pending"] is True
    assert "Component Based Servicing" in r["reasons"][0]
