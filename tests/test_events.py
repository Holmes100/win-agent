from win_agent.tools.events import parse_app_crash, parse_bugcheck_message


def test_parse_bugcheck_basic():
    msg = (
        "The computer has rebooted from a bugcheck. The bugcheck was: "
        "0x000000D1 (0x0000000000000000, 0x0000000000000002, 0x0000000000000008, "
        "0x000000000000f7c0). A dump was saved in: C:\\Windows\\Minidump\\072226-12345-01.dmp."
    )
    r = parse_bugcheck_message(msg)
    assert r["code"] == "0x000000d1"
    assert r["name"] == "DRIVER_IRQL_NOT_LESS_OR_EQUAL"
    assert len(r["params"]) == 4
    assert r["params"][1] == "0x0000000000000002"
    assert r["dump"].endswith("072226-12345-01.dmp")


def test_parse_bugcheck_no_dump_unknown_code():
    msg = "The bugcheck was: 0x1337 (0x3, 0x0, 0x0, 0x0)."
    r = parse_bugcheck_message(msg)
    assert r["code"] == "0x1337"
    assert r["name"] == "UNKNOWN"
    assert r["dump"] is None


def test_parse_bugcheck_garbage():
    assert parse_bugcheck_message("nothing here") == {}
    assert parse_bugcheck_message("") == {}


def test_parse_app_crash():
    msg = (
        "Faulting application name: chrome.exe, version: 1.2.3, time stamp: 0x1. "
        "Faulting module name: ntdll.dll, version: 10.0, time stamp: 0x2. "
        "Exception code: 0xc0000005 Fault offset: 0x000000000000abcd"
    )
    r = parse_app_crash(msg)
    assert r["faulting_application"] == "chrome.exe"
    assert r["faulting_module"] == "ntdll.dll"
    assert r["exception_code"] == "0xc0000005"


def test_parse_app_crash_missing_fields():
    r = parse_app_crash("some unrelated error")
    assert r["faulting_application"] is None
    assert r["faulting_module"] is None
    assert r["exception_code"] is None
