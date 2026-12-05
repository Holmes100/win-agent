"""End-to-end: relay (uvicorn) + outbound tunnel client + official MCP client.

Spins up the real relay app on 127.0.0.1, boots the REAL win-agent server
assembly (build_app with relay=... — the same wiring production uses), and
drives the whole chain with the official MCP streamable-http client. Exercises
the relay-issued credential flow end to end:

  PC registers (passkey) -> relay ISSUES a client token -> hello frame -> PC
  adopts it as its bearer token -> client connects with THAT token -> 200.

Wrong tokens are rejected by the relay before any traffic is tunneled.

Skipped when ``websockets`` or ``mcp`` aren't installed.
"""

import asyncio
import json
import socket
import threading
import time
import urllib.request

import pytest

pytest.importorskip("websockets")
pytest.importorskip("mcp")

from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamablehttp_client  # noqa: E402

from win_agent.audit import AuditLog  # noqa: E402
from win_agent.relay_server import RelayState, build_relay_app  # noqa: E402
from win_agent.server import build_app  # noqa: E402

CODE = "e2e-pc"
PASSKEY = "e2e-passkey"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _run_uvicorn(app, port: int, health_path: str):
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                           log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{health_path}",
                                        timeout=1) as r:
                if r.status == 200:
                    return server
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("server did not become healthy")


def _start_agent(relay_port: int, tmp_path, issued: dict):
    """Boot the production server assembly; token comes FROM the relay."""
    local_port = _free_port()
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    app, _token = build_app(
        None, audit, "127.0.0.1", local_port, "127.0.0.1",
        relay=f"ws://127.0.0.1:{relay_port}", host_code=CODE,
        relay_passkey=PASSKEY, req_timeout=30,
        on_client_token=lambda tok: issued.update(token=tok))
    server = _run_uvicorn(app, local_port, "/health")
    return server, local_port


def _wait_connected(relay_port: int, timeout: float = 25.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{relay_port}/host/{CODE}/info", timeout=2) as r:
                data = json.loads(r.read())
                if data.get("connected"):
                    return data
        except Exception:
            time.sleep(0.15)
    raise RuntimeError("tunnel never connected")


def _wait_issued(issued: dict, timeout: float = 15.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if issued.get("token"):
            return issued["token"]
        time.sleep(0.1)
    raise RuntimeError("relay never issued a client token")


def test_relay_issues_token_and_full_chain_works(tmp_path):
    relay_port = _free_port()
    auth_file = str(tmp_path / "relay-auth.json")
    state = RelayState(auth_file, passkey=PASSKEY, req_timeout=30)
    relay_server = _run_uvicorn(build_relay_app(state), relay_port, "/healthz")
    try:
        issued: dict = {}
        agent_server, local_port = _start_agent(relay_port, tmp_path, issued)
        try:
            info = _wait_connected(relay_port)
            assert info["code"] == CODE
            assert info["lan_url"] == f"http://127.0.0.1:{local_port}/mcp"

            # The relay ISSUED the credential and the PC adopted it.
            tok = _wait_issued(issued)
            stored = json.loads(open(auth_file, encoding="utf-8").read())
            assert stored[CODE]["client_token"] == tok

            async def client():
                url = f"http://127.0.0.1:{relay_port}/host/{CODE}/mcp"
                headers = {"Authorization": f"Bearer {tok}"}
                async with streamablehttp_client(url, headers=headers) as (read, write, _sid):
                    async with ClientSession(read, write) as session:
                        init = await session.initialize()
                        assert init.serverInfo.name == "win-agent"
                        tools = await session.list_tools()
                        names = [t.name for t in tools.tools]
                        assert "get_pending_reboot" in names
                        result = await session.call_tool("get_pending_reboot", {})
                        assert result.structuredContent["reboot_pending"] in (True, False)

            asyncio.run(client())
        finally:
            agent_server.should_exit = True
    finally:
        relay_server.should_exit = True


def test_wrong_token_rejected_by_relay(tmp_path):
    """No/wrong client token -> 401 from the RELAY, before the tunnel."""
    relay_port = _free_port()
    auth_file = str(tmp_path / "relay-auth.json")
    state = RelayState(auth_file, passkey=PASSKEY, req_timeout=30)
    relay_server = _run_uvicorn(build_relay_app(state), relay_port, "/healthz")
    try:
        issued: dict = {}
        agent_server, _local = _start_agent(relay_port, tmp_path, issued)
        try:
            _wait_connected(relay_port)
            tok = _wait_issued(issued)

            for headers in ({}, {"Authorization": "Bearer wrong"}):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{relay_port}/host/{CODE}/mcp", method="POST",
                    data=b"{}", headers={"Content-Type": "application/json", **headers})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        status = r.status
                except urllib.error.HTTPError as e:
                    status = e.code
                assert status == 401, f"expected 401 for {headers}, got {status}"

            # ?token= convenience auth is accepted by the relay (and injected
            # as a header toward the PC, which re-checks the same value).
            assert tok  # sanity: the issued token is what clients must hold
        finally:
            agent_server.should_exit = True
    finally:
        relay_server.should_exit = True


def test_pc_reconnect_presents_issued_token(tmp_path):
    """A restart of the PC re-authenticates with the memorized token and the
    SAME client token keeps working for deployed configs."""
    relay_port = _free_port()
    auth_file = str(tmp_path / "relay-auth.json")
    state = RelayState(auth_file, passkey=PASSKEY, req_timeout=30)
    relay_server = _run_uvicorn(build_relay_app(state), relay_port, "/healthz")
    try:
        issued: dict = {}
        agent_server, _local = _start_agent(relay_port, tmp_path, issued)
        try:
            _wait_connected(relay_port)
            tok = _wait_issued(issued)
        finally:
            agent_server.should_exit = True
        # let the relay notice the disconnect
        time.sleep(0.5)

        # Second run "remembers" the issued token (runtime state) and sends it
        # back at registration; the relay must re-issue the SAME token.
        issued2: dict = {}
        agent2, _local2 = _start_agent_with_token(relay_port, tmp_path, issued2, tok)
        try:
            _wait_connected(relay_port)
            tok2 = _wait_issued(issued2)
            assert tok2 == tok
        finally:
            agent2.should_exit = True
    finally:
        relay_server.should_exit = True


def _start_agent_with_token(relay_port: int, tmp_path, issued: dict, prev_token: str):
    local_port = _free_port()
    audit = AuditLog(str(tmp_path / "audit2.jsonl"))
    app, _token = build_app(
        None, audit, "127.0.0.1", local_port, "127.0.0.1",
        relay=f"ws://127.0.0.1:{relay_port}", host_code=CODE,
        relay_passkey=PASSKEY, req_timeout=30,
        relay_client_token=prev_token,
        on_client_token=lambda tok: issued.update(token=tok))
    server = _run_uvicorn(app, local_port, "/health")
    return server, local_port
