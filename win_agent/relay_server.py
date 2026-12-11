"""MCP relay server — run this on a PUBLIC Ubuntu box (VPS).

    pip install win-agent           # or: git clone + pip install .
    win-agent relay --host 127.0.0.1 --port 8790 --passkey CHANGE-ME
    # TLS/domain: put Caddy in front (see deploy/ in the repo) so agents use
    #   https://mcp.example.com/host/<host-code>/mcp

Windows PCs (win-agent --relay ...) connect OUT to ``/_register/<host-code>``
and hold that websocket; MCP clients hit ``/host/<host-code>/...`` and every
request is piped through the registered tunnel as small JSON frames. The relay
never opens anything inbound on the Windows side and never inspects bodies.

Both sides authenticate against credentials that LIVE ON THE RELAY:

- **Machine side**: the relay's ``--passkey`` gates registration. Without it,
  anyone who finds the relay can register unused codes.
- **Client side**: on first registration of a code the relay ISSUES a random
  ``client_token``, stores it in ``--auth-file`` and hands it to the PC in a
  hello frame. The PC adopts that token as its MCP bearer token and shows /
  copies it for the agent's config — one token, checked twice (relay AND PC).
  Clients without it get a 401 from the relay before any traffic is tunneled.

``--auth-file`` persists code -> client-token across relay restarts (default:
~/.win-agent/relay-auth.json). Run with ``--auth-file ""`` for a fully
stateless relay, at the cost of client tokens rotating on every restart (PCs
learn the new one automatically via the hello frame; already-deployed client
configs must then be updated).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime
import hmac
import json
import os
import secrets
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket

from .tunnel import (MAX_BODY, filter_request_headers, filter_response_headers,
                     sha256_hex, validate_host_code)


def _new_client_token() -> str:
    return secrets.token_urlsafe(24)


class RelayState:
    """Registry of host codes + live tunnels + issued client tokens.

    ``auth_file`` persists the code -> client-token mapping (default on; pass
    "" for a fully in-memory relay). Pure logic lives in decide_register.
    """

    def __init__(self, auth_file: str = "", passkey: str = "",
                 req_timeout: float = 3600.0) -> None:
        self.auth_file = auth_file
        self.passkey = passkey
        self.req_timeout = req_timeout
        self.hosts: dict[str, dict[str, Any]] = {}      # code -> {client_token, lan, since}
        self.tunnels: dict[str, WebSocket] = {}         # code -> live ws
        self.pending: dict[str, asyncio.Future] = {}    # req id -> future
        if auth_file:
            self._load()

    def _load(self) -> None:
        try:
            with open(self.auth_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.hosts = {str(k): v for k, v in data.items() if isinstance(v, dict)}
        except FileNotFoundError:
            self.hosts = {}
        except Exception:
            self.hosts = {}

    def save(self) -> None:
        if not self.auth_file:
            return  # stateless mode: nothing to write, ever
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.auth_file)), exist_ok=True)
            tmp = self.auth_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.hosts, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.auth_file)
        except Exception:
            pass  # persistence is best-effort; serving still works in-memory

    def passkey_ok(self, provided: str) -> bool:
        if not self.passkey:
            return True
        return hmac.compare_digest(str(provided or ""), str(self.passkey))

    def register(self, code: str, websocket: WebSocket, client_token: str,
                 lan: str, pc_token_sha256: str = "", pc_name: str = "") -> None:
        self.tunnels[code] = websocket
        rec = self.hosts.setdefault(code, {})
        rec["client_token"] = client_token
        rec["pc_token_sha256"] = pc_token_sha256  # hash only; the PC keeps its secret
        if pc_name:
            rec["pc_name"] = pc_name  # physical-machine anchor (computer name)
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


def decide_register(existing: dict[str, Any] | None, *, passkey_ok: bool,
                    passkey_set: bool, presented_client_token: str
                    ) -> tuple[bool, str, str]:
    """May this PC (re)register the code? Returns (ok, reason, client_token).

    Credentials live on the relay: the passkey (if set) gates registration and
    authorizes admin re-attach; the client_token is ISSUED here at first
    registration, then required from the reconnecting PC (it memorized it) —
    the issued token stays stable so deployed client configs keep working.
    """
    if not passkey_ok:
        return False, "bad relay passkey", ""
    stored = (existing or {}).get("client_token") or ""
    if stored:
        if hmac.compare_digest(stored, presented_client_token or ""):
            return True, "registered", stored
        if passkey_set and passkey_ok:
            # admin re-attach: the passkey outranks everything (a reinstalled
            # PC lost its memorized token; the operator's passkey is the
            # master key). The STORED token is kept, so existing agent
            # configs survive untouched.
            return True, "re-attached via relay passkey", stored
        return False, "host code taken: present its client-token or the relay passkey", ""
    return True, "registered, client token issued", _new_client_token()


def edge_auth_ok(rec: dict[str, Any] | None, presented: str) -> bool:
    """May this request through the relay edge? (data-path anti-freeloading)

    Accepted: the relay-issued client token for this code (its own role:
    keeping freeloaders off the tunnel), OR the PC's own access token — the
    PC is the authority on its own credential, so if it presented that, we
    forward and let the PC be the judge. Codes with neither stored credential
    stay open (legacy state).
    """
    rec = rec or {}
    client_token = rec.get("client_token") or ""
    if client_token and hmac.compare_digest(client_token, presented or ""):
        return True
    pc_sha = rec.get("pc_token_sha256") or ""
    if pc_sha and hmac.compare_digest(pc_sha, sha256_hex(presented or "")):
        return True
    return not client_token and not pc_sha


def resolve_code(hosts: dict[str, dict[str, Any]], desired: str,
                 presented_client_token: str, pc_name: str = ""
                 ) -> tuple[str, str, str]:
    """Map the desired host code to the FINAL code for this machine.

    ``pc_name`` is the requesting machine's (sanitized) computer name — the
    physical-machine anchor that survives OS reinstalls.

    Returns ``(final_code, mode)``:

    - ``same``: the desired code exists and belongs to this machine (its
      client token matches, or it was registered under the same computer
      name) — normal re-registration.
    - ``fresh``: the desired code is free — first registration.
    - ``renamed``: the machine presented a client token that owns ANOTHER
      code — it is renaming; the caller deletes the old entry.
    - ``suffixed``: the desired code is taken by ANOTHER machine — the caller
      assigns the returned, still-free variant (``name-2``, ``-3``, ``-a``…).
    - ``taken``: suffixes exhausted (practically never) — reject.
    """
    existing = hosts.get(desired)
    if existing is not None:
        tok = existing.get("client_token") or ""
        if tok and hmac.compare_digest(tok, presented_client_token or ""):
            return desired, "same", presented_client_token
        stored_pc = existing.get("pc_name") or ""
        if stored_pc and pc_name and stored_pc == pc_name:
            # same PHYSICAL machine coming back with a wiped memory (OS
            # reinstall / deleted runtime state): it keeps its identity and
            # its stored edge token (the PC will re-learn it from hello).
            return desired, "same", tok
    else:
        if presented_client_token:
            for code, rec in hosts.items():
                other = rec.get("client_token") or ""
                if other and hmac.compare_digest(other, presented_client_token):
                    return desired, "renamed", presented_client_token
        return desired, "fresh", ""
    import string
    base = desired
    for i in range(2, 100):
        cand = f"{base}-{i}"
        if cand not in hosts:
            return cand, "suffixed", ""
    for ch in string.ascii_lowercase:
        cand = f"{base}-{ch}"
        if cand not in hosts:
            return cand, "suffixed", ""
    return desired, "taken", ""


def _code_owned_by(hosts: dict[str, dict[str, Any]],
                   presented_client_token: str) -> str | None:
    for code, rec in hosts.items():
        tok = rec.get("client_token") or ""
        if tok and hmac.compare_digest(tok, presented_client_token or ""):
            return code
    return None


async def ws_register(websocket: WebSocket) -> None:
    code = websocket.path_params.get("code", "")
    state: RelayState = websocket.app.state.relay
    if validate_host_code(code):
        with contextlib.suppress(Exception):
            await websocket.close(code=1008, reason="bad host code")
        return
    qp = websocket.query_params
    presented = qp.get("client-token", "")
    if os.environ.get("WIN_AGENT_RELAY_DEBUG"):
        print(f"[relay][dbg] register '{code}': presented={'yes' if presented else 'no'} "
              f"passkey_ok={state.passkey_ok(qp.get('passkey', ''))} "
              f"passkey_set={bool(state.passkey)} "
              f"known_codes={sorted(state.hosts)}")

    # Resolve the final code: keep / fresh / rename / auto-suffix on collision.
    pc_name = qp.get("pc-name", "")
    final, mode, effective_token = resolve_code(
        state.hosts, code, presented, pc_name=pc_name)
    if os.environ.get("WIN_AGENT_RELAY_DEBUG"):
        print(f"[relay][dbg] resolved '{code}' -> '{final}' mode={mode}")
    if mode == "taken":
        with contextlib.suppress(Exception):
            await websocket.close(code=1008, reason="no free variants of this code")
        print(f"[relay] rejected '{code}': no free variants")
        return

    existing = state.hosts.get(final)
    ok, reason, client_token = decide_register(
        existing,
        passkey_ok=state.passkey_ok(qp.get("passkey", "")),
        passkey_set=bool(state.passkey),
        presented_client_token=effective_token)
    if os.environ.get("WIN_AGENT_RELAY_DEBUG"):
        print(f"[relay][dbg] decide ok={ok} reason={reason!r} "
              f"token={client_token[:8]}...")
    if not ok:
        with contextlib.suppress(Exception):
            await websocket.close(code=1008, reason=reason)
        print(f"[relay] rejected '{code}': {reason}")
        return

    if mode == "renamed":
        old_code = _code_owned_by(state.hosts, presented)
        if old_code and old_code != final:
            state.hosts.pop(old_code, None)
            state.save()
            print(f"[relay] '{old_code}' renamed to '{final}'")
        client_token = effective_token  # keep the SAME edge credential across rename

    await websocket.accept()
    pc_token_sha = sha256_hex(qp.get("pc-token", "")) if qp.get("pc-token") else ""
    lan = qp.get("lan", "")
    if qp.get("lan-host"):
        lan = f"http://{qp.get('lan-host')}:{qp.get('lan-port') or 80}/mcp"
    state.register(final, websocket, client_token, lan,
                   pc_token_sha256=pc_token_sha, pc_name=pc_name)
    # Hand the issued client token to the PC — it adopts this as its MCP
    # bearer token and surfaces it for the agent's config ("copy connect
    # info"). The final CODE travels too: on collision the PC may have been
    # assigned `name-2` and must persist that.
    with contextlib.suppress(Exception):
        await websocket.send_text(json.dumps(
            {"t": "hello", "code": final, "client-token": client_token}))
    print(f"[relay] '{final}' connected ({mode}: {reason})")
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
        state.unregister(final, websocket)
        print(f"[relay] '{final}' disconnected")


def _request_token_ok(request: Request, expected: str) -> tuple[bool, bool]:
    """Is the client authorized for this code? Returns (ok, via_query)."""
    auth = request.headers.get("authorization", "")
    if auth and hmac.compare_digest(auth, f"Bearer {expected}"):
        return True, False
    tok = request.query_params.get("token", "")
    if tok and hmac.compare_digest(tok, expected):
        return True, True
    return False, False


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
    sub = request.path_params.get("path", "").rstrip("/")
    state: RelayState = request.app.state.relay
    ws = state.tunnels.get(code)
    if ws is None:
        return JSONResponse({"error": f"host '{code}' not connected"},
                            status_code=503,
                            headers={"Retry-After": "5"})
    if not sub:
        return JSONResponse({"error": "use /host/<code>/mcp (see /host/<code>/info)"},
                            status_code=404)

    # Client authentication: the relay checks the token IT issued for this
    # code before any traffic is tunneled. The PC checks the same token again
    # end-to-end — one credential, enforced on both hops.
    expected = (state.hosts.get(code) or {}).get("client_token") or ""
    if expected:
        ok, via_query = _request_token_ok(request, expected)
        if not ok:
            # also accept the PC's own access token at the edge (its hash was
            # registered) — the PC stays the authority on its credential.
            presented = request.headers.get("authorization", "")
            if presented.startswith("Bearer "):
                presented = presented[len("Bearer "):]
            else:
                presented = request.query_params.get("token", "")
            ok = edge_auth_ok(state.hosts.get(code), presented)
            via_query = bool(request.query_params.get("token"))
        if not ok:
            return JSONResponse({"error": "unauthorized: missing or wrong client token"},
                                status_code=401,
                                headers={"WWW-Authenticate": "Bearer"})
    body = await request.body()
    if len(body) > MAX_BODY:
        return JSONResponse({"error": "body too large"}, status_code=413)

    headers = filter_request_headers(dict(request.headers))
    if expected and via_query and "authorization" not in headers:
        # ?token= convenience auth: give the PC a proper header so its own
        # end-to-end check passes too.
        headers["authorization"] = f"Bearer {expected}"

    rid = os.urandom(8).hex()
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    state.pending[rid] = fut
    frame = {"t": "req", "id": rid, "m": request.method,
             "p": "/" + sub, "h": headers,
             "b": base64.b64encode(body).decode()}
    try:
        await ws.send_text(json.dumps(frame))
    except Exception:
        state.pending.pop(rid, None)
        return JSONResponse({"error": "tunnel closed"}, status_code=503)
    try:
        status, resp_headers, resp_body = await asyncio.wait_for(fut, timeout=state.req_timeout)
    except asyncio.TimeoutError:
        state.pending.pop(rid, None)
        return JSONResponse({"error": "relay timeout (agent did not answer)"},
                            status_code=504)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": f"tunnel error: {e}"}, status_code=502)
    return Response(resp_body, status_code=status,
                    headers=filter_response_headers(resp_headers))


async def healthz(request: Request) -> Response:
    state: RelayState = request.app.state.relay
    return JSONResponse({"status": "ok",
                         "hosts": sorted(state.tunnels.keys())})


def build_relay_app(state: RelayState) -> Starlette:
    app = Starlette(
        routes=[
            WebSocketRoute("/_register/{code}", ws_register),
            Route("/host/{code}/info", host_info, methods=["GET"]),
            Route("/host/{code}/{path:path}", forward,
                  methods=["GET", "POST", "DELETE", "PUT", "PATCH", "OPTIONS"]),
            Route("/healthz", healthz, methods=["GET"]),
        ],
    )
    app.state.relay = state
    return app


def serve_relay(host: str = "127.0.0.1", port: int = 8790, auth_file: str = "",
                passkey: str = "", req_timeout: float = 3600.0) -> None:
    import uvicorn

    auth_file = auth_file if auth_file is not None and auth_file != "" else os.path.join(
        os.path.expanduser("~"), ".win-agent", "relay-auth.json")
    state = RelayState(auth_file, passkey=passkey, req_timeout=req_timeout)
    app = build_relay_app(state)
    print("=" * 64)
    print("  win-agent relay (run on a public Ubuntu box)")
    print(f"  listening:  http://{host}:{port}  (put Caddy/nginx in front for TLS)")
    if auth_file:
        print(f"  auth file:  {auth_file}  ({len(state.hosts)} known codes; "
              "client tokens persist here)")
    else:
        print("  auth file:  none (stateless; client tokens rotate on restart!)")
    print(f"  passkey:    {'set' if passkey else 'NOT set — anyone can register codes!'}")
    print("  machines connect: wss://<this-host>/_register/<host-code>")
    print("  clients use:      https://<this-host>/host/<host-code>/mcp "
          "+ Bearer <client-token>")
    print("=" * 64)
    uvicorn.run(app, host=host, port=port, log_level="info")
