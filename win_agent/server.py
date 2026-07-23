"""The MCP server: expose the tools over HTTP/SSE behind a one-time token.

This is the "SSH server" of the project — a remote endpoint an agent connects
to. We wrap FastMCP's streamable-http ASGI app in a tiny token-auth middleware
(pure ASGI, no Starlette-version coupling) and serve it with uvicorn.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

from .audit import AuditLog
from .tools import register_all


def _new_token() -> str:
    return secrets.token_urlsafe(24)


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

    def __init__(self, mcp_app: Any, token: str, host: str, port: int) -> None:
        self.authed = TokenAuth(mcp_app, token)
        self.token = token
        self.host = host
        self.port = port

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
        url = f"http://{self.host}:{self.port}/mcp"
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


def build_app(token: str | None, audit: AuditLog, host: str, port: int) -> tuple[Any, str]:
    """Build the FastMCP app + auth wrapper. Returns (asgi_app, token)."""
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("win-agent")
    register_all(mcp, audit)
    token = token or _new_token()
    app = RootApp(get_mcp_app(mcp), token, host, port)
    return app, token


def serve(host: str = "0.0.0.0", port: int = 8765, token: str | None = None,
          log_path: str | None = None) -> None:
    import os

    import uvicorn

    log_path = log_path or os.path.join(os.path.expanduser("~"), ".win-agent", "audit.jsonl")
    audit = AuditLog(log_path)
    app, token = build_app(token, audit, host, port)

    print("=" * 64)
    print(f"  win-agent MCP server")
    print(f"  URL:   http://{host}:{port}/mcp")
    print(f"  Token: {token}")
    print(f"  Audit: {log_path}")
    print("-" * 64)
    print('  Claude Code:  claude mcp add --transport http win-agent '
          f'http://{host}:{port}/mcp --header "Authorization: Bearer {token}"')
    print("  Stop with Ctrl+C. Use once, then discard.")
    print("=" * 64)

    uvicorn.run(app, host=host, port=port, log_level="info")
