"""The MCP server: expose the tools over HTTP/SSE behind a one-time token.

This is the "SSH server" of the project — a remote endpoint an agent connects
to. We wrap FastMCP's streamable-http ASGI app in a tiny token-auth middleware
(pure ASGI, no Starlette-version coupling) and serve it with uvicorn.
"""

from __future__ import annotations

import json
import secrets
import sys
from typing import Any

from .audit import AuditLog
from .tools import register_all


def _new_token() -> str:
    return secrets.token_urlsafe(24)


def _display_host(host: str) -> str:
    """A browsable/shareable host: the machine's LAN IP when binding to 0.0.0.0.

    ``0.0.0.0`` is a bind wildcard, not an address a browser or a peer can open
    (browsers reject it with ERR_ADDRESS_INVALID), so for display/copy we resolve
    the actual local IPv4.
    """
    if host not in ("0.0.0.0", "::", ""):
        return host
    import socket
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
    """Surface the 'already running' message. MessageBox only in tray/interactive
    mode — in headless (SSH/--no-tray) sessions a modal dialog can block forever
    with no desktop, so just print there."""
    if want_tray and sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "win-agent already running", 0x40)
            return
        except Exception:
            pass
    _safe_print(msg)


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
    """Serves a small info page at / and health at /health; everything else to MCP+auth."""

    def __init__(self, mcp_app: Any, token: str, host: str, port: int,
                 display_host: str | None = None) -> None:
        self.authed = TokenAuth(mcp_app, token)
        self.token = token
        self.host = host
        self.port = port
        # Address shown on the info page / copied into connect commands (LAN IP,
        # not the 0.0.0.0 bind wildcard).
        self.display_host = display_host or _display_host(host)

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
        await self.authed(scope, receive, send)

    def _info_html(self) -> str:
        url = f"http://{self.display_host}:{self.port}/mcp"
        return f"""<!doctype html><html><body style="font-family:sans-serif;max-width:42rem;margin:2rem auto">
<h2>win-agent MCP server</h2>
<p>Structured Windows-debugging tools over MCP. Protected by a one-time token.</p>
<h3>Connect from Claude Code</h3>
<pre style="background:#f4f4f4;padding:.8rem;overflow:auto">claude mcp add --transport http win-agent {url} \\
  --header "Authorization: Bearer {self.token}"</pre>
<h3>Connect from claude.ai</h3>
<p>Settings &rarr; Connectors &rarr; Add custom connector. URL: <code>{url}</code>,
   Authorization: <code>Bearer {self.token}</code></p>
<p style="color:#888">Shut down with Ctrl+C when done.</p>
</body></html>"""


def build_app(token: str | None, audit: AuditLog, host: str, port: int,
              display_host: str | None = None) -> tuple[Any, str]:
    """Build the FastMCP app + auth wrapper. Returns (asgi_app, token)."""
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings

    # This is a REMOTE debugging server: access is gated by the one-time token,
    # so disable the SDK's DNS-rebinding Host check. Left on, it defaults to
    # localhost-only and returns 421 "Invalid Host header" to any LAN/remote
    # client — defeating the whole point of the tool.
    mcp = FastMCP(
        "win-agent",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    register_all(mcp, audit)
    token = token or _new_token()
    app = RootApp(get_mcp_app(mcp), token, host, port, display_host)
    return app, token


def _safe_print(*args, **kwargs) -> None:
    try:
        print(*args, **kwargs)
    except Exception:
        pass


def _print_banner(host: str, port: int, token: str, log_path: str) -> None:
    _safe_print("=" * 64)
    _safe_print("  win-agent MCP server")
    _safe_print(f"  URL:   http://{host}:{port}/mcp")
    _safe_print(f"  Token: {token}")
    _safe_print(f"  Audit: {log_path}")
    _safe_print("-" * 64)
    _safe_print('  Claude Code:  claude mcp add --transport http win-agent '
                f'http://{host}:{port}/mcp --header "Authorization: Bearer {token}"')
    _safe_print("  Stop via the tray icon (or Ctrl+C). Use once, then discard.")
    _safe_print("  Recover this URL/token later with: win-agent info")
    _safe_print("=" * 64)


def make_uvicorn_server(app, host: str, port: int):
    """Build a stoppable uvicorn Server (set .should_exit = True to stop)."""
    import uvicorn

    return uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))


def serve(host: str = "0.0.0.0", port: int = 8765, token: str | None = None,
          log_path: str | None = None, want_tray: bool = False) -> None:
    import os
    import threading
    import time

    log_path = log_path or os.path.join(os.path.expanduser("~"), ".win-agent", "audit.jsonl")

    # Refuse to start a second instance on the same port — tell the user where
    # the running one is instead of silently failing on bind.
    if _port_in_use(port):
        msg = (f"win-agent is already running on port {port} (or the port is in use).\n\n"
               f"Check the system tray icon, or run 'win-agent info' to see its URL/token.\n"
               f"Stop the other instance before starting a new one, or use --port.")
        _safe_print("ERROR: " + msg.replace("\n\n", " "))
        _notify_already_running(msg, bool(want_tray))
        return

    audit = AuditLog(log_path)
    display_host = _display_host(host)
    app, token = build_app(token, audit, host, port, display_host)
    _print_banner(display_host, port, token, log_path)

    # Persist runtime state so a headless instance can be identified later
    # via 'win-agent info' (recover URL/token without the tray or console).
    try:
        from . import runtime
        runtime.write_runtime(
            pid=os.getpid(), host=display_host, port=port,
            url=f"http://{display_host}:{port}/mcp", token=token,
            log_path=log_path, tray=bool(want_tray) and sys.platform == "win32",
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

    if use_tray:
        # uvicorn on a worker thread; tray icon owns the main thread.
        threading.Thread(target=server.run, daemon=True).start()
        try:
            tray.run(display_host, port, token, log_path, stop)
            return  # user stopped via the tray icon
        except Exception as e:
            _safe_print(f"[tray unavailable ({e}); serving headless until killed]")
            while not server.should_exit:
                time.sleep(0.5)
            return

    # headless: blocks the main thread
    server.run()
