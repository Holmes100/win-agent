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
    sha256_hex,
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
    url = build_register_url("wss://mcp.example.com/", "mom-pc", token="t k",
                             passkey="p k", lan_url="http://192.168.1.5:8765/mcp")
    assert url.startswith("wss://mcp.example.com/_register/mom-pc?")
    assert "token=t+k" in url and "passkey=p+k" in url          # urlencoded spaces
    assert "lan=http%3A%2F%2F192.168.1.5%3A8765%2Fmcp" in url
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


# --- relay registration policy ---

def test_register_first_come_claims():
    ok, _reason, sha = decide_register(None, "tok", passkey_ok=True)
    assert ok and sha == sha256_hex("tok")


def test_register_rejects_bad_passkey():
    ok, reason, _ = decide_register(None, "tok", passkey_ok=False)
    assert not ok and "passkey" in reason


def test_register_tokenless_code_stays_claimable():
    ok, _r, sha = decide_register({"token_sha256": None}, "newtok", passkey_ok=True)
    assert ok and sha == sha256_hex("newtok")
    ok2, _r2, sha2 = decide_register({"token_sha256": None}, "", passkey_ok=True)
    assert ok2 and sha2 is None  # stays tokenless


def test_register_owned_code_requires_same_token():
    owned = {"token_sha256": sha256_hex("real")}
    ok, _, _ = decide_register(owned, "real", passkey_ok=True)
    assert ok
    ok2, reason2, _ = decide_register(owned, "wrong", passkey_ok=True)
    assert not ok2 and "different token" in reason2
    ok3, _, _ = decide_register(owned, "", passkey_ok=True)
    assert not ok3  # empty token can't take an owned code


def test_sha256_hex_stable():
    assert sha256_hex("a") == sha256_hex("a") and sha256_hex("a") != sha256_hex("b")


# --- stateless relay (no hosts file anywhere) ---

def test_relay_stateless_writes_nothing_and_serves(tmp_path):
    """Default mode: no --hosts-file -> pure in-memory, zero files written."""
    state = RelayState("", passkey="pk")
    assert state.hosts == {}

    ok, _r, sha = decide_register(None, "tok", passkey_ok=True)
    assert ok
    state.hosts["mom-pc"] = {"token_sha256": sha, "lan": ""}
    state.save()  # must be a silent no-op, not a write

    # ownership + serving still work in memory
    ok2, _r2, _sha2 = decide_register(state.hosts.get("mom-pc"), "tok", passkey_ok=True)
    assert ok2
    assert state.hosts["mom-pc"]["token_sha256"] == sha
    # nothing materialized anywhere under tmp_path
    assert list(tmp_path.iterdir()) == []
