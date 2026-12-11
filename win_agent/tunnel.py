"""Tunnel client: publish this win-agent through a public relay (NAT traversal).

A Windows PC is usually behind NAT — no public IP, no inbound port. Instead of
opening one, this client makes a single OUTBOUND websocket connection to a
relay (:mod:`win_agent.relay_server`, running on a public Ubuntu box) under a
fixed ``host code``. MCP clients then talk to ``https://<relay>/host/<code>/mcp``;
the relay pipes each HTTP request through that websocket, and we answer by
dispatching to the in-process FastMCP ASGI app. Nothing inbound is opened.

``Authorization`` and ``Mcp-Session-Id`` headers are forwarded untouched, so
the MCP bearer-token model is exactly the same over the relay as on the LAN —
present if you set a token, absent if you didn't.

Wire format (JSON text frames over the register websocket):
    relay -> agent: {"t":"req","id":..,"m":"POST","p":"/mcp","h":{...},"b":"<base64 body>"}
    agent -> relay: {"t":"res","id":..,"s":200,"h":{...},"b":"<base64 body>"}
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import sys
from typing import Any, AsyncIterator, Callable
from urllib.parse import quote, urlencode

HOST_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")

# Request/response bodies through the tunnel. MCP payloads are small; the cap
# exists so a misbehaving peer can't OOM either end.
MAX_BODY = 8 * 1024 * 1024

# Hop-by-hop / infrastructure headers never cross the tunnel; the MCP-relevant
# ones (auth, session id, content negotiation) do.
_REQUEST_HEADERS = {"authorization", "content-type", "accept", "mcp-session-id",
                    "last-event-id", "x-forwarded-for", "x-forwarded-proto", "host"}
_RESPONSE_HEADERS = {"content-type", "mcp-session-id", "cache-control"}


def validate_host_code(code: str) -> str | None:
    """Return an error string for a bad host code, else None."""
    if not isinstance(code, str) or not HOST_CODE_RE.match(code):
        return ("host code must be 3-64 chars: lowercase letters, digits, hyphens; "
                "no leading/trailing hyphen (got %r)" % (code,))
    return None


def sanitize_host_name(name: str) -> str:
    """Machine name -> valid host code: lowercase, non-[a-z0-9-] collapsed to
    '-', trimmed. Falls back to 'pc' + a short hash when nothing survives
    (e.g. a non-Latin name like 我的电脑)."""
    import hashlib
    s = (name or "").strip().lower()
    out = re.sub(r"[^a-z0-9-]+", "-", s)
    out = re.sub(r"-{2,}", "-", out).strip("-")
    if len(out) < 3:
        out = "pc-" + hashlib.sha1((name or "").encode("utf-8")).hexdigest()[:6]
    return out[:64]


def default_host_code() -> str:
    """This machine's default host code: its (sanitized) computer name."""
    import socket
    return sanitize_host_name(socket.gethostname())


def sha256_hex(text: str) -> str:
    import hashlib
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def build_register_url(relay: str, code: str, client_token: str = "",
                       passkey: str = "", lan_url: str = "",
                       pc_token: str = "", pc_name: str = "") -> str:
    """The websocket URL the PC connects out on: /_register/<code>?params.

    ``client_token`` is the token a previous run of this PC received from the
    relay (hello frame) and memorized — presenting it re-authenticates the
    machine to its code. ``pc_token`` is this PC's OWN access credential
    (--token): the relay stores only its hash and accepts it at the edge too,
    so one credential works on LAN and through the relay. ``relay`` is like
    ``wss://mcp.example.com``.
    """
    relay = (relay or "").rstrip("/")
    params = {"v": "1"}
    if client_token:
        params["client-token"] = client_token
    if pc_token:
        params["pc-token"] = pc_token
    if pc_name:
        params["pc-name"] = pc_name
    if passkey:
        params["passkey"] = passkey
    if lan_url:
        # split, NOT url-encoded whole: an encoded "http%3A%2F%2F..." in the
        # query is a classic SSRF signature that WAFs (nginx/NPM block-
        # exploits, cloud gateways) 403 on. LAN URL is always http://host:port/mcp
        from urllib.parse import urlsplit
        parts = urlsplit(lan_url)
        if parts.hostname:
            params["lan-host"] = parts.hostname
            params["lan-port"] = parts.port or 80
    return f"{relay}/_register/{quote(code)}?{urlencode(params)}"


def relay_http_url(relay: str, code: str) -> str:
    """The MCP endpoint URL an agent uses via the relay."""
    relay = (relay or "").rstrip("/")
    http = relay.replace("wss://", "https://").replace("ws://", "http://")
    return f"{http}/host/{code}/mcp"


def filter_request_headers(headers: dict[str, str]) -> dict[str, str]:
    out = {}
    for k, v in (headers or {}).items():
        if k.lower() in _REQUEST_HEADERS:
            out[k.lower()] = v
    return out


def filter_response_headers(headers: Any) -> dict[str, str]:
    out = {}
    for k, v in dict(headers or {}).items():
        if str(k).lower() in _RESPONSE_HEADERS:
            out[str(k)] = v
    return out


async def dispatch_asgi(app: Any, method: str, path: str,
                        headers: dict[str, str], body: bytes) -> tuple[int, dict[str, str], bytes]:
    """Serve one relayed HTTP request against the in-process ASGI app."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "server": ("relay", 0),
        "client": ("relay", 0),
        "headers": [(k.encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    status, resp_headers, chunks = 500, [], []

    async def receive():
        return {"type": "http.request", "body": body or b"", "more_body": False}

    async def send(msg):
        nonlocal status, resp_headers
        if msg["type"] == "http.response.start":
            status = int(msg["status"])
            resp_headers = {k.decode() if isinstance(k, bytes) else str(k):
                            v.decode() if isinstance(v, bytes) else str(v)
                            for k, v in msg.get("headers", [])}
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b"") or b"")

    await app(scope, receive, send)
    return status, resp_headers, b"".join(chunks)


def make_forwarder(forward_url: str = "", app: Any = None,
                   req_timeout: float = 3600.0) -> Callable[[str, str, dict, bytes], Any]:
    """Build the dispatch the tunnel uses per relayed request.

    With ``forward_url`` (production): HTTP-proxy to the local uvicorn server —
    the FULL official stack (session manager, TokenAuth, MCP SDK) handles the
    request exactly like a LAN request would. In-process ASGI dispatch is
    avoided on purpose: re-driving FastMCP's session manager against a raw
    ASGI scope breaks session reuse (tools/list hangs after initialize).

    Without it (tests / exotic setups): dispatch straight to ``app`` via ASGI —
    fine for single-shot calls, not for real MCP sessions.
    """
    if forward_url:
        import httpx

        # trust_env=False: this hop is loopback to OUR OWN local server — it
        # must never be routed through a system/env proxy (Clash TUN & friends
        # turned loopback POSTs into 301/502 garbage on a live deployment).
        client = httpx.AsyncClient(base_url=forward_url, timeout=req_timeout,
                                   trust_env=False)

        async def via_http(method: str, path: str, headers: dict[str, str],
                           body: bytes):
            r = await client.request(method, path, headers=headers, content=body)
            return r.status_code, dict(r.headers), r.content

        return via_http

    async def via_asgi(method: str, path: str, headers: dict[str, str],
                       body: bytes):
        return await dispatch_asgi(app, method, path, headers, body)

    return via_asgi


async def _serve_frame(dispatch: Callable, ws: Any, frame: dict[str, Any],
                       req_timeout: float) -> None:
    """Handle one relay->agent request frame; always answers with a response."""
    rid = frame.get("id")
    try:
        body = base64.b64decode(frame.get("b") or "")
        if len(body) > MAX_BODY:
            raise ValueError("request body too large")
        method = str(frame.get("m") or "GET")
        path = str(frame.get("p") or "/mcp")
        headers = filter_request_headers(frame.get("h") or {})
        status, rh, rb = await asyncio.wait_for(
            dispatch(method, path, headers, body), timeout=req_timeout)
        resp = {"t": "res", "id": rid, "s": status,
                "h": filter_response_headers(rh),
                "b": base64.b64encode(rb).decode()}
    except asyncio.TimeoutError:
        resp = {"t": "res", "id": rid, "s": 504, "h": {},
                "b": base64.b64encode(b"tunnel: upstream timeout").decode()}
    except Exception as e:  # noqa: BLE001 — the tunnel must always answer
        resp = {"t": "res", "id": rid, "s": 502, "h": {},
                "b": base64.b64encode(f"tunnel: {e}".encode()).decode()}
    try:
        await ws.send(json.dumps(resp))
    except Exception:
        pass  # socket died; the reconnect loop will rebuild


class _Rejected(Exception):
    """The relay refused registration (policy) — reconnecting fast cannot fix
    it; the retry loop backs off harder."""


async def run_tunnel(app: Any, relay: str, *, host_code: str,
                     client_token: str = "", passkey: str = "",
                     pc_token: str = "", pc_name: str = "",
                     lan_url: str = "", req_timeout: float = 3600.0,
                     forward_url: str = "",
                     on_client_token: Callable[[str], None] | None = None,
                     on_code_assigned: Callable[[str], None] | None = None,
                     on_log: Callable[[str], None] | None = None,
                     forever: bool = True) -> None:
    """Connect out to the relay under ``host_code`` and serve relayed requests.

    Credentials live on the relay: registration is gated by ``passkey`` (if
    the relay sets one) and ``client_token`` — the token the relay ISSUED for
    this code and handed back in a hello frame on first registration. The
    relay enforces that token on every client request, and the PC (via the
    local server) re-checks the same token end-to-end. ``on_client_token``
    fires whenever the relay issues/affirms the token, so the caller can
    persist it and surface it for the agent's config.

    With ``forward_url`` (production) the local uvicorn server owns the MCP
    session manager; without it we drive the app's lifespan here — fine for
    single-shot calls (tests), not for real MCP session reuse.
    Reconnects with capped backoff. Runs until cancelled (``forever=False``
    returns after the first connection ends — used by tests).
    """
    err = validate_host_code(host_code)
    if err:
        raise ValueError(err)
    log = on_log or (lambda msg: print(f"[tunnel] {msg}", file=sys.stderr))
    url = build_register_url(relay, host_code, client_token, passkey, lan_url,
                             pc_token=pc_token, pc_name=pc_name)
    dispatch = make_forwarder(forward_url=forward_url, app=app, req_timeout=req_timeout)

    import websockets

    async def serve_until_closed() -> None:
        async with websockets.connect(url, ping_interval=20, ping_timeout=20,
                                      open_timeout=15,
                                      max_size=4 * MAX_BODY) as ws:
            log(f"connected to {relay} as '{host_code}'")
            tasks: set[asyncio.Task] = set()
            try:
                async for raw in ws:
                    try:
                        frame = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    kind = frame.get("t")
                    if kind == "error":
                        reason = str(frame.get("reason") or "rejected by relay")
                        log(f"RELAY REJECTED this machine: {reason} — "
                            f"retrying in {max(backoff, 60):.0f}s")
                        raise _Rejected(reason)
                    if kind == "hello" and frame.get("client-token"):
                        tok = str(frame["client-token"])
                        log(f"relay client token received ({tok[:6]}…)")
                        if on_client_token:
                            try:
                                on_client_token(tok)
                            except Exception as e:  # noqa: BLE001
                                log(f"client-token callback failed: {e}")
                    if kind == "hello" and frame.get("client-token"):
                        tok = str(frame["client-token"])
                        log(f"relay client token received ({tok[:6]}…)")
                        if on_client_token:
                            try:
                                on_client_token(tok)
                            except Exception as e:  # noqa: BLE001
                                log(f"client-token callback failed: {e}")
                        assigned = str(frame.get("code") or "")
                        if assigned and assigned != host_code:
                            # collision: the relay assigned a variant (name-2)
                            log(f"host code '{host_code}' taken — assigned '{assigned}'")
                        if assigned and on_code_assigned:
                            # ALWAYS persist the final code — including the
                            # no-change case — so restarts reuse it exactly
                            # and never drift (holmes -> holmes-2 -> holmes-3...)
                            try:
                                on_code_assigned(assigned)
                            except Exception as e:  # noqa: BLE001
                                log(f"code-assign callback failed: {e}")
                        continue
                    if kind != "req":
                        continue
                    t = asyncio.create_task(_serve_frame(dispatch, ws, frame, req_timeout))
                    tasks.add(t)
                    t.add_done_callback(tasks.discard)
            finally:
                for t in tasks:
                    t.cancel()
        log("relay closed the connection")

    backoff = 1.0
    if forward_url:
        while True:
            try:
                await serve_until_closed()
            except asyncio.CancelledError:
                raise
            except _Rejected:
                backoff = max(backoff, 60.0)  # policy rejection: back off hard
                log(f"retrying in {backoff:.0f}s")
            except Exception as e:  # noqa: BLE001 — reconnect on anything
                log(f"connection failed ({e}) [relay={relay}]; "
                    f"retrying in {backoff:.0f}s")
            if not forever:
                return
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
        return

    # Fallback: drive the app's own lifespan (FastMCP session manager) for the
    # lifetime of the tunnel. Single-shot calls only — see make_forwarder().
    async with app.router.lifespan_context(app):
        while True:
            try:
                await serve_until_closed()
            except asyncio.CancelledError:
                raise
            except _Rejected:
                backoff = max(backoff, 60.0)  # policy rejection: back off hard
                log(f"retrying in {backoff:.0f}s")
            except Exception as e:  # noqa: BLE001 — reconnect on anything
                log(f"connection failed ({e}) [relay={relay}]; "
                    f"retrying in {backoff:.0f}s")
            if not forever:
                return
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
