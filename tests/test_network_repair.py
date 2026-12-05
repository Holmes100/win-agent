import asyncio
import json

from win_agent.tools.network_repair import (
    classify_proxy,
    get_hosts_file,
    get_proxy_config,
    summarize_hosts,
)


# --- pure logic: hosts parsing ---

def test_hosts_comments_and_blanks_skipped():
    text = (
        "# Copyright header\n"
        "\n"
        "127.0.0.1 localhost\n"
        "::1 localhost   # ipv6 loopback\n"
        "#127.0.0.1 blocked.example.com   (commented out — not active)\n"
        "10.0.0.5 intranet.corp alias.corp\n"
    )
    out = summarize_hosts(text)
    assert out["count"] == 3
    ips = [e["ip"] for e in out["entries"]]
    assert ips == ["127.0.0.1", "::1", "10.0.0.5"]
    assert out["entries"][2]["hosts"] == ["intranet.corp", "alias.corp"]


def test_hosts_loopback_redirects_collected():
    text = "0.0.0.0 ads.example.com doubleclick.net\n1.2.3.4 legit.example.com\n"
    out = summarize_hosts(text)
    assert sorted(out["loopback_redirects"]) == ["ads.example.com", "doubleclick.net"]
    assert out["loopback_redirects"] != ["legit.example.com"]


def test_hosts_malformed_lines_tolerated():
    out = summarize_hosts("justonefield\n\n# only a comment\n")
    assert out["count"] == 0
    assert out["loopback_redirects"] == []


# --- pure logic: proxy classification ---

def test_proxy_enabled_without_server_flagged():
    out = classify_proxy({"proxy_enable": True, "proxy_server": "", "autoconfig_url": ""})
    assert out["proxy_enabled"] is True
    assert any("no ProxyServer" in f for f in out["findings"])


def test_proxy_pac_leftover_flagged():
    out = classify_proxy({"proxy_enable": False, "proxy_server": "",
                          "autoconfig_url": "http://old-vpn/proxy.pac"})
    assert any("proxy.pac" in f for f in out["findings"])


def test_proxy_clean_has_no_findings():
    out = classify_proxy({"proxy_enable": False, "proxy_server": "", "autoconfig_url": ""})
    assert out["findings"] == []


def test_proxy_garbage_is_safe():
    assert classify_proxy(None)["proxy_enabled"] is False


# --- wiring ---

def test_get_proxy_config(fake_backend):
    canned = json.dumps({"proxy_enable": True, "proxy_server": "127.0.0.1:8888",
                         "autoconfig_url": "", "winhttp": "Direct access (no proxy server)."})
    fake_backend({"Internet Settings": canned})
    r = asyncio.run(get_proxy_config())
    assert r["proxy_enabled"] is True
    assert r["proxy_server"] == "127.0.0.1:8888"
    assert "winhttp_raw" in r


def test_get_hosts_file(fake_backend):
    fake_backend({"drivers\\etc\\hosts": "127.0.0.1 localhost\n0.0.0.0 ads.example.com\n"})
    r = asyncio.run(get_hosts_file())
    assert r["count"] == 2
    assert "ads.example.com" in r["loopback_redirects"]
