"""End-to-end: relay (uvicorn) + outbound tunnel client + official MCP client.

Spins up the real relay app on 127.0.0.1, then boots the REAL win-agent server
assembly (build_app with relay=... — the same wiring production uses, tunnel
driven from the uvicorn lifespan, proxying to the local listener), and drives
the whole chain with the official MCP streamable-http client: initialize,
list_tools, call_tool. This is the exact code path a public Ubuntu relay
serves (minus TLS, which is Caddy/nginx's job in production).

Skipped when ``websockets`` or ``mcp`` aren't installed.
"""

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
TOKEN = "e2e-token"
PASSKEY = "e2e-passkey"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _run_uvicorn(app, port: int, health_path: str, health_port: int | None = None):
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                           log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{health_port or port}{health_path}", timeout=1) as r:
                if r.status == 200:
                    return server
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("server did not become healthy")


def _start_agent(relay_port: int, tmp_path):
    """Boot the production server assembly (build_app + uvicorn) on its own port."""
    local_port = _free_port()
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    app, token = build_app(TOKEN, audit, "127.0.0.1", local_port, "127.0.0.1",
                           relay=f"ws://127.0.0.1:{relay_port}", host_code=CODE,
                           relay_passkey=PASSKEY, req_timeout=30)
    assert token == TOKEN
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


def test_full_chain_via_relay(tmp_path):
    relay_port = _free_port()
    state = RelayState(str(tmp_path / "hosts.json"), passkey=PASSKEY, req_timeout=30)
    relay_server = _run_uvicorn(build_relay_app(state), relay_port, "/healthz")
    try:
        agent_server, local_port = _start_agent(relay_port, tmp_path)
        try:
            info = _wait_connected(relay_port)
            assert info["code"] == CODE
            assert info["lan_url"] == f"http://127.0.0.1:{local_port}/mcp"

            async def client():
                url = f"http://127.0.0.1:{relay_port}/host/{CODE}/mcp"
                headers = {"Authorization": f"Bearer {TOKEN}"}
                async with streamablehttp_client(url, headers=headers) as (read, write, _sid):
                    async with ClientSession(read, write) as session:
                        init = await session.initialize()
                        assert init.serverInfo.name == "win-agent"
                        tools = await session.list_tools()
                        names = [t.name for t in tools.tools]
                        assert "get_pending_reboot" in names and "reset_winsock" in names
                        result = await session.call_tool(
                            "get_pending_reboot", {})
                        assert result.structuredContent["reboot_pending"] in (True, False)

            asyncio_run(client())
        finally:
            agent_server.should_exit = True
    finally:
        relay_server.should_exit = True


def test_relayed_request_without_token_is_401(tmp_path):
    """TokenAuth must hold on the relay path exactly like on the LAN."""
    relay_port = _free_port()
    state = RelayState(str(tmp_path / "hosts.json"), passkey=PASSKEY, req_timeout=30)
    relay_server = _run_uvicorn(build_relay_app(state), relay_port, "/healthz")
    try:
        agent_server, _local = _start_agent(relay_port, tmp_path)
        try:
            _wait_connected(relay_port)
            req = urllib.request.Request(
                f"http://127.0.0.1:{relay_port}/host/{CODE}/mcp", method="POST",
                data=b"{}", headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    status = r.status
            except urllib.error.HTTPError as e:
                status = e.code
            assert status == 401
        finally:
            agent_server.should_exit = True
    finally:
        relay_server.should_exit = True


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)
