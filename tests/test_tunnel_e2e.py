"""End-to-end: relay (uvicorn) + outbound tunnel client + official MCP client.

Covers the two-credential model:

- PC token (--token)      = the ACCESS credential, checked by the PC.
- Relay client token      = the EDGE credential (anti-freeloading), issued by
                            the relay, checked by the relay before tunneling.

A client presenting the PC token passes BOTH hops (the relay accepts a code's
registered pc-token at its edge too). A client presenting only the relay's
issued token passes the edge but is rejected by a PC that verifies access.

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
PC_TOKEN = "e2e-pc-access-token"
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
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}{health_path}", timeout=1) as r:
                if r.status == 200:
                    return server
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("server did not become healthy")


def _start_relay(tmp_path):
    port = _free_port()
    state = RelayState(str(tmp_path / "relay-auth.json"), passkey=PASSKEY,
                       req_timeout=30)
    server = _run_uvicorn(build_relay_app(state), port, "/healthz")
    return server, port


def _start_agent(relay_port: int, tmp_path, issued: dict,
                 pc_token: str | None = PC_TOKEN, no_auth: bool = False,
                 prev_edge: str = ""):
    local_port = _free_port()
    audit = AuditLog(str(tmp_path / f"audit-{local_port}.jsonl"))
    app, _t = build_app(
        pc_token, audit, "127.0.0.1", local_port, "127.0.0.1",
        relay=f"ws://127.0.0.1:{relay_port}", host_code=CODE,
        relay_passkey=PASSKEY, req_timeout=30,
        relay_client_token=prev_edge,
        on_client_token=lambda tok: issued.update(token=tok),
        no_auth=no_auth)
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


def _status_for(token: str | None, relay_port: int) -> int:
    """Official MCP client flow; return HTTP-ish verdict (200 or 401)."""
    async def client():
        url = f"http://127.0.0.1:{relay_port}/host/{CODE}/mcp"
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            async with streamablehttp_client(url, headers=headers) as (read, write, _sid):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    result = await session.call_tool("get_pending_reboot", {})
                    assert result.structuredContent["reboot_pending"] in (True, False)
                    return 200, len(tools.tools)
        except Exception:
            return 401, 0

    status, n = asyncio.run(client())
    return status, n


def test_pc_token_works_end_to_end_and_edge_accepts_it(tmp_path):
    """The PC's own --token is THE credential: it passes the relay edge (its
    hash was registered) AND the PC check. Official client, full session."""
    relay_server, relay_port = _start_relay(tmp_path)
    try:
        issued: dict = {}
        agent_server, local_port = _start_agent(relay_port, tmp_path, issued)
        try:
            info = _wait_connected(relay_port)
            assert info["lan_url"] == f"http://127.0.0.1:{local_port}/mcp"
            tok = _wait_issued(issued)
            assert tok != PC_TOKEN  # distinct credentials, distinct roles
            stored = json.load(open(tmp_path / "relay-auth.json", encoding="utf-8"))
            rec = stored[CODE]
            assert rec["client_token"] == tok
            assert "pc_token_sha256" in rec  # hash only, never the secret

            status, ntools = _status_for(PC_TOKEN, relay_port)
            assert status == 200 and ntools >= 30
        finally:
            agent_server.should_exit = True
    finally:
        relay_server.should_exit = True


def test_relay_issued_token_alone_is_rejected_by_verifying_pc(tmp_path):
    """The issued token passes the edge (anti-freeload gate) but a PC that
    verifies access rejects it — the PC token is the access credential."""
    relay_server, relay_port = _start_relay(tmp_path)
    try:
        issued: dict = {}
        agent_server, _local = _start_agent(relay_port, tmp_path, issued)
        try:
            _wait_connected(relay_port)
            _wait_issued(issued)
            status, _ = _status_for(issued["token"], relay_port)
            assert status == 401
        finally:
            agent_server.should_exit = True
    finally:
        relay_server.should_exit = True


def test_no_auth_pc_accepts_edge_token(tmp_path):
    """--no-auth PC: the relay's edge token is the ONLY gate; LAN URL needs
    no auth at all (covered by design — the edge check is what's testable)."""
    relay_server, relay_port = _start_relay(tmp_path)
    try:
        issued: dict = {}
        agent_server, _local = _start_agent(relay_port, tmp_path, issued,
                                            pc_token=None, no_auth=True)
        try:
            _wait_connected(relay_port)
            tok = _wait_issued(issued)
            status, ntools = _status_for(tok, relay_port)
            assert status == 200 and ntools >= 30
        finally:
            agent_server.should_exit = True
    finally:
        relay_server.should_exit = True


def test_pc_restart_reuses_issued_edge_token(tmp_path):
    """Restart: PC re-presents the memorized edge token; the issued client
    token stays stable so client configs don't churn."""
    relay_server, relay_port = _start_relay(tmp_path)
    try:
        issued: dict = {}
        agent_server, _local = _start_agent(relay_port, tmp_path, issued)
        try:
            _wait_connected(relay_port)
            tok = _wait_issued(issued)
        finally:
            agent_server.should_exit = True
        time.sleep(0.5)

        issued2: dict = {}
        agent2, _local2 = _start_agent(relay_port, tmp_path, issued2,
                                       prev_edge=tok)
        try:
            _wait_connected(relay_port)
            tok2 = _wait_issued(issued2)
            assert tok2 == tok
        finally:
            agent2.should_exit = True
    finally:
        relay_server.should_exit = True
