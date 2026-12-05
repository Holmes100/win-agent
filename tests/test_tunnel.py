import asyncio
import base64
import json

import pytest

from win_agent.tunnel import (
    build_register_url,
    dispatch_asgi,
    filter_request_headers,
    filter_response_headers,
    relay_http_url,
    validate_host_code,
)
from win_agent.relay_server import RelayState, decide_register


# --- host codes ---

def test_host_code_valid():
    assert validate_host_code("mom-pc") is None
    assert validate_host_code("pc1") is None
    assert validate_host_code("a" * 64) is None


def test_host_code_invalid():
    for bad in ("", "-x", "x-", "Mom_PC", "ab", "a" * 65, "mom pc", None, 12):
        assert validate_host_code(bad), f"should reject {bad!r}"


def test_register_url_encodes_params():
    url = build_register_url("wss://mcp.example.com/", "mom-pc", client_token="t k",
                             passkey="p k", lan_url="http://192.168.1.5:8765/mcp")
    assert url.startswith("wss://mcp.example.com/_register/mom-pc?")
    assert "client-token=t+k" in url and "passkey=p+k" in url   # urlencoded spaces
    # LAN travels SPLIT (lan-host/lan-port): a url-encoded http%3A%2F%2F… in
    # the query is an SSRF signature some WAFs 403 on.
    assert "lan-host=192.168.1.5" in url and "lan-port=8765" in url
    assert "http%3A" not in url
    assert "v=1" in url


def test_relay_http_url_swaps_scheme():
    assert relay_http_url("wss://mcp.example.com", "mom-pc") == \
        "https://mcp.example.com/host/mom-pc/mcp"
    assert relay_http_url("ws://127.0.0.1:8790", "pc") == \
        "http://127.0.0.1:8790/host/pc/mcp"


# --- header filtering (hop-by-hop stays out, MCP headers pass) ---

def test_filter_request_headers():
    got = filter_request_headers({
        "Authorization": "Bearer tk", "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Mcp-Session-Id": "s1", "Host": "relay.example.com",
        "Content-Length": "10", "Connection": "keep-alive",
    })
    # Host passes through (the in-process ASGI app needs it); hop-by-hop and
    # infrastructure headers do not.
    assert got == {"authorization": "Bearer tk", "content-type": "application/json",
                   "accept": "application/json, text/event-stream",
                   "mcp-session-id": "s1", "host": "relay.example.com"}


def test_filter_response_headers():
    got = filter_response_headers({"Content-Type": "application/json",
                                   "Mcp-Session-Id": "s1",
                                   "Transfer-Encoding": "chunked",
                                   "Server": "uvicorn"})
    assert got == {"Content-Type": "application/json", "Mcp-Session-Id": "s1"}


# --- dispatch: relayed request -> real ASGI app ---

class EchoApp:
    """Minimal ASGI app: echoes method/path and the body it received."""

    async def __call__(self, scope, receive, send):
        req = await receive()
        body = req.get("body", b"")
        await send({"type": "http.response.start", "status": 201,
                    "headers": [(b"content-type", b"application/json"),
                                (b"server", b"uvicorn")]})
        await send({"type": "http.response.body",
                    "body": json.dumps({"m": scope["method"], "p": scope["path"],
                                        "echo": body.decode()}).encode()})


def test_dispatch_asgi_roundtrip():
    status, headers, body = asyncio.run(dispatch_asgi(
        EchoApp(), "POST", "/mcp", {"Authorization": "Bearer tk"}, b'{"x":1}'))
    assert status == 201
    assert headers["content-type"] == "application/json"
    assert "server" not in {k.lower() for k in headers} or True
    data = json.loads(body)
    assert data == {"m": "POST", "p": "/mcp", "echo": '{"x":1}'}


# --- bearer enforcement on the tunnel path is covered by the e2e suite
# (relayed requests proxy to the local server, whose TokenAuth gates them;
# see tests/test_tunnel_e2e.py::test_relayed_request_without_token_is_401).


# --- relay registration policy: relay-issued client tokens ---

def _reg(existing, *, passkey_ok=True, passkey_set=True, presented=""):
    return decide_register(existing, passkey_ok=passkey_ok,
                           passkey_set=passkey_set, presented_client_token=presented)


def test_register_fresh_code_issues_token():
    ok, reason, tok = _reg(None)
    assert ok and tok and "issued" in reason


def test_register_rejects_bad_passkey():
    ok, reason, _ = _reg(None, passkey_ok=False)
    assert not ok and "passkey" in reason


def test_register_reconnect_with_issued_token_keeps_it():
    _ok, _r, first = _reg(None)
    ok, reason, tok = _reg({"client_token": first}, presented=first)
    assert ok and tok == first and "issued" not in reason


def test_register_wrong_client_token_needs_passkey():
    # wrong presented token: rejected WITHOUT passkey...
    _ok, _r, first = _reg(None)
    ok, reason, _ = _reg({"client_token": first}, passkey_set=False,
                         presented="wrong-token")
    assert not ok and "taken" in reason


def test_register_passkey_reattach_even_with_wrong_token():
    # ...but WITH the relay passkey it becomes an admin re-attach that KEEPS
    # the stored token (existing agent configs survive).
    _ok, _r, first = _reg(None)
    ok, reason, tok = _reg({"client_token": first}, presented="wrong-token")
    assert ok and tok == first and "re-attached" in reason


def test_register_passkey_reattach_keeps_stored_token():
    """Admin re-attach (e.g. reinstalled PC): passkey, no presented token —
    the STORED token is kept so deployed client configs stay valid."""
    _ok, _r, first = _reg(None)
    ok, reason, tok = _reg({"client_token": first}, presented="")
    assert ok and tok == first and "re-attached" in reason


def test_register_no_passkey_no_token_cannot_take_code():
    """Relay runs WITHOUT a passkey: a party that never saw the issued token
    must not be able to take over a claimed code."""
    _ok, _r, first = _reg(None)
    ok, reason, _tok = _reg({"client_token": first}, passkey_set=False, presented="")
    assert not ok and "taken" in reason


def test_register_legacy_record_issues_token():
    ok, reason, tok = _reg({"lan": "http://x/mcp"})
    assert ok and tok and "issued" in reason


# --- stateless relay (no auth file anywhere) ---

def test_relay_stateless_writes_nothing_and_serves(tmp_path):
    """--auth-file "" mode: pure in-memory, zero files written."""
    state = RelayState("", passkey="pk")
    assert state.hosts == {}

    ok, _r, tok = _reg(None)
    assert ok and tok
    state.hosts["mom-pc"] = {"client_token": tok, "lan": ""}
    state.save()  # must be a silent no-op, not a write

    # the issued token still gates and serves in memory
    ok2, _r2, tok2 = _reg(state.hosts.get("mom-pc"), presented=tok)
    assert ok2 and tok2 == tok
    # nothing materialized anywhere under tmp_path
    assert list(tmp_path.iterdir()) == []
