"""MCP relay server — run this on a PUBLIC Ubuntu box (VPS).

    pip install win-agent           # or: git clone + pip install .
    win-agent relay --host 127.0.0.1 --port 8790
    # TLS/domain: put Caddy in front (see deploy/ in the repo) so agents use
    #   https://mcp.example.com/host/<host-code>/mcp

Windows PCs (win-agent --relay ...) connect OUT to ``/_register/<host-code>``
and hold that websocket; MCP clients hit ``/host/<host-code>/...`` and every
request is piped through the registered tunnel as small JSON frames. The relay
never opens anything inbound on the Windows side and never inspects bodies.

No config files: with no ``--hosts-file`` the relay is fully stateless (codes
live in memory; PCs reconnect and re-claim their codes within seconds of a
relay restart). Pass ``--hosts-file <path>`` only if you want code ownership
to survive restarts even while a PC is offline. A code may be registered with
an optional owner token; once owned, re-registering requires that token.

Auth model (unchanged end-to-end): the relay forwards ``Authorization`` as-is,
so the MCP bearer token configured on the Windows side still applies — use one
or don't, same as on the LAN. On top of that the relay can require its own
``--passkey`` for registrations so strangers can't squat codes on your VPS.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime
import hmac
import json
import os
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket

from .tunnel import MAX_BODY, filter_request_headers, filter_response_headers, sha256_hex, validate_host_code


class RelayState:
    """Registry of host codes + live tunnels. Pure logic lives in decide_register.

    ``hosts_file`` is OPTIONAL (default: none). Stateless mode keeps everything
    in memory — no file is ever written. Host-code ownership then survives
    reconnects but not relay restarts: after a restart the real PC simply
    re-registers (its tunnel client reconnects automatically within seconds),
    so in practice codes stay with their machines. Pass ``--hosts-file`` only
    if you want ownership to survive relay restarts even when the PC is offline
    during the restart.
    """

    def __init__(self, hosts_file: str = "", passkey: str = "",
                 req_timeout: float = 3600.0) -> None:
        self.hosts_file = hosts_file
        self.passkey = passkey
        self.req_timeout = req_timeout
        self.hosts: dict[str, dict[str, Any]] = {}      # code -> {token_sha256, lan, since}
        self.tunnels: dict[str, WebSocket] = {}         # code -> live ws
        self.pending: dict[str, asyncio.Future] = {}    # req id -> future
        if hosts_file:
            self._load()

    def _load(self) -> None:
        try:
            with open(self.hosts_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.hosts = {str(k): v for k, v in data.items() if isinstance(v, dict)}
        except FileNotFoundError:
            self.hosts = {}
        except Exception:
            self.hosts = {}

    def save(self) -> None:
        if not self.hosts_file:
            return  # stateless mode: nothing to write, ever
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.hosts_file)), exist_ok=True)
            tmp = self.hosts_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.hosts, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.hosts_file)
        except Exception:
            pass  # persistence is best-effort; serving still works in-memory

    def passkey_ok(self, provided: str) -> bool:
        if not self.passkey:
            return True
        return hmac.compare_digest(str(provided or ""), str(self.passkey))

    def register(self, code: str, websocket: WebSocket, token_sha: str | None,
                 lan: str) -> None:
        old = self.tunnels.get(code)
        if old is not None and old is not websocket:
            with contextlib.suppress(Exception):
                pass  # old socket dropped below when its receive loop ends
        self.tunnels[code] = websocket
        rec = self.hosts.setdefault(code, {})
        if token_sha:
            rec["token_sha256"] = token_sha
        rec["lan"] = lan
        rec["since"] = datetime.datetime.now().isoformat(timespec="seconds")
        self.save()

    def unregister(self, code: str, websocket: WebSocket) -> None:
        if self.tunnels.get(code) is websocket:
            self.tunnels.pop(code, None)

    def resolve(self, rid: str, frame: dict[str, Any]) -> None:
        fut = self.pending.pop(rid, None)
        if fut and not fut.done():
            try:
                fut.set_result((int(frame.get("s") or 502),
                                dict(frame.get("h") or {}),
                                base64.b64decode(frame.get("b") or "")))
            except Exception as e:  # noqa: BLE001 — never crash the reader loop
                fut.set_exception(e)


def decide_register(existing: dict[str, Any] | None, token: str, passkey_ok: bool
                    ) -> tuple[bool, str, str | None]:
    """Can this registration proceed? Returns (ok, reason, token_sha_to_store).

    Rules: a relay passkey (if set) gates everything; a host code is claimed
    by the first registration, and once claimed (token stored) every later
    registration must present the same token. Tokenless codes stay claimable.
    """
    if not passkey_ok:
        return False, "bad relay passkey", None
    sha = sha256_hex(token) if token else None
    if not existing:
        return True, "registered", sha
    owned = existing.get("token_sha256")
    if not owned:
        return True, "claimed code (now token-protected)" if sha else "registered", sha
    if hmac.compare_digest(str(owned), sha or ""):
        return True, "registered", sha
    return False, "host code already registered with a different token", None


async def ws_register(websocket: WebSocket) -> None:
    code = websocket.path_params.get("code", "")
    state: RelayState = websocket.app.state.relay
    if validate_host_code(code):
        with contextlib.suppress(Exception):
            await websocket.close(code=1008, reason="bad host code")
        return
    qp = websocket.query_params
    ok, reason, sha = decide_register(state.hosts.get(code),
                                      qp.get("token", ""),
                                      state.passkey_ok(qp.get("passkey", "")))
    if not ok:
        with contextlib.suppress(Exception):
            await websocket.close(code=1008, reason=reason)
        print(f"[relay] rejected '{code}': {reason}")
        return
    await websocket.accept()
    state.register(code, websocket, sha, qp.get("lan", ""))
    print(f"[relay] '{code}' connected ({reason})")
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if frame.get("t") == "res" and frame.get("id"):
                state.resolve(str(frame["id"]), frame)
    except Exception:
        pass  # disconnect of any kind
    finally:
        state.unregister(code, websocket)
        print(f"[relay] '{code}' disconnected")


async def host_info(request: Request) -> Response:
    code = request.path_params.get("code", "")
    state: RelayState = request.app.state.relay
    rec = state.hosts.get(code) or {}
    return JSONResponse({
        "code": code,
        "connected": code in state.tunnels,
        "lan_url": rec.get("lan") or None,
        "since": rec.get("since") or None,
        "hint": "try lan_url first when on the same network; "
                "else use /host/%s/mcp here" % code,
    })


async def forward(request: Request) -> Response:
    code = request.path_params.get("code", "")
    sub = request.path_params.get("path", "")
    state: RelayState = request.app.state.relay
    ws = state.tunnels.get(code)
    if ws is None:
        return JSONResponse({"error": f"host '{code}' not connected"},
                            status_code=503,
                            headers={"Retry-After": "5"})
    if not sub:
        return JSONResponse({"error": "use /host/<code>/mcp (see /host/<code>/info)"},
                            status_code=404)
    body = await request.body()
    if len(body) > MAX_BODY:
        return JSONResponse({"error": "body too large"}, status_code=413)
    rid = os.urandom(8).hex()
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    state.pending[rid] = fut
    frame = {"t": "req", "id": rid, "m": request.method,
             "p": "/" + sub, "h": filter_request_headers(dict(request.headers)),
             "b": base64.b64encode(body).decode()}
    try:
        await ws.send_text(json.dumps(frame))
    except Exception:
        state.pending.pop(rid, None)
        return JSONResponse({"error": "tunnel closed"}, status_code=503)
    try:
        status, headers, resp_body = await asyncio.wait_for(fut, timeout=state.req_timeout)
    except asyncio.TimeoutError:
        state.pending.pop(rid, None)
        return JSONResponse({"error": "relay timeout (agent did not answer)"},
                            status_code=504)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": f"tunnel error: {e}"}, status_code=502)
    return Response(resp_body, status_code=status,
                    headers=filter_response_headers(headers))


async def healthz(request: Request) -> Response:
    state: RelayState = request.app.state.relay
    return JSONResponse({"status": "ok",
                         "hosts": sorted(state.tunnels.keys())})


def build_relay_app(state: RelayState) -> Starlette:
    app = Starlette(routes=[
        WebSocketRoute("/_register/{code}", ws_register),
        Route("/host/{code}/info", host_info, methods=["GET"]),
        Route("/host/{code}/{path:path}", forward,
              methods=["GET", "POST", "DELETE", "PUT", "PATCH", "OPTIONS"]),
        Route("/healthz", healthz, methods=["GET"]),
    ])
    app.state.relay = state
    return app


def serve_relay(host: str = "127.0.0.1", port: int = 8790, hosts_file: str = "",
                passkey: str = "", req_timeout: float = 3600.0) -> None:
    import uvicorn

    state = RelayState(hosts_file, passkey=passkey, req_timeout=req_timeout)
    app = build_relay_app(state)
    print("=" * 64)
    print("  win-agent relay (run on a public Ubuntu box)")
    print(f"  listening:  http://{host}:{port}  (put Caddy/nginx in front for TLS)")
    if hosts_file:
        print(f"  hosts file: {hosts_file}  ({len(state.hosts)} known host codes)")
    else:
        print("  hosts file: none (in-memory; PCs re-claim codes on reconnect)")
    print(f"  passkey:    {'set' if passkey else 'NOT set — anyone can register codes!'}")
    print("  agents connect:  wss://<this-host>/_register/<host-code>")
    print("  clients use:     https://<this-host>/host/<host-code>/mcp")
    print("=" * 64)
    uvicorn.run(app, host=host, port=port, log_level="info")
