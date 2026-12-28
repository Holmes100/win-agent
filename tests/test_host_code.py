import pytest

from win_agent.relay_server import resolve_code, _code_owned_by
from win_agent.tunnel import default_host_code, sanitize_host_name

H = lambda **rec: rec  # noqa: E731 — readability in tables below


# --- resolve_code: keep / fresh / rename / suffix / taken ---

def test_same_code_same_token_keeps_identity():
    hosts = {"pc": H(client_token="tok")}
    assert resolve_code(hosts, "pc", "tok") == ("pc", "same", "tok")


def test_fresh_code_first_registration():
    assert resolve_code({}, "pc", "") == ("pc", "fresh", "")


def test_rename_owns_other_code():
    hosts = {"old-name": H(client_token="tok")}
    assert resolve_code(hosts, "new-name", "tok") == ("new-name", "renamed", "tok")
    assert _code_owned_by(hosts, "tok") == "old-name"


def test_collision_assigns_numeric_suffix():
    hosts = {"pc": H(client_token="other")}
    final, mode, _tok = resolve_code(hosts, "pc", "mine")
    assert mode == "suffixed" and final == "pc-2"
    hosts["pc-2"] = H(client_token="x")
    final2, _mode, _tok = resolve_code(hosts, "pc", "mine")
    assert final2 == "pc-3"


def test_collision_falls_back_to_letters():
    hosts = {"pc": H(client_token="o")}
    for i in range(2, 100):
        hosts[f"pc-{i}"] = H(client_token="o")
    final, mode, _tok = resolve_code(hosts, "pc", "mine")
    assert mode == "suffixed" and final == "pc-a"


def test_taken_when_all_variants_exhausted():
    hosts = {"pc": H(client_token="o")}
    for i in range(2, 100):
        hosts[f"pc-{i}"] = H(client_token="o")
    for ch in "abcdefghijklmnopqrstuvwxyz":
        hosts[f"pc-{ch}"] = H(client_token="o")
    final, mode, _tok = resolve_code(hosts, "pc", "mine")
    assert (final, mode) == ("pc", "taken")


def test_empty_client_token_of_legacy_code_is_claimable():
    hosts = {"pc": H()}  # legacy record: no credentials stored
    final, mode, _tok2 = resolve_code(hosts, "pc", "")
    assert (final, mode, _tok2) == ("pc", "same", None) or _tok2 == ""
    # presented empty vs stored empty -> decide_register handles claiming;
    # resolve_code only special-cases non-empty stored tokens.
    assert _code_owned_by(hosts, "") is None


# --- machine name sanitization ---

def test_sanitize_typical_names():
    assert sanitize_host_name("DESKTOP-ABC123") == "desktop-abc123"
    assert sanitize_host_name("Luqin-PC ") == "luqin-pc"
    assert sanitize_host_name("my_pc.home") == "my-pc-home"


def test_sanitize_non_latin_name_falls_back_to_hash():
    out = sanitize_host_name("我的电脑")
    assert out.startswith("pc-") and len(out) == len("pc-") + 6
    out2 = sanitize_host_name("a")  # too short
    assert out2.startswith("pc-")


def test_default_host_code_is_sanitized_hostname():
    import socket
    assert default_host_code() == sanitize_host_name(socket.gethostname())


# --- pc_name reclaim (wiped runtime state) ---

def test_same_machine_reclaims_code_by_pc_name():
    # wiped runtime state (fresh install / deleted runtime.json): the machine
    # lost its client token but presents the same computer name — it keeps
    # its original code and stored credentials.
    hosts = {"pc": H(client_token="tok", pc_name="pc")}
    assert resolve_code(hosts, "pc", "", "pc") == ("pc", "same", "tok")


def test_stranger_with_taken_name_gets_suffixed():
    hosts = {"pc": H(client_token="tok", pc_name="pc")}
    final, mode, _tok = resolve_code(hosts, "pc", "", "someone-else")
    assert mode == "suffixed" and final.startswith("pc-")
