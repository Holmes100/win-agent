"""Entry point: ``python -m win_agent`` (or the ``win-agent`` console script)."""

from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="win-agent",
        description="Remote MCP tool server for debugging a Windows PC. "
                    "Point an MCP client (Claude Code / claude.ai) at it, debug, then stop.",
    )
    parser.add_argument("--host", default="0.0.0.0", help="bind host (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="bind port (default 8765)")
    parser.add_argument("--token", default=os.environ.get("WIN_AGENT_TOKEN", ""),
                        help="auth token (default: random, printed at startup)")
    parser.add_argument("--log", default=os.path.join(os.path.expanduser("~"), ".win-agent", "audit.jsonl"),
                        help="audit log path")
    parser.add_argument("--demo", action="store_true",
                        help="use canned fake outputs (for dev/smoke-testing on non-Windows)")
    args = parser.parse_args(argv)

    if args.demo:
        from .powershell import DemoBackend, set_backend
        set_backend(DemoBackend())
        print("[demo] using canned outputs — NOT real Windows data.\n")

    if sys.platform != "win32" and not args.demo:
        print("WARNING: not running on Windows. PowerShell/CIM tools will likely fail.\n"
              "         Use --demo to run with canned outputs for smoke-testing.\n",
              file=sys.stderr)

    from .server import serve
    serve(host=args.host, port=args.port, token=args.token or None, log_path=args.log)


if __name__ == "__main__":
    main()
