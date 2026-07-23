from win_agent.tools.minidump_tool import find_module_for_address


def test_find_module_hit():
    mods = [
        {"name": "ntdll.dll", "baseaddress": 0x7FF800000000, "size": 0x200000},
        {"name": "driver.sys", "baseaddress": 0xFFFFF80012340000, "size": 0x60000},
    ]
    assert find_module_for_address(mods, 0xFFFFF80012345000) == "driver.sys"
    assert find_module_for_address(mods, 0x7FF800000100) == "ntdll.dll"


def test_find_module_miss():
    mods = [{"name": "a.sys", "baseaddress": 0x1000, "size": 0x100}]
    assert find_module_for_address(mods, 0xDEADBEEF) is None
    assert find_module_for_address([], 0x1000) is None


def test_find_module_zero_size_ignored():
    mods = [{"name": "x.sys", "baseaddress": 0x1000, "size": 0}]
    assert find_module_for_address(mods, 0x1000) is None
