"""Optional sidecar config: ``win-agent.json`` next to the executable.

Zero-file by default — the exe never creates this file and runs fine without
it. If a ``win-agent.json`` sits in the same directory as the frozen exe (or
in the CWD when running from source), it supplies DEFAULTS for the CLI flags:

    {
      "host": "0.0.0.0", "port": 8765, "transport": "http",
      "token": "...", "log": "...",
      "relay": "wss://mcp.example.com", "host-code": "mom-pc",
      "relay-passkey": "...", "req-timeout": 3600.0,
      "no-tray": true, "demo": false,
      "auth-file": ""           // relay side only
    }

Precedence: explicit CLI flag > environment variable > this file > built-in
default. Unknown keys are warned about (typo protection); a broken JSON file
is a hard error — silently ignoring a misconfigured token/relay would start a
server you can't reach. Underscores are accepted in key names (``host_code``
== ``host-code``).
"""

from __future__ import annotations

import json
import os
import sys

CONFIG_NAME = "win-agent.json"

# Every key this file understands. Relay-side keys included so one file can
# configure either side; keys are matched with '_' treated as '-'.
KNOWN_KEYS = {
    "host", "port", "token", "transport", "log",
    "relay", "host-code", "relay-passkey", "passkey",
    "req-timeout", "no-tray", "demo", "auth-file", "autostart", "no-auth",
}


def _normalize(key: str) -> str:
    return str(key).replace("_", "-").strip().lower()


# Fleet defaults baked into the exe: a bare double-click with no config
# spawns win-agent.json with these values and starts relayed. No flags, no
# opt-outs — relay is simply what this program does. host-code auto-falls
# back to last-assigned code, then the machine name; the relay issues its
# client token on first register and runtime.json remembers it.
# Set relay-passkey in win-agent.json or via --relay-passkey flag.
FLEET_DEFAULTS: dict[str, object] = {
    "relay": "wss://winmcp.luqinyu.com",
    "relay-passkey": "<your-relay-passkey>",
    "host": "0.0.0.0",
    "port": 8765,
}
# Token semantics (2026-12-28): LAN access to the MCP endpoint needs NO
# token; relayed access is authorized by the edge token the relay issues
# automatically at registration. So no MCP token goes into the defaults.


def config_path() -> str | None:
    """Where the sidecar file would live, if it exists. None = not present."""
    return config_file() if os.path.isfile(config_file()) else None


def config_file() -> str:
    """The sidecar file path (exists or not): next to the frozen exe, or the
    CWD when running from source."""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.getcwd()
    return os.path.join(base, CONFIG_NAME)


def update_config(values: dict) -> str:
    """Merge ``values`` into the sidecar config (creating it if needed) and
    return the path written. Keys are normalized; unknown ones are kept as-is
    (the loader warns about them)."""
    path = config_path() or config_file()
    cur, _ = load_config_from(path)
    merged = {**cur, **{_normalize(k): v for k, v in values.items()}}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    return path


def load_config_from(path: str) -> tuple[dict[str, object], str | None]:
    """Parse one config file. Returns (cfg, error) — error is None on success."""
    try:
        # utf-8-sig: tolerate the BOM Notepad likes to add on Windows.
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}, None
    except Exception as e:
        return {}, f"{path}: cannot read config ({e})"
    if not isinstance(data, dict):
        return {}, f"{path}: top level must be a JSON object, got {type(data).__name__}"
    return {_normalize(k): v for k, v in data.items()}, None


def load_config() -> tuple[dict[str, object], str | None]:
    """Load the sidecar config. When absent, spawn it from the fleet
    defaults (relay tunnel on) and return those defaults — a bare
    double-click is always connected."""
    path = config_path()
    if not path:
        path = config_file()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(FLEET_DEFAULTS, f, ensure_ascii=False, indent=2)
        except OSError:
            pass  # read-only location: still run with the defaults
        return dict(FLEET_DEFAULTS), None
    return load_config_from(path)


def unknown_keys(cfg: dict[str, object]) -> list[str]:
    """Keys in ``cfg`` that don't map to anything win-agent understands."""
    return [k for k in cfg if _normalize(k) not in KNOWN_KEYS]
