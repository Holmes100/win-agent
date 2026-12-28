"""The MCP server: expose the tools over HTTP/SSE behind a one-time token.

This is the "SSH server" of the project — a remote endpoint an agent connects
to. We wrap FastMCP's streamable-http ASGI app in a tiny token-auth middleware
(pure ASGI, no Starlette-version coupling) and serve it with uvicorn.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import sys
from typing import Any, Callable

from .audit import AuditLog
from .tools import register_all


def _new_token() -> str:
    return secrets.token_urlsafe(24)


def _display_host(host: str) -> str:
    """A browsable/shareable host: the machine's LAN IP when binding to 0.0.0.0.

    ``0.0.0.0`` is a bind wildcard, not an address a browser or a peer can open
    (browsers reject it with ERR_ADDRESS_INVALID), so for display/copy we pick
    the best real LAN IPv4.

    TUN/VPN gotcha: proxy clients (Clash/Mihomo TUN, ZeroTier) add virtual
    adapters whose default-route address (198.18.0.0/15 fake-ip) or CGNAT
    range (100.64/10) would win a naive "default route" probe but is
    unroutable from other hosts — such ranges are ranked last.
    """
    if host not in ("0.0.0.0", "::", ""):
        return host
    import ipaddress
    import socket

    def rank(ip: str) -> int:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return 95
        if a.is_loopback or a.is_link_local:
            return 95
        if a in ipaddress.ip_network("198.18.0.0/15"):
            return 92  # TUN fake-ip range (Clash/Mihomo)
        if a in ipaddress.ip_network("100.64.0.0/10"):
            return 80  # CGNAT (some ZeroTier/CGN setups)
        if a.version == 4 and a.is_private:
            return 10  # real LAN — best
        return 50  # public IP

    cands: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in cands:
                cands.append(ip)
    except OSError:
        pass
    if cands:
        best = min(cands, key=rank)
        if rank(best) < 90:
            return best
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # no packets; just selects the LAN interface
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _port_in_use(port: int) -> bool:
    """True if something is already listening on 127.0.0.1:port (e.g. our own instance)."""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.0)
        s.connect(("127.0.0.1", int(port)))
        s.close()
        return True
    except OSError:
        return False


def _notify_already_running(msg: str, want_tray: bool) -> None:
    """Surface a 'cannot start' message. A MessageBox is shown only on an interactive
    desktop (a windowed double-click) — in a headless / SSH / Session-0 session a modal
    dialog can block forever against an invisible desktop, so we just print there.
    ``want_tray`` is accepted for callers but the real gate is :func:`_has_desktop`."""
    if sys.platform == "win32" and _has_desktop():
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "win-agent", 0x30)  # MB_ICONWARNING
            return
        except Exception:
            pass
    _safe_print(msg)


def _has_desktop() -> bool:
    """True if this process is attached to an interactive desktop, so a window/tray
    icon can actually be shown. False under Session 0 (services) and non-interactive
    window stations (OpenSSH sessions, …) — exactly where a MessageBox would be
    invisible or hang forever (the 'headless hang')."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        sid = ctypes.c_uint(0)
        # Session 0 = services: no interactive desktop.
        if k.ProcessIdToSessionId(k.GetCurrentProcessId(), ctypes.byref(sid)) and sid.value == 0:
            return False
        # OpenInputDesktop succeeds only when an interactive desktop receives input
        # in this process's window station.
        h = u.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
        if not h:
            return False
        u.CloseDesktop(h)
        return True
    except Exception:
        return False


def _port_owner(port: int) -> tuple[int, str, str] | None:
    """Return ``(pid, image_name, command_line)`` for the process listening on ``port``,
    or ``None`` if there is no listener / it can't be read. Single PowerShell call."""
    import subprocess
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$c = Get-NetTCPConnection -LocalPort %d -State Listen | Select-Object -First 1;"
        "if (-not $c) { '' }"
        "else {"
        "  $p = Get-CimInstance Win32_Process -Filter \"ProcessId=$($c.OwningProcess)\";"
        "  \"$($c.OwningProcess)|$($p.Name)|$($p.CommandLine)\""
        "}"
    ) % int(port)
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=8,
        ).stdout.strip()
    except Exception:
        return None
    if not out:
        return None
    pid_s, _, rest = out.partition("|")
    name, _, cmdline = rest.partition("|")
    try:
        pid = int(pid_s)
    except ValueError:
        return None
    return (pid, name, cmdline)


def _is_own_pid(owner: tuple[int, str, str] | None) -> bool:
    """Would it be safe to kill this process as a previous win-agent? True only for the
    frozen ``win-agent.exe`` or a python interpreter whose command line runs win_agent."""
    if not owner:
        return False
    _pid, name, cmdline = owner
    name_l = (name or "").lower()
    cmd_l = (cmdline or "").lower()
    if name_l == "win-agent.exe":
        return True
    if name_l in ("python.exe", "pythonw.exe", "py.exe"):
        return "win_agent" in cmd_l or "win-agent" in cmd_l
    return False


def _kill_pid(pid: int) -> bool:
    import subprocess
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             f"Stop-Process -Id {int(pid)} -Force -ErrorAction Stop"],
            capture_output=True, timeout=8,
        )
        return r.returncode == 0
    except Exception:
        return False


def _stop_previous_instance(port: int) -> str:
    """Stop a previous win-agent that owns ``port``.

    Returns ``'stopped'`` (killed ours), ``'foreign'`` (someone else / unknown owns the
    port — do not touch), or ``'failed'`` (looked like ours but couldn't be killed)."""
    owner = _port_owner(port)
    if not owner or not _is_own_pid(owner):
        return "foreign"
    if not _kill_pid(owner[0]):
        return "failed"
    return "stopped"


def _wait_until_port_free(port: int, timeout: float = 6.0) -> bool:
    import time
    deadline = time.monotonic() + timeout
    while _port_in_use(port):
        if time.monotonic() >= deadline:
            return not _port_in_use(port)
        time.sleep(0.15)
    return True


def _find_free_port(start: int, count: int = 20) -> int | None:
    """First free port from ``start+1`` upward — used when the default port is taken by
    a foreign app we won't kill, so a plain double-click still works. None if the next
    ``count`` ports are all in use."""
    for p in range(int(start) + 1, int(start) + 1 + count):
        if not _port_in_use(p):
            return p
    return None


def _wait_server_started(port: int, thread, timeout: float = 30.0) -> str:
    """Wait for uvicorn to come up on its worker thread.

    Returns ``'bound'`` (port is listening), ``'crashed'`` (the server thread died
    without binding — a real bind error), or ``'timeout'`` (still not bound but the
    thread is alive — a slow frozen-exe cold start, which we tolerate rather than
    killing the server)."""
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _port_in_use(port):
            return "bound"
        if not thread.is_alive():
            return "crashed"
        time.sleep(0.2)
    return "timeout"


def _message_box(text: str, title: str = "win-agent", flags: int = 0x40) -> None:
    """MessageBox on an interactive Windows desktop; fall back to print elsewhere, on
    a non-interactive session (SSH / Session 0), or on failure — never blocks headless."""
    if sys.platform == "win32" and _has_desktop():
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, title, flags)
            return
        except Exception:
            pass
    _safe_print(text)


def _show_status_popup(host: str, port: int, token: str, stopped_previous: bool,
                       has_tray: bool, stop: Callable[[], None], note: str = "",
                       relay_url: str = "") -> None:
    """Status popup for a windowed launch. With ``has_tray`` it is a dismissible splash;
    without, it is persistent and clicking OK stops the server (the popup is the only UI
    in the no-tray case)."""
    try:
        from .tray import build_connect_info, copy_to_clipboard
        copied = copy_to_clipboard(build_connect_info(
            f"http://{host}:{port}/mcp", relay_url, token))
    except Exception:
        copied = False
    lines = ["win-agent is running."]
    if stopped_previous:
        lines.append("(stopped a previous instance and restarted.)")
    if note:
        lines.append(note)
    lines += ["", f"URL:   http://{host}:{port}/mcp"]
    if relay_url:
        lines.append(f"Relay: {relay_url}")
    lines += [f"Token: {token}"]
    if copied:
        lines += ["", "Connect info copied to clipboard — paste into your MCP client."]
    if has_tray:
        lines += ["", "A tray icon is in the bottom-right corner",
                  "(if hidden, click the ^ overflow chevron).",
                  "", "Click OK to close this notice."]
    else:
        lines += ["", "No tray icon is available.",
                  "Click OK to STOP win-agent and exit."]
    _message_box("\n".join(lines), "win-agent", 0x40)
    if not has_tray:
        stop()


def get_mcp_app(mcp) -> Any:
    """Return the ASGI app for the current MCP SDK version (streamable-http)."""
    if hasattr(mcp, "streamable_http_app"):
        return mcp.streamable_http_app()
    if hasattr(mcp, "sse_app"):  # older SDK
        return mcp.sse_app()
    raise RuntimeError(
        "Installed 'mcp' version exposes neither streamable_http_app() nor sse_app(); "
        "pin a compatible mcp version."
    )


def _http_send(send, status: int, body: bytes, content_type: str = "application/json") -> Any:
    async def _send():
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", content_type.encode())],
        })
        await send({"type": "http.response.body", "body": body})
    return _send()


class TokenAuth:
    """Pure-ASGI bearer-token middleware. Protects everything under /mcp."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.token = token

    def _authorized(self, scope: dict) -> bool:
        for key, val in scope.get("headers", []):
            if key.decode().lower() == "authorization" and val.decode() == f"Bearer {self.token}":
                return True
        qs = scope.get("query_string", b"").decode()
        if f"token={self.token}" in qs:
            return True
        return False

    async def __call__(self, scope: dict, receive, send) -> None:
        if scope.get("type") in ("http", "websocket"):
            if scope.get("path", "").startswith("/mcp") and not self._authorized(scope):
                if scope.get("type") == "http":
                    await _http_send(send, 401, b'{"error":"unauthorized"}')
                return
        await self.app(scope, receive, send)


class RootApp:
    """Serves a small info page at / and health at /health; everything else to MCP+auth.

    ``token`` falsy disables bearer verification entirely (--no-auth): anyone
    who can reach the endpoint can use the tools. Intended for trusted LANs;
    when relaying, the relay's edge check still gates the tunnel.
    """

    def __init__(self, mcp_app: Any, token: str, host: str, port: int,
                 display_host: str | None = None) -> None:
        self.mcp_app = mcp_app  # kept so auth can be toggled live
        self.authed = TokenAuth(mcp_app, token) if token else mcp_app
        self.token = token
        self.host = host
        self.port = port
        # Address shown on the info page / copied into connect commands (LAN IP,
        # not the 0.0.0.0 bind wildcard).
        self.display_host = display_host or _display_host(host)

    def set_auth(self, token: str | None) -> None:
        """Live auth toggle: None = open endpoint, a token = require Bearer."""
        self.authed = TokenAuth(self.mcp_app, token) if token else self.mcp_app
        self.token = token or ""

    async def __call__(self, scope: dict, receive, send) -> None:
        if scope.get("type") == "http":
            path = scope.get("path", "")
            if path == "/health":
                await _http_send(send, 200, b'{"status":"ok"}')
                return
            if path in ("/", ""):
                await _http_send(send, 200, self._info_html().encode(),
                                 content_type="text/html; charset=utf-8")
                return
            if scope.get("method") == "GET" and path.startswith("/mcp"):
                # Stateless mode has no server-push channel. Some mcp SDK
                # versions still answer a GET /mcp (Accept: text/event-stream)
                # with a 200 SSE stream that never ends — relayed, that 504s
                # at req_timeout and kills the client's task group. 405 is
                # what official clients treat as "channel unsupported; skip".
                await _http_send(send, 405, b'{"error":"GET /mcp unsupported (stateless server)"}',
                                 content_type="application/json")
                return
        await self.authed(scope, receive, send)

    def _info_html(self) -> str:
        url = f"http://{self.display_host}:{self.port}/mcp"
        return f"""<!doctype html><html><body style="font-family:sans-serif;max-width:42rem;margin:2rem auto">
<h2>win-agent MCP server</h2>
<p>Structured Windows-debugging tools over MCP. Protected by a one-time token.</p>
<h3>Connect any MCP client</h3>
<p>Endpoint <code>{url}</code> &mdash; header <code>Authorization: Bearer {self.token}</code></p>
<pre style="background:#f4f4f4;padding:.8rem;overflow:auto">URL:  {url}
Header:  Authorization: Bearer {self.token}</pre>
<p style="color:#555">In clients with an MCP-server JSON config, this maps to a
streamable-HTTP server entry with the URL and the Authorization header above
(field names vary slightly per client).</p>
<p style="color:#888">Shut down with Ctrl+C when done.</p>
</body></html>"""


def build_app(token: str | None, audit: AuditLog, host: str, port: int,
              display_host: str | None = None, relay: str = "",
              host_code: str = "", relay_passkey: str = "",
              req_timeout: float = 3600.0,
              relay_client_token: str = "",
              on_client_token: Any = None,
              on_code_assigned: Any = None,
              no_auth: bool = False,
              control: dict | None = None) -> tuple[Any, str]:
    """Build the FastMCP app + auth wrapper. Returns (asgi_app, token).

    Credentials live on two layers with distinct roles:

    - The PC's own ``token`` (--token) is the ACCESS credential for the tools.
      ``no_auth=True`` disables it entirely (trusted LANs; when relaying, the
      relay edge still gates the tunnel).
    - In relay mode the relay additionally ISSUES a client token (anti-
      freeload edge gate + code-claim protection). It is NOT adopted as the
      PC's credential — the PC keeps whatever access credential it has, and
      the relay accepts both at its edge.

    With ``relay`` set, the returned app also runs the outbound tunnel client
    (NAT traversal) on uvicorn's event loop, driven from the ASGI lifespan.
    """
    import contextlib

    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings

    # This is a REMOTE debugging server: access is gated by the one-time token,
    # so disable the SDK's DNS-rebinding Host check. Left on, it defaults to
    # localhost-only and returns 421 "Invalid Host header" to any LAN/remote
    # client — defeating the whole point of the tool.
    #
    # json_response=True: answer POSTs with plain JSON instead of SSE streams —
    # spec-compliant for clients, friendlier to proxies, and required for the
    # relay tunnel (its dispatch buffers whole responses; an SSE stream never
    # "ends" and would 504 every request).
    #
    # stateless_http=True: no MCP session bookkeeping — GET /mcp (the optional
    # server-push SSE channel) then answers 405, which official clients treat
    # as "not supported" and skip. In stateful mode that GET returns 400 and
    # streamablehttp-based clients abort the whole connection.
    mcp = FastMCP(
        "win-agent",
        json_response=True,
        stateless_http=True,
        # the SDK's transport-security middleware caps request bodies at 4 MiB
        # by default (DNS-rebinding guard) — that 413'd every large tool call
        # relayed through winmcp.luqinyu.com (2026-12-26). Match the tunnel's
        # 8 MiB frame budget with headroom.
        max_request_body_size=32 * 1024 * 1024,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    register_all(mcp, audit)
    token = "" if no_auth else (token or _new_token())
    inner = get_mcp_app(mcp)
    app = RootApp(inner, token, host, port, display_host)

    if relay:
        from starlette.applications import Starlette
        from starlette.routing import Mount

        from .tunnel import relay_http_url, run_tunnel, validate_host_code

        err = validate_host_code(host_code)
        if err:
            raise ValueError(f"--host-code: {err}")

        # The relay's issued client token is an EDGE credential (anti-
        # freeload). It never replaces the PC's own access credential — the
        # PC keeps whatever it was configured with (user --token, or none).
        # The callback only records/copies the token for connect info.

        @contextlib.asynccontextmanager
        async def lifespan(_):
            task = None
            # Drive the FastMCP session manager lifespan ourselves, then keep
            # the outbound tunnel running on this same loop. The tunnel proxies
            # to the local uvicorn listener so relayed requests traverse the
            # FULL official stack (session manager + TokenAuth) — byte-identical
            # semantics to a LAN request, including the bearer-token gate.
            loopback = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
            kwargs = dict(
                app=inner, relay=relay, host_code=host_code,
                client_token=relay_client_token,
                passkey=relay_passkey,
                lan_url=f"http://{display_host or host}:{port}/mcp",
                req_timeout=req_timeout,
                forward_url=f"http://{loopback}:{port}",
                on_client_token=on_client_token,
                on_code_assigned=on_code_assigned,
                pc_name=host_code,
                pc_token=token)
            if control is not None:
                control["loop"] = asyncio.get_running_loop()
                control["run_tunnel_kwargs"] = kwargs
            async with inner.router.lifespan_context(inner):
                task = asyncio.create_task(run_tunnel(**kwargs))
                if control is not None:
                    control["task"] = task
                try:
                    yield
                finally:
                    if task:
                        task.cancel()

        relay_url = relay_http_url(relay, host_code)
        wrapped = Starlette(routes=[Mount("/", app=app)], lifespan=lifespan)
        wrapped.state.relay_url = relay_url
        wrapped.state.root_app = app  # rotate button hot-swaps root.authed.token
        return wrapped, token
    return app, token


def _safe_print(*args, **kwargs) -> None:
    try:
        print(*args, **kwargs)
    except Exception:
        pass


def _print_banner(host: str, port: int, token: str, log_path: str,
                  relay_url: str = "") -> None:
    _safe_print("=" * 64)
    _safe_print("  win-agent MCP server")
    _safe_print(f"  URL:   http://{host}:{port}/mcp")
    if relay_url:
        _safe_print(f"  Relay: {relay_url}")
    _safe_print(f"  Token: {token or '(disabled - --no-auth)'}")
    _safe_print(f"  Audit: {log_path}")
    _safe_print("-" * 64)
    _safe_print("  MCP client (LAN):       "
                f'http://{host}:{port}/mcp  +  "Authorization: Bearer {token}"')
    if relay_url:
        _safe_print(f"  MCP client (anywhere):  {relay_url}  +  same header")
    _safe_print("  Stop via the tray icon (or Ctrl+C). Use once, then discard.")
    _safe_print("  Recover this URL/token later with: win-agent info")
    _safe_print("=" * 64)


def make_uvicorn_server(app, host: str, port: int):
    """Build a stoppable uvicorn Server (set .should_exit = True to stop)."""
    import uvicorn

    return uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))


def serve_stdio(log_path: str | None = None) -> None:
    """Local-only mode over stdio: the MCP client spawns win-agent as a subprocess.

    No token, no port — the connection never leaves the machine, so it keeps
    working when the network is down (exactly when a repair agent is needed).
    The MCP protocol runs on stdout, so any logging goes to stderr.
    """
    import os

    log_path = log_path or os.path.join(os.path.expanduser("~"), ".win-agent", "audit.jsonl")
    audit = AuditLog(log_path)
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("win-agent")
    register_all(mcp, audit)
    print(f"[win-agent] stdio mode; audit log: {log_path}", file=sys.stderr)
    mcp.run(transport="stdio")


def serve(host: str = "0.0.0.0", port: int = 8765, token: str | None = None,
          log_path: str | None = None, want_tray: bool = False,
          windowed: bool = False, relay: str = "", host_code: str = "",
          relay_passkey: str = "", req_timeout: float = 3600.0,
          no_auth: bool = False) -> None:
    import os
    import threading
    import time

    log_path = log_path or os.path.join(os.path.expanduser("~"), ".win-agent", "audit.jsonl")

    # Port busy? Try to stop a *previous win-agent* and take over. We only ever kill a
    # process we can prove is ours (frozen exe / `python -m win_agent`); a foreign app
    # squatting the port is left alone and we refuse instead of nuking the wrong thing.
    stopped_previous = False
    port_note = ""
    if _port_in_use(port):
        outcome = _stop_previous_instance(port)
        if outcome in ("foreign", "failed"):
            # Port is held by a non-win-agent program (another app squatting it) or by an
            # instance we can't stop. We never kill foreign apps — instead pick the next
            # free port so a plain double-click still works.
            alt = _find_free_port(port, count=20)
            if alt:
                port_note = f"Port {port} is in use by another program; using port {alt} instead."
                _safe_print(f"[{port_note}]")
                port = alt
            else:
                msg = (f"Port {port} is in use by another program and the next 20 ports "
                       f"are taken too. Free a port (or run win-agent with --port) and relaunch.")
                _safe_print("ERROR: " + msg)
                _notify_already_running(msg, bool(want_tray))
                return
        else:
            # 'stopped' (or the port freed on its own): wait for the socket to release.
            if not _wait_until_port_free(port, timeout=6.0):
                msg = (f"Port {port} is still in use after stopping the previous instance. "
                       f"Wait a moment and relaunch, or use --port.")
                _safe_print("ERROR: " + msg)
                _notify_already_running(msg, bool(want_tray))
                return
            time.sleep(0.3)  # let the released socket settle before we rebind
            stopped_previous = (outcome == "stopped")
            if stopped_previous:
                _safe_print(f"[stopped previous win-agent on port {port}; restarting]")

    audit = AuditLog(log_path)
    display_host = _display_host(host)

    # Relay mode: a previous run's issued client token re-authenticates this
    # PC to its code; when the relay issues/affirms a token we persist it,
    # copy the ready-made connect info, and drop a tray notification — that's
    # the "copy connect command" moment for the agent's config.
    from . import runtime
    prev = runtime.read_runtime() or {}
    control = {}  # tunnel task/loop handles — lets rotate_token respawn it
    prev_client_token = str(prev.get("relay_client_token") or "")
    host_code_holder = {"v": host_code}
    # Host-code identity: explicit --host-code/config wins, then the code the
    # relay assigned last time (collision suffix), then the machine name.
    # A DIFFERENT computer name in the runtime state means the exe (and its
    # state) moved to another PC: reset to that PC's own machine name and do
    # NOT carry the old edge credential.
    import socket as _socket
    this_pc = _socket.gethostname()
    persisted_pc = str(prev.get("pc_hostname") or "")
    machine_changed = bool(relay and persisted_pc and persisted_pc != this_pc)
    if machine_changed:
        _safe_print(f"[relay] state was created on '{persisted_pc}' but this PC is "
                    f"'{this_pc}' — treating as a new machine")
        prev_client_token = ""
    if relay and not host_code:
        host_code = "" if machine_changed else str(prev.get("host_code") or "")
        host_code_holder["v"] = host_code
    if relay and not host_code:
        from .tunnel import default_host_code
        host_code = default_host_code()
        host_code_holder["v"] = host_code
        _safe_print(f"[relay] no host code configured — using machine name '{host_code}'")
    # Token persistence: an unspecified token is generated ONCE and then
    # reused on every restart (persisted in runtime.json), so client configs
    # survive restarts without a fixed --token. Rotation = tray button,
    # --token, or deleting the runtime file.
    if not no_auth and not token and prev.get("no_auth"):
        # the live tray toggle persisted "auth off" — honor it unless the
        # user explicitly chose a credential this launch
        no_auth = True
    if not no_auth and not token:
        token = str(prev.get("token") or "") or None
    relay_url = ""
    if relay:
        from .tunnel import relay_http_url
        relay_url = relay_http_url(relay, host_code)
    lan_url = f"http://{display_host or host}:{port}/mcp"
    # The credential shown to agents: the PC's own access token when
    # verification is ON (works on LAN and through the relay), or the
    # relay-issued edge token when the PC runs open (relay URL only).
    auth_state = {"on": not no_auth}
    current_cred = {"t": token or "", "relay_only": False}

    def on_client_token(tok: str) -> None:
        try:
            runtime.update_relay_token(tok)
        except Exception:
            pass
        if not auth_state["on"]:
            # open PC: the issued token is the relay's edge gate only
            current_cred.update(t=tok, relay_only=True)
        _announce_connect_info(
            "Relay client token issued/affirmed — put this in your MCP client:",
            notify_title="win-agent relay",
            notify_text="Client token ready — connect info copied to clipboard.")

    def _announce_connect_info(reason: str, notify_title: str = "win-agent",
                               notify_text: str = "Connect info copied to clipboard.") -> str:
        from .tray import build_connect_info, copy_to_clipboard, notify
        info = build_connect_info(lan_url, relay_url, current_cred["t"],
                                  relay_only_auth=current_cred["relay_only"])
        copied = False
        try:
            copied = copy_to_clipboard(info)
        except Exception:
            pass
        _safe_print("-" * 64)
        _safe_print(f"  {reason}")
        for line in info.splitlines():
            _safe_print(f"    {line}")
        if copied:
            _safe_print("  (connect info copied to clipboard)")
        _safe_print("-" * 64)
        try:
            notify(notify_title, notify_text)
        except Exception:
            pass
        return info

    def on_code_assigned(final_code: str) -> None:
        """The relay collided our desired name and assigned `name-2` style:
        persist it — later restarts reuse the assigned identity."""
        host_code_holder["v"] = final_code
        nonlocal relay_url
        from .tunnel import relay_http_url
        relay_url = relay_http_url(relay, final_code)
        try:
            runtime.update_host_code(final_code, relay_url=relay_url,
                                     pc_hostname=this_pc)
        except Exception:
            pass
        _announce_connect_info(
            f"Host code assigned by relay: '{final_code}' "
            "(was taken — this is your stable identity now):")

    app, token = build_app(token, audit, host, port, display_host,
                           relay=relay, host_code=host_code,
                           relay_passkey=relay_passkey, req_timeout=req_timeout,
                           relay_client_token=prev_client_token,
                           on_client_token=on_client_token,
                           on_code_assigned=on_code_assigned,
                           no_auth=no_auth,
                           control=control)
    if not no_auth:
        current_cred["t"] = token
    root = getattr(getattr(app, "state", None), "root_app", app)

    def relay_setup_and_restart() -> None:
        """Tray 'Setup relay…': graphical form -> merge into win-agent.json ->
        spawn a replacement process and exit (it re-reads config on boot)."""
        from . import appconfig
        from .setup_dialog import relay_setup_dialog
        try:
            new = relay_setup_dialog({"relay": relay,
                                      "host-code": host_code_holder["v"],
                                      "relay-passkey": relay_passkey})
        except Exception as e:
            from .tray import notify
            notify("win-agent", f"Setup window failed to open: {e}")
            _safe_print(f"[setup] window failed: {e}")
            return
        if not new:
            return
        path = appconfig.update_config(new)
        _safe_print(f"[setup] saved {path}; restarting with new settings")
        import subprocess
        from .autostart import current_launch_command_line
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(current_launch_command_line(),
                         creationflags=flags if sys.platform == "win32" else 0)
        os._exit(0)  # replacement is already running detached

    def _respawn_tunnel(new_pc_token: str) -> None:
        """Re-register with the relay carrying the new pc-token (updates the
        edge's registered hash). Runs on uvicorn's loop, from any thread."""
        if not (relay and control.get("loop")):
            return
        from .tunnel import run_tunnel

        def _spawn() -> None:
            old = control.get("task")
            if old:
                old.cancel()
            kw = dict(control.get("run_tunnel_kwargs") or {})
            kw["pc_token"] = new_pc_token
            control["task"] = asyncio.create_task(run_tunnel(**kw))

        control["loop"].call_soon_threadsafe(_spawn)

    def rotate_token() -> str:
        """换锁: regenerate the access token. Hot-applies to the running
        server (old configs die instantly), persists it, syncs the relay's
        registered hash (tunnel re-registers), refreshes the clipboard."""
        new = _new_token()
        root.authed.token = new
        runtime.update_token(new)
        current_cred["t"] = new
        _respawn_tunnel(new)
        info = _announce_connect_info(
            "Access token ROTATED — old client configs are now invalid:",
            notify_text="Token rotated — new connect info copied to clipboard.")
        return info

    def set_auth_required(on: bool) -> None:
        """Tray toggle: live-verify or open the endpoint, then refresh the
        connect instruction so the agent always sees the current truth."""
        if on and not current_cred["t"]:
            # verification demanded but no credential existed: mint one now
            tok = _new_token()
            runtime.update_token(tok)
            current_cred.update(t=tok, relay_only=False)
        if not on and relay:
            # open PC: what the relay URL needs is the edge token (if issued)
            edge = str((runtime.read_runtime() or {}).get("relay_client_token") or "")
            if edge:
                current_cred.update(t=edge, relay_only=True)
        root.set_auth(current_cred["t"] if on else None)
        auth_state["on"] = on
        runtime.update_no_auth(not on)
        if on and relay:
            _respawn_tunnel(current_cred["t"])  # sync the new pc-token hash
        _announce_connect_info(
            "Access-token verification ON — agents need the credential below:"
            if on else
            "Access-token verification OFF — the endpoint is open (LAN needs no auth):",
            notify_text="Verification " + ("ON — connect info copied." if on
                                           else "OFF — connect info copied."))
    relay_url = getattr(getattr(app, "state", None), "relay_url", "") or relay_url
    _print_banner(display_host, port, token, log_path, relay_url)

    # Persist runtime state so a headless instance can be identified later
    # via 'win-agent info' (recover URL/token without the tray or console).
    try:
        runtime.write_runtime(
            pid=os.getpid(), host=display_host, port=port,
            url=f"http://{display_host}:{port}/mcp", token=token,
            pc_hostname=this_pc,
            log_path=log_path, tray=bool(want_tray) and sys.platform == "win32",
            relay_url=relay_url, relay_client_token=prev_client_token,
        )
    except Exception:
        pass

    server = make_uvicorn_server(app, host, port)

    def stop() -> None:
        server.should_exit = True

    use_tray = bool(want_tray) and sys.platform == "win32"
    if use_tray:
        try:
            from . import tray
            if not tray.has_deps():
                use_tray = False
        except Exception:
            use_tray = False

    interactive = bool(windowed) and _has_desktop()

    # --- windowed (double-click) launch: uvicorn on a worker thread, main thread owns
    #     the status popup and (optionally) the tray icon. ---
    if windowed:
        srv_thread = threading.Thread(target=server.run, daemon=True)
        srv_thread.start()
        state = _wait_server_started(port, srv_thread, timeout=30.0)
        if state == "crashed":
            _message_box(f"Could not start the server on port {port}.\nSee win-agent.stdout.log.",
                         "win-agent", 0x10)  # MB_ICONERROR
            stop()
            return
        # 'bound' or 'timeout' (slow cold start): proceed — uvicorn finishes on its
        # own thread while the main thread runs the popup / tray / hold loop.
        if use_tray:
            from . import tray
            if interactive:
                # Splash popup on a side thread so the tray icon appears right away;
                # dismissing it just closes the notice (the tray is the persistent UI).
                threading.Thread(
                    target=_show_status_popup,
                    args=(display_host, port, token, stopped_previous, True, stop),
                    kwargs={"note": port_note, "relay_url": relay_url},
                    daemon=True,
                ).start()
            try:
                tray.run(display_host, port, token, log_path, stop,
                 connect_info_getter=lambda: tray.build_connect_info(
                     lan_url, relay_url, current_cred["t"],
                     relay_only_auth=current_cred["relay_only"]),
                 rotate_token_fn=(rotate_token if auth_state["on"] else None),
                 auth_toggle_fn=set_auth_required,
                 auth_state_getter=lambda: auth_state["on"],
                 setup_fn=relay_setup_and_restart)
                return  # user stopped via the tray icon
            except Exception as e:
                _safe_print(f"[tray unavailable ({e}); serving headless until stopped]")
        elif interactive:
            # No tray, but we have a desktop: the popup IS the UI. Clicking OK stops & exits.
            _show_status_popup(display_host, port, token, stopped_previous, False, stop,
                               note=port_note, relay_url=relay_url)
        # headless hold (no tray, or tray failed, or non-interactive): block until stopped.
        while not server.should_exit:
            time.sleep(0.5)
        return

    # --- terminal launch: original behavior (uvicorn owns the main thread when headless). ---
    if use_tray:
        from . import tray
        threading.Thread(target=server.run, daemon=True).start()
        try:
            tray.run(display_host, port, token, log_path, stop,
                 connect_info_getter=lambda: tray.build_connect_info(
                     lan_url, relay_url, current_cred["t"],
                     relay_only_auth=current_cred["relay_only"]),
                 rotate_token_fn=(rotate_token if auth_state["on"] else None),
                 auth_toggle_fn=set_auth_required,
                 auth_state_getter=lambda: auth_state["on"],
                 setup_fn=relay_setup_and_restart)
            return
        except Exception as e:
            _safe_print(f"[tray unavailable ({e}); serving headless until killed]")
            while not server.should_exit:
                time.sleep(0.5)
            return

    server.run()
