import pytest

from win_agent.tray import build_connect_info


def test_both_urls_lan_first_relay_fallback():
    t = build_connect_info("http://192.168.1.5:8765/mcp",
                           "https://mcp.example.com/host/pc/mcp", "tok")
    lines = t.splitlines()
    assert "192.168.1.5" in lines[0] and "LAN" in lines[0] and "try first" in lines[0]
    assert "mcp.example.com" in lines[1] and "fallback" in lines[1]
    assert lines[2] == "Authorization: Bearer tok"
    assert "try the LAN URL first" in lines[3].lower()


def test_lan_only_plain_two_line_shape():
    t = build_connect_info("http://192.168.1.5:8765/mcp", "", "tok")
    assert t == "URL: http://192.168.1.5:8765/mcp\nAuthorization: Bearer tok"


def test_relay_only_plain_two_line_shape():
    t = build_connect_info("", "https://mcp.example.com/host/pc/mcp", "tok")
    assert t == "URL: https://mcp.example.com/host/pc/mcp\nAuthorization: Bearer tok"


def test_no_urls_still_has_auth_line():
    t = build_connect_info("", "", "tok")
    assert t == "Authorization: Bearer tok"


def test_same_token_line_for_both_urls():
    """One credential guards both hops: the line must appear exactly once."""
    t = build_connect_info("http://l/mcp", "https://r/host/pc/mcp", "tok")
    assert t.count("Authorization: Bearer tok") == 1
