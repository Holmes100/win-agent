"""Token persistence + rotation, and the Windows autostart roundtrip."""
import json
import sys

import pytest

from win_agent import runtime
from win_agent.server import build_app, _new_token
from win_agent.tray import build_connect_info
from win_agent.audit import AuditLog


# --- token persistence policy (serve() reuses the persisted token) ---

def test_persisted_token_reused_across_restarts(tmp_path, monkeypatch):
    """serve() reuses the token stored in runtime.json when the user did not
    specify one — client configs survive restarts."""
    rt = tmp_path / "runtime.json"
    monkeypatch.setattr(runtime, "RUNTIME_PATH", str(rt))
    runtime.write_runtime(pid=1, host="h", port=1, url="u", token="stable-tok",
                          log_path="l", tray=False)
    prev = runtime.read_runtime()
    # the policy line in serve(): reuse unless user specified / no_auth
    token = str(prev.get("token") or "") or None
    assert token == "stable-tok"


def test_rotate_updates_runtime(tmp_path, monkeypatch):
    rt = tmp_path / "runtime.json"
    monkeypatch.setattr(runtime, "RUNTIME_PATH", str(rt))
    runtime.write_runtime(pid=1, host="h", port=1, url="u", token="old",
                          log_path="l", tray=False)
    runtime.update_token("new-secret")
    assert runtime.read_runtime()["token"] == "new-secret"


def test_update_token_without_runtime_is_noop(tmp_path, monkeypatch):
    rt = tmp_path / "runtime.json"
    monkeypatch.setattr(runtime, "RUNTIME_PATH", str(rt))
    runtime.update_token("x")  # no runtime file yet: silent no-op, no crash
    assert not rt.exists()


def test_rotate_hot_swaps_running_auth(tmp_path):
    """The rotate button's core: swapping root.authed.token kills old configs
    immediately and admits the new one."""
    import tempfile, os
    d = tempfile.mkdtemp()
    app, token = build_app("t1", AuditLog(os.path.join(d, "a.jsonl")),
                           "127.0.0.1", 1, "127.0.0.1")
    assert token == "t1"
    root = getattr(getattr(app, "state", None), "root_app", app)
    assert root.authed.token == "t1"

    def authorized(tok):
        scope = {"headers": [(b"authorization", f"Bearer {tok}".encode())]}
        return root.authed._authorized(scope)

    assert authorized("t1") and not authorized("t2")
    root.authed.token = "t2"  # what rotate_token() does
    assert not authorized("t1") and authorized("t2")


def test_new_token_is_random():
    assert _new_token() != _new_token()


def test_rootapp_set_auth_live_toggle(tmp_path):
    """The tray toggle's core: live hot-swap between open and verified."""
    import tempfile, os
    d = tempfile.mkdtemp()
    app, token = build_app("t1", AuditLog(os.path.join(d, "a.jsonl")),
                           "127.0.0.1", 1, "127.0.0.1")
    root = getattr(getattr(app, "state", None), "root_app", app)

    def authorized(tok):
        scope = {"headers": [(b"authorization", f"Bearer {tok}".encode())]}
        return root.authed._authorized(scope)

    assert authorized("t1")
    root.set_auth(None)                       # tray: verification OFF
    assert root.authed is root.mcp_app        # open endpoint: passthrough, no gate
    root.set_auth("fresh")                    # tray: verification ON
    assert root.authed is not root.mcp_app    # a TokenAuth gate again
    assert root.authed.token == "fresh"
    assert authorized("fresh") and not authorized("t1")


def test_update_no_auth_roundtrip(tmp_path, monkeypatch):
    rt = tmp_path / "runtime.json"
    monkeypatch.setattr(runtime, "RUNTIME_PATH", str(rt))
    runtime.write_runtime(pid=1, host="h", port=1, url="u", token="t",
                          log_path="l", tray=False)
    runtime.update_no_auth(True)
    assert runtime.read_runtime()["no_auth"] is True
    runtime.update_no_auth(False)
    assert runtime.read_runtime()["no_auth"] is False


# --- connect info: relay-only auth marking (--no-auth + relay) ---

def test_connect_info_relay_only_auth_marked():
    t = build_connect_info("http://l/mcp", "https://r/host/pc/mcp", "edgetok",
                           relay_only_auth=True)
    assert "edgetok" in t and "relay URL only" in t and "LAN URL needs no auth" in t


def test_connect_info_no_auth_no_relay_no_auth_line():
    t = build_connect_info("http://l/mcp", "", "", relay_only_auth=False)
    assert t == "URL: http://l/mcp"
    assert "Authorization" not in t


def test_connect_info_no_auth_both_urls_says_free():
    t = build_connect_info("http://l/mcp", "https://r/h/c/mcp", "")
    assert "(no auth required)" in t


# --- autostart roundtrip (Windows only; scratch value name) ---

@pytest.mark.skipif(sys.platform != "win32", reason="HKCU Run key")
def test_autostart_roundtrip():
    from win_agent import autostart
    name = "win-agent-test-roundtrip"
    assert not autostart.is_enabled(name)
    assert autostart.enable(args='"C:\\x\\win-agent.exe" --relay wss://r --host-code pc',
                            value_name=name)
    cmd = autostart.current_command(name)
    assert "win-agent.exe" in cmd and "--relay" in cmd
    assert autostart.enable(args="again", value_name=name)
    assert autostart.current_command(name) == "again"  # idempotent overwrite
    assert autostart.disable(name)
    assert not autostart.is_enabled(name)
    assert not autostart.disable(name)  # nothing to remove
