from win_agent.tools.services import classify_failed_services


def test_classify_flags_auto_stopped():
    svcs = [
        {"Name": "a", "DisplayName": "A", "State": "Running", "StartMode": "Auto"},
        {"Name": "b", "DisplayName": "B", "State": "Stopped", "StartMode": "Auto"},
        {"Name": "c", "DisplayName": "C", "State": "Stopped", "StartMode": "Manual"},
        {"Name": "d", "DisplayName": "D", "State": "Running", "StartMode": "Manual"},
    ]
    failed = classify_failed_services(svcs)
    assert [s["name"] for s in failed] == ["b"]


def test_classify_case_insensitive():
    svcs = [{"Name": "x", "State": "stopped", "StartMode": "auto"}]
    assert [s["name"] for s in classify_failed_services(svcs)] == ["x"]


def test_classify_empty():
    assert classify_failed_services([]) == []
