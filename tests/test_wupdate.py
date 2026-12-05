import asyncio
import json

from win_agent.tools.wupdate import (
    UPDATE_SERVICES,
    extract_kbs,
    get_update_history,
    reset_update_components,
    summarize_update_history,
    validate_reset_result,
)


# --- pure logic ---

def test_extract_kbs():
    msg = "Installation Successful: Windows successfully installed the following update: KB5034441"
    assert extract_kbs(msg) == ["KB5034441"]
    assert extract_kbs("update kb5034441 and KB1234567 rolled out") == ["kb5034441", "KB1234567"]
    assert extract_kbs("") == []
    assert extract_kbs("KB12345 is too short, KB12345678 is too long") == []


def test_summarize_counts_failures_and_dedupes_kbs():
    data = {"events": [
        {"Id": 19, "Message": "installed KB5034441"},
        {"Id": 20, "Message": "failure installing KB5034441"},
        {"Id": 20, "Message": "failure installing Cumulative Update"},
        {"Id": 43, "Message": "merged KB5034441"},
        "junk-row",
    ]}
    out = summarize_update_history(data)
    assert out["recent_failures"] == 2
    assert out["recently_touched_kbs"] == ["KB5034441"]


def test_validate_reset_ok():
    out = validate_reset_result({"stopped": list(UPDATE_SERVICES),
                                 "renamed": ["C:\\Windows\\SoftwareDistribution.old"],
                                 "started": list(UPDATE_SERVICES), "errors": []})
    assert out["ok"] is True
    assert out["not_restarted"] == []


def test_validate_reset_reports_problems():
    out = validate_reset_result({"stopped": [], "renamed": [],
                                 "started": ["wuauserv"],
                                 "errors": ["stop:bits:timed out"]})
    assert out["ok"] is False
    assert sorted(out["not_restarted"]) == ["bits", "cryptsvc"]
    assert out["errors"] == ["stop:bits:timed out"]


def test_validate_reset_garbage_is_safe():
    assert validate_reset_result(None)["ok"] is False


# --- wiring ---

def test_get_update_history(fake_backend):
    canned = json.dumps({"events": [
        {"TimeCreated": "2026-12-01T10:00:00", "Id": 20,
         "Message": "Feature update to Windows 10 (KB5034441) failed"}],
        "hotfixes": [{"HotFixID": "KB5034441", "Description": "Security Update",
                      "InstalledOn": "2026-11-20"}]})
    fake_backend({"WindowsUpdateClient/Operational": canned})
    r = asyncio.run(get_update_history(limit=10))
    assert r["recent_failures"] == 1
    assert r["recently_touched_kbs"] == ["KB5034441"]
    assert r["hotfixes"][0]["HotFixID"] == "KB5034441"


def test_reset_update_components_verdict(fake_backend):
    canned = json.dumps({"stopped": list(UPDATE_SERVICES),
                         "renamed": ["C:\\Windows\\SoftwareDistribution.old",
                                     "C:\\Windows\\System32\\catroot2.old"],
                         "started": list(UPDATE_SERVICES), "errors": []})
    fake_backend({"SoftwareDistribution": canned})
    r = asyncio.run(reset_update_components())
    assert r["ok"] is True
    assert r["reboot_recommended"] is True
    assert len(r["renamed"]) == 2
