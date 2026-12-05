"""Entry point: ``python -m win_agent`` (or the ``win-agent`` console script / .exe)."""

from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> None:
    raw = argv if argv is not None else sys.argv[1:]

    # Subcommand: `win-agent info` — recover the running instance's URL/token.
    if raw and raw[0] == "info":
        from .runtime import print_runtime_info
        print_runtime_info()
        return

    parser = argparse.ArgumentParser(
        prog="win-agent",
        description="Remote MCP tool server for debugging a Windows PC. "
                    "Point an MCP client (Claude Code / claude.ai) at it, debug, then stop.",
    )
    parser.add_argument("--host", default="0.0.0.0", help="bind host (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="bind port (default 8765)")
    parser.add_argument("--transport", choices=("http", "stdio"), default="http",
                        help="http = remote MCP endpoint (default); stdio = local mode, "
                             "the MCP client spawns win-agent as a subprocess (no token/port, "
                             "works with the network down)")
    parser.add_argument("--token", default=os.environ.get("WIN_AGENT_TOKEN", ""),
                        help="auth token (default: random, printed/shown at startup)")
    parser.add_argument("--log", default=os.path.join(os.path.expanduser("~"), ".win-agent", "audit.jsonl"),
                        help="audit log path")
    parser.add_argument("--demo", action="store_true",
                        help="canned fake outputs (for dev/smoke-testing on non-Windows)")
    parser.add_argument("--no-tray", action="store_true",
                        help="don't show the system-tray icon (Windows); run headless")
    args = parser.parse_args(raw)

    # A frozen, windowed (.exe with console=False) build has no stdout. Detect that
    # *before* redirecting (a windowed launch gets a status popup), then redirect to a
    # log file so banner/uvicorn output is captured instead of crashing print().
    windowed = sys.platform == "win32" and sys.stdout is None
    if sys.stdout is None:
        logdir = (os.path.dirname(os.path.abspath(args.log))
                  or os.path.join(os.path.expanduser("~"), ".win-agent"))
        os.makedirs(logdir, exist_ok=True)
        f = open(os.path.join(logdir, "win-agent.stdout.log"), "a", buffering=1)
        sys.stdout = f
        sys.stderr = f

    if args.demo:
        from .powershell import DemoBackend, set_backend
        set_backend(DemoBackend())
        print("[demo] using canned outputs — NOT real Windows data.\n")

    if sys.platform != "win32" and not args.demo:
        print("WARNING: not running on Windows. PowerShell/CIM tools will likely fail.\n"
              "         Use --demo to run with canned outputs for smoke-testing.\n",
              file=sys.stderr)

    # stdio local mode: protocol on stdout, so it cannot run in a windowed .exe
    # (no stdio pipes) — that combination is a hard error, not a fallback.
    if args.transport == "stdio":
        if sys.stdout is None:
            print("ERROR: stdio transport needs a real console/stdio pipe. The windowed "
                  ".exe has none — use the HTTP server instead.", file=sys.stderr)
            sys.exit(2)
        from .server import serve_stdio
        serve_stdio(log_path=args.log)
        return

    from .server import serve
    want_tray = (not args.no_tray) and (not args.demo)
    serve(host=args.host, port=args.port, token=args.token or None,
          log_path=args.log, want_tray=want_tray, windowed=windowed)


if __name__ == "__main__":
    main()
