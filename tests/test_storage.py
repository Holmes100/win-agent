import asyncio
import json

from win_agent.tools.storage import (
    parse_component_store_info,
    rank_children,
    scan_large_items,
)


# --- pure logic: ranking ---

def test_rank_sorts_desc_and_rounds_gib():
    items = [{"name": "Windows", "type": "dir", "bytes": 45 * 1024 ** 3},
             {"name": "pagefile.sys", "type": "file", "bytes": 8 * 1024 ** 3 + 500_000_000},
             {"name": "Users", "type": "dir", "bytes": 120 * 1024 ** 3}]
    out = rank_children(items, top=3)
    assert [r["name"] for r in out] == ["Users", "Windows", "pagefile.sys"]
    assert out[0]["size_gb"] == 120.0
    assert out[2]["size_gb"] == 8.47  # 8.465... GiB


def test_rank_tolerates_missing_and_junk():
    items = [{"name": "broken", "type": "dir", "bytes": None},
             "not-a-dict",
             {"name": "bad", "type": "file", "bytes": "abc"},
             {"name": "tiny", "type": "file"}]
    out = rank_children(items, top=10)
    assert [r["name"] for r in out] == ["broken", "bad", "tiny"]
    assert all(r["bytes"] == 0 for r in out)


def test_rank_top_clamped():
    items = [{"name": f"d{i}", "type": "dir", "bytes": i} for i in range(30)]
    assert len(rank_children(items, top=15)) == 15
    assert len(rank_children(items, top=0)) == 1  # clamped to >=1


# --- pure logic: DISM analyze output ---

def test_parse_component_store_english_sample():
    text = (
        "Image Version: 10.0.22631.4317\n"
        "\n"
        "[=== 40.0%                          ]\n"
        "\n"
        "Component Store (WinSxS) Information:\n"
        "\n"
        "Time Advised: 2026/1/1\n"
        "Windows Explorer View Size of Component Store : 12.50 GB\n"
        "Actual Size of Component Store : 10.99 GB\n"
        "Shared with Windows : 6.23 GB\n"
        "Backups and Disabled Features : 1.10 GB\n"
        "Cache and Temporary Data : 312.34 MB\n"
        "Date of Last Cleanup : 2025/12/02 11:22:33\n"
        "Number of Reclaimable Packages : 4\n"
        "Component Store Cleanup Recommended : Yes\n"
    )
    info = parse_component_store_info(text)
    assert info["Actual Size of Component Store"] == "10.99 GB"
    assert info["Component Store Cleanup Recommended"] == "Yes"
    # Non-key lines (progress bar, headers) are not picked up.
    assert all("Version" not in k for k in info)


def test_parse_component_store_empty():
    assert parse_component_store_info("") == {}


# --- wiring ---

def test_scan_large_items(fake_backend):
    canned = json.dumps([
        {"name": "Users", "type": "dir", "bytes": 120 * 1024 ** 3},
        {"name": "Windows", "type": "dir", "bytes": 45 * 1024 ** 3},
        {"name": "swapfile.sys", "type": "file", "bytes": 268_435_456},
    ])
    fake_backend({"PSIsContainer": canned})
    r = asyncio.run(scan_large_items(path="C:\\", top=2))
    assert r["path"] == "C:\\"
    assert r["count_scanned"] == 3
    assert [x["name"] for x in r["largest"]] == ["Users", "Windows"]  # top=2 applied
