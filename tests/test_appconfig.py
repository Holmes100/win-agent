import json

from win_agent import appconfig


def test_absent_file_is_zero_config(tmp_path):
    p = tmp_path / "win-agent.json"
    assert not p.exists()
    cfg, err = appconfig.load_config_from(str(p))
    assert cfg == {} and err is None


def test_valid_config_keys_normalized(tmp_path):
    p = tmp_path / "win-agent.json"
    p.write_text(json.dumps({"host": "127.0.0.1", "host_code": "mom-pc",
                             "req_timeout": 600}), encoding="utf-8")
    cfg, err = appconfig.load_config_from(str(p))
    assert err is None
    assert cfg == {"host": "127.0.0.1", "host-code": "mom-pc", "req-timeout": 600}


def test_bom_from_notepad_tolerated(tmp_path):
    p = tmp_path / "win-agent.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"port": 9999}).encode("utf-8"))
    cfg, err = appconfig.load_config_from(str(p))
    assert err is None and cfg["port"] == 9999


def test_broken_json_is_hard_error(tmp_path):
    p = tmp_path / "win-agent.json"
    p.write_text('{"token": "truncated', encoding="utf-8")
    cfg, err = appconfig.load_config_from(str(p))
    assert cfg == {} and err and "cannot read" in err


def test_non_object_is_error(tmp_path):
    p = tmp_path / "win-agent.json"
    p.write_text("[1, 2, 3]", encoding="utf-8")
    cfg, err = appconfig.load_config_from(str(p))
    assert cfg == {} and err and "object" in err


def test_unknown_keys_flagged_normalized():
    assert appconfig.unknown_keys({"host": "x", "typo-key": 1}) == ["typo-key"]
    # host_code normalizes to the known 'host-code'
    assert appconfig.unknown_keys({"host_code": "pc"}) == []


def test_all_documented_keys_are_known():
    documented = {"host", "port", "token", "transport", "log", "relay",
                  "host-code", "relay-passkey", "passkey", "req-timeout",
                  "no-tray", "demo", "hosts-file"}
    assert documented <= appconfig.KNOWN_KEYS
