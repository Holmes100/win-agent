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

    # Subcommand: `win-agent stop` — kill every other win-agent process.
    # Dispatched BEFORE the single-instance mutex on purpose: it must work
    # even when a running instance holds that mutex.
    if raw and raw[0] == "stop":
        from .instances import stop_all_others
        killed = stop_all_others(protect={os.getpid()})
        if killed:
            print(f"terminated {len(killed)} win-agent process(es): {killed}")
        else:
            print("no other win-agent processes found")
        return

    # Subcommand: `win-agent update [<url> [sha256]]` — download a new exe,
    # stop siblings, swap (old renamed to .bak) and relaunch. Never touches
    # the singleton mutex (must work while another instance holds it).
    # With no url, the release manifest is consulted and this machine's OS
    # picks the artifact (Win7 gets the python-3.11 "win7" channel build).
    if raw and raw[0] == "update":
        from .instances import self_update
        url = raw[1] if len(raw) > 1 else ""
        want = raw[2] if len(raw) > 2 else None
        if not url:
            from .instances import pick_update_artifact
            picked = pick_update_artifact()
            if "error" in picked:
                print(f"cannot pick an update: {picked['error']}")
                print("usage: win-agent update [<url> [sha256]]")
                return
            url = picked["url"]
            want = picked.get("sha256")
            print(f"picked the '{picked.get('channel', '?')}' build "
                  f"(v{picked.get('version', '?')}) for this OS")
        print(f"self-update from {url} ...")
        r = self_update(url, want)
        print(f"self-update: {r}")
        return

    # Subcommand: `win-agent autostart off|status` — manage the HKCU Run entry.
    # Turning it ON happens via the `--autostart` launch flag (it registers the
    # exact command line you launched with) or the tray menu toggle.
    if raw and raw[0] == "autostart":
        action = raw[1] if len(raw) > 1 else "status"
        from . import autostart
        if action == "on":
            print("to enable autostart, launch the server with --autostart "
                  "(registers this exact command line), or use the tray toggle")
            return
        if action == "off":
            print("removed" if autostart.disable() else "was not enabled")
            return
        cmd = autostart.current_command()
        print(f"autostart: {'ON' if cmd else 'OFF'}"
              + (f"\n  command: {cmd}" if cmd else ""))
        return

    # Subcommand: `win-agent relay` — the public forwarder (run on an Ubuntu VPS).
    if raw and raw[0] == "relay":
        from . import appconfig
        cfg, cfg_err = appconfig.load_config()
        if cfg_err:
            print(f"ERROR: {cfg_err}", file=sys.stderr)
            sys.exit(2)
        if cfg:
            unknown = appconfig.unknown_keys(cfg)
            if unknown:
                print(f"WARNING: {appconfig.CONFIG_NAME}: ignoring unknown key(s): "
                      f"{', '.join(unknown)}", file=sys.stderr)
            print(f"[config] using {appconfig.CONFIG_NAME}: {', '.join(sorted(cfg))}")

        ap = argparse.ArgumentParser(
            prog="win-agent relay",
            description="Relay server: forward MCP traffic to win-agent machines "
                        "connected out under a fixed host code. Put Caddy/nginx in "
                        "front for TLS (see deploy/ in the repo).",
        )
        ap.add_argument("--host", default=cfg.get("host", "127.0.0.1"),
                        help="bind host (default 127.0.0.1 — behind Caddy/nginx)")
        ap.add_argument("--port", type=int, default=cfg.get("port", 8790),
                        help="bind port (default 8790)")
        ap.add_argument("--auth-file",
                        default=cfg.get("auth-file", os.path.join(os.path.expanduser("~"), ".win-agent", "relay-auth.json")),
                        help="where issued client tokens persist (code -> token). Pass "
                             "empty string \"\" to run fully stateless — tokens then "
                             "rotate on every relay restart and deployed client configs "
                             "must be updated")
        ap.add_argument("--passkey",
                        default=os.environ.get("WIN_AGENT_RELAY_PASSKEY")
                        or cfg.get("passkey") or cfg.get("relay-passkey") or "",
                        help="require this passkey for registrations "
                             "(WIN_AGENT_RELAY_PASSKEY env works too)")
        ap.add_argument("--req-timeout", type=float,
                        default=cfg.get("req-timeout", 3600.0),
                        help="seconds to wait for the agent to answer one request")
        args = ap.parse_args(raw[1:])
        from .relay_server import serve_relay
        serve_relay(host=args.host, port=args.port, auth_file=args.auth_file,
                    passkey=args.passkey, req_timeout=args.req_timeout)
        return

    # Optional sidecar config (win-agent.json next to the exe / in CWD) —
    # supplies DEFAULTS; explicit CLI flags and env vars still win.
    from . import appconfig
    cfg, cfg_err = appconfig.load_config()
    if cfg_err:
        print(f"ERROR: {cfg_err}", file=sys.stderr)
        sys.exit(2)
    if cfg:
        unknown = appconfig.unknown_keys(cfg)
        if unknown:
            print(f"WARNING: {appconfig.CONFIG_NAME}: ignoring unknown key(s): "
                  f"{', '.join(unknown)}", file=sys.stderr)
        print(f"[config] using {appconfig.CONFIG_NAME}: {', '.join(sorted(cfg))}")

    parser = argparse.ArgumentParser(
        prog="win-agent",
        description="Remote MCP tool server for debugging a Windows PC. "
                    "Point any MCP client at it, debug, then stop.",
    )
    parser.add_argument("--host", default=cfg.get("host", "0.0.0.0"),
                        help="bind host (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=cfg.get("port", 8765),
                        help="bind port (default 8765)")
    parser.add_argument("--transport", choices=("http", "stdio"),
                        default=cfg.get("transport", "http"),
                        help="http = remote MCP endpoint (default); stdio = local mode, "
                             "the MCP client spawns win-agent as a subprocess (no token/port, "
                             "works with the network down)")
    parser.add_argument("--token",
                        default=os.environ.get("WIN_AGENT_TOKEN") or cfg.get("token", ""),
                        help="access token for this PC's tools (default: random, "
                             "printed/shown at startup). When relaying, this is the "
                             "credential agents use — the relay additionally issues "
                             "its own edge token automatically")
    parser.add_argument("--relay", default=cfg.get("relay", ""),
                        help="publish this machine through a public relay for NAT traversal "
                             "(wss://relay.example.com); requires --host-code. The relay "
                             "forwards /host/<code>/mcp to this PC over an outbound-only "
                             "websocket; the MCP token still applies end-to-end")
    parser.add_argument("--host-code", default=cfg.get("host-code", ""),
                        help="fixed identity at the relay (e.g. mom-pc); lowercase letters/"
                             "digits/hyphens. Re-registering requires the same --token, so "
                             "use a fixed token when relaying")
    parser.add_argument("--relay-passkey",
                        default=os.environ.get("WIN_AGENT_RELAY_PASSKEY")
                        or cfg.get("relay-passkey", ""),
                        help="relay registration passkey, if the relay requires one")
    parser.add_argument("--req-timeout", type=float,
                        default=cfg.get("req-timeout", 3600.0),
                        help="max seconds one relayed MCP request may take (run_sfc is slow)")
    parser.add_argument("--log",
                        default=cfg.get("log", os.path.join(os.path.expanduser("~"), ".win-agent", "audit.jsonl")),
                        help="audit log path")
    parser.add_argument("--demo", action="store_true", default=bool(cfg.get("demo", False)),
                        help="canned fake outputs (for dev/smoke-testing on non-Windows)")
    parser.add_argument("--no-tray", action="store_true", default=bool(cfg.get("no-tray", False)),
                        help="don't show the system-tray icon (Windows); run headless")
    parser.add_argument("--autostart", action="store_true", default=bool(cfg.get("autostart", False)),
                        help="register this exact command line for autostart at logon "
                             "(HKCU Run key; toggle later from the tray menu or "
                             "`win-agent autostart off`)")
    args = parser.parse_args(raw)

    # A frozen, windowed (.exe with console=False) build has no stdout. Detect that
    # *before* redirecting (a windowed launch gets a status popup), then redirect to a
    # log file so banner/uvicorn output is captured instead of crashing print().
    windowed = sys.platform == "win32" and sys.stdout is None
    if sys.stdout is None:
        logdir = (os.path.dirname(os.path.abspath(args.log))
                  or os.path.join(os.path.expanduser("~"), ".win-agent"))
        os.makedirs(logdir, exist_ok=True)
        f = open(os.path.join(logdir, "win-agent.stdout.log"), "a",
                 buffering=1, encoding="utf-8", errors="replace")
        sys.stdout = f
        sys.stderr = f

    if args.demo:
        from .powershell import DemoBackend, set_backend
        set_backend(DemoBackend())
        print("[demo] using canned outputs — NOT real Windows data.\n")

    # host_code needs no flag: explicit --host-code/config wins, else the
    # code assigned last time, else the machine name (resolved in serve()).
    if args.host_code and not args.relay:
        parser.error("--host-code requires --relay (without a relay the machine "
                     "name is only needed at the relay)")
    if args.relay and args.host_code:
        # empty host_code is FINE: serve() falls back to the relay-assigned
        # code from last run, then to the sanitized machine name
        from .tunnel import validate_host_code
        err = validate_host_code(args.host_code)
        if err:
            parser.error(f"--host-code: {err}")
        if not args.token:
            print("NOTE: no --token set — one is generated once and persisted, so "
                  "client configs keep working across restarts. Rotate it anytime "
                  "from the tray, or turn verification off there too "
                  "('Require access token').\n", file=sys.stderr)

    if sys.platform != "win32" and not args.demo:
        print("WARNING: not running on Windows. PowerShell/CIM tools will likely fail.\n"
              "         Use --demo to run with canned outputs for smoke-testing.\n",
              file=sys.stderr)

    if args.autostart:
        from . import autostart
        if autostart.enable():
            print(f"[autostart] will start at logon: {autostart.current_command()}")
        else:
            print("[autostart] not supported on this platform", file=sys.stderr)

    # single-instance arbitration: win the mutex or exit quietly. Killing
    # rivals from the startup path caused mutual-assured-destruction loops
    # when two instances started together (2026-12-26 HP: the tunnel flapped
    # forever because each side terminated the other).
    from .instances import acquire_singleton, terminate_previous
    mutex = acquire_singleton()
    if mutex is None:
        print("another win-agent instance is already running — exiting "
              "without disturbing it")
        return
    killed = terminate_previous()
    if killed:
        print(f"cleaned up leftover instance(s): pids {killed}")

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
          log_path=args.log, want_tray=want_tray, windowed=windowed,
          relay=args.relay, host_code=args.host_code,
          relay_passkey=args.relay_passkey, req_timeout=args.req_timeout,
          no_auth=cfg.get("no-auth", False))


if __name__ == "__main__":
    main()
