# win-agent

**A remote MCP tool server that lets an external agent diagnose and fix a Windows PC.**

It is **not** an agent. It is an SSH-like endpoint that runs on the machine
being debugged: start it, point **any MCP client** at it, let the agent inspect
and repair the PC, then shut it down.

Compared to a plain SSH session it gives the agent **structured, discoverable
tools** instead of a raw shell — e.g. `get_bugcheck_events` returns parsed
blue-screen records, not console text you have to scrape.

> Use once, then discard. Generate a one-time token, debug, Ctrl+C. Don't leave
> it running on a public network.

## Install (on the Windows PC)

**Easiest — download the prebuilt `.exe`** (no Python needed):

Grab `win-agent.exe` from the latest [GitHub Release](https://github.com/Holmes100/win-agent/releases/latest),
unblock it (right-click → Properties → **Unblock**), and double-click — it runs
as a tray icon (see *Run*).

**From source** (Python 3.11+):

```powershell
git clone https://github.com/Holmes100/win-agent
cd win-agent
py -m pip install -e .
py -m win_agent --host 0.0.0.0 --port 8765
```

On Windows the `pywin32` / `pystray` / `pillow` deps are pulled in automatically.
To build the `.exe` yourself, see *Build* below.

## Run

```powershell
py -m win_agent --host 0.0.0.0 --port 8765
```

At startup it prints the URL, a **one-time token**, the audit-log path, and
ready-to-paste connect info for your MCP client. Override the token with
`--token ...` or `WIN_AGENT_TOKEN=...`.

**Packaged `.exe` (Windows):** runs as a taskbar **tray icon** — no console
window. Right-click the icon to copy the connect info / token, open the info
page, view the audit log, or stop the server. `--no-tray` runs headless (no
icon); console output then goes to `win-agent.stdout.log` beside the audit log.

A second launch on the same port **won't start a doomed duplicate** — it detects
the running instance and tells you (system-tray message on Windows) instead of
failing on bind. `win-agent info` prints the running instance's URL/token/pid —
useful for headless/SSH runs with no tray.

### Connect any MCP client

Two fields, same in every MCP client (Claude, Cursor, VS Code, … — the config
key names vary slightly, the values don't):

```
URL:    http://<windows-ip>:8765/mcp
Header: Authorization: Bearer <token>
```

Example in the common MCP-JSON config shape:

```json
{ "mcpServers": { "win-agent": {
    "type": "http", "url": "http://<windows-ip>:8765/mcp",
    "headers": { "Authorization": "Bearer <token>" } } } }
```

(For a home PC, expose the port over Tailscale / a tunnel rather than the open
internet.)

Then just ask the agent, e.g.:

- *"Why has my PC been blue-screening this week?"* → it calls
  `get_bugcheck_events`, correlates the codes/times, then `parse_minidump`.
- *"It's sluggish after boot."* → `get_top_processes`, `get_disk_health`.
- *"I can't reach github.com."* → `test_connectivity`, `check_dns`, then
  `get_proxy_config` / `get_hosts_file`; if the stack itself is corrupted,
  `reset_winsock` / `reset_tcpip` (audited) and `get_pending_reboot` after.
- *"My C: drive is full."* → `scan_large_items` (drill into the big folders),
  then `empty_recycle_bin` / `clean_component_store` as appropriate (audited).
- *"Windows updates keep failing."* → `get_update_history` to confirm the
  failure pattern, then `reset_update_components` (audited) + reboot.
- *"Restart the print spooler."* → `restart_service` (audited).

For the heavier write tools, the descriptions tell the agent to take a
`create_restore_point` first — encourage that flow; it's the user's rollback.

### Local (stdio) mode — works when the network is broken

The HTTP endpoint above needs the agent to reach this PC over the network —
which is exactly what's missing when you're fixing a connectivity problem. In
**stdio mode** the MCP client spawns win-agent as a local subprocess: no token,
no port, nothing leaves the machine, and it runs with the network fully down.

Point the client's *stdio server* entry at the executable:

```json
{ "mcpServers": { "win-agent": {
    "command": "C:\\path\\win-agent.exe", "args": ["--transport", "stdio"] } } }
```

(or `["py", "-m", "win_agent", "--transport", "stdio"]` from source)

Same tools, same audit log — just no network in the loop. (Not available in
the windowed `.exe` build, which has no stdio pipes — use the HTTP server
there, or run `py -m win_agent` from source.)

### Relay mode — reach the PC from anywhere (NAT traversal)

For machines you manage long-term (family PCs, your own box on another
network), win-agent can publish itself through a **relay on a public Ubuntu
box** under a fixed **host code** — no port-forwarding, no public IP, no
inbound firewall hole on the PC. The PC makes one **outbound-only** websocket
to the relay; the relay pipes MCP requests down that tunnel.

```
agent ──> https://mcp.example.com/host/mom-pc/mcp ──> relay (Ubuntu VPS)
                                                          │ outbound wss (PC dialed out)
                                                          ▼
                                                     win-agent on the PC
```

```powershell
# On the Windows PC — no token needed: the relay issues one on first
# registration and the PC surfaces it for your MCP client.
win-agent.exe --relay wss://mcp.example.com --host-code mom-pc
# If the relay runs with --passkey, register machines with:
#   ... --relay-passkey <the-relay-passkey>
```

```jsonc
// From any agent, anywhere — LAN or internet, same two fields as always:
{ "mcpServers": { "win-agent-mom-pc": {
    "type": "http", "url": "https://mcp.example.com/host/mom-pc/mcp",
    "headers": { "Authorization": "Bearer MYSECRET" } } } }
```

Two credentials, two distinct jobs:

- **PC access token** (default random + persisted across restarts) — the
  credential agents use against the PC's tools. Checked by the PC on every
  request, LAN or relayed.
- **Relay client token** (issued by the relay at first registration) — the
  **edge/anti-freeload** gate: the relay checks it before tunneling anything.

The relay edge accepts EITHER token, so agents use the PC access token
everywhere. The PC hands you the ready-made connect info (console +
clipboard + tray + `win-agent info`) listing both URLs — LAN first, relay
as fallback.

**Machine identity (no more name-2-3-4 chains):** the default host code is
the PC's own computer name. On a collision the relay assigns a suffix
(`name-2`) and the PC persists it together with its computer name — that
pair is the machine's identity anchor:

- same computer name on the next registration → the machine keeps its
  identity (even after an OS reinstall that wiped its runtime state)
- a DIFFERENT computer name on the next registration (you copied the exe
  and its state to another PC) → the identity resets to that PC's own
  name; the old code stays with the old machine
- renaming via `Setup relay…` migrates ownership: the new code inherits
  the old code's credentials and the old code is deleted

```jsonc
// what the PC hands you after registering (also copied to its clipboard):
{ "mcpServers": { "win-agent-mom-pc": {
    "type": "http", "url": "https://mcp.example.com/host/mom-pc/mcp",
    "headers": { "Authorization": "Bearer <issued-by-relay>" } } } }
```

When the agent client is on the same LAN, `GET /host/<code>/info` reports the
machine's direct LAN URL — try that first for speed; the relay URL always
works. Setting up the relay side is one service + one Caddy line — full
walkthrough in [`deploy/README.md`](deploy/README.md). Set the relay's
`--passkey`, or anyone who finds your relay can register unused codes.

### Autostart & token rotation

**Autostart (optional, per-user):** toggle **"Autostart at logon"** from the
tray menu, or launch once with `--autostart` — the exact command line you
used (relay, host-code, token, all of it) is registered in the HKCU Run key;
no admin needed. Manage later from the tray or:

```bash
win-agent autostart status
win-agent autostart off
```

**Tokens persist across restarts:** a token you didn't specify is generated
once and reused from the runtime state — client configs survive restarts.

**Administrator rights:** uninstallers and system repairs need admin. The
tray menu's **"Restart as administrator… (one UAC)"** relaunches win-agent
elevated — you accept UAC ONCE, and everything afterwards (including the
agent's own repairs and silent MSI uninstalls) runs without further
prompts. The tray title shows **[admin]** while elevated. The Autostart
toggle adapts too: an elevated instance registers a logon Task Scheduler
task with `/RL HIGHEST` (the HKCU Run key cannot start programs elevated),
so it comes back as admin after reboot.

**Rotation ("change the lock"):** the tray menu's **Rotate access token**
button hot-swaps the credential while running — old configs die instantly,
the new token is persisted, the relay's registered hash updates via
re-registration, and the fresh connect info lands in your clipboard.
`--no-auth` setups have nothing to rotate (the button is hidden).

### Configuration: flags first, zero files by default

Everything is command-line flags — the exe never writes configuration anywhere.
When flags get repetitive (autostart, several machines), two opt-in carriers,
both living **outside** the exe:

1. **Environment variables** — `WIN_AGENT_TOKEN`, `WIN_AGENT_RELAY_PASSKEY`.
2. **Optional sidecar file** — a `win-agent.json` **next to the exe** (in the
   CWD when running from source) supplying defaults for every flag:

   ```json
   {
     "relay": "wss://mcp.example.com",
     "host-code": "mom-pc",
     "token": "MYSECRET",
     "no-tray": true
   }
   ```

   Precedence: **explicit flag > env var > sidecar file > built-in default**.
   Unknown keys are warned about (typo protection); broken JSON is a hard
   error — silently ignoring a misconfigured token would start a server you
   can't reach. Underscores work too (`host_code` == `host-code`). Delete the
   file and you're back to the pure zero-file state. The relay on Ubuntu reads
   the same file (`passkey`, `port`, `hosts-file`, …).

The only files win-agent ever *writes* are its own logs/state (audit trail,
runtime info) — never configuration. For autostart, a shortcut or scheduled
task with flags still works exactly the same:

```powershell
schtasks /Create /TN "win-agent relay" /SC ONLOGON /RL HIGHEST /F ^
  /TR "C:\path\win-agent.exe --no-tray"
```

### Companion skill (optional, Claude Code only)

The tools work with **any** MCP client. The [`.claude/skills/windows-debug/`](.claude/skills/windows-debug)
directory is an optional extra for Claude Code users: it encodes the diagnostic
playbooks (read-first → correlate → hypothesize → verify → explain-before-write)
plus a bugcheck cheat-sheet. Copy it to the machine where your agent runs and
invoke it with `/windows-debug`, or let it auto-trigger on Windows issues.

Tip: once you know your server's tool prefix (e.g. `mcp__win-agent__*`), add it to
the skill frontmatter `allowed-tools` to skip per-call permission prompts.

## Connectivity & security software (if the agent can't connect)

The server listens on `0.0.0.0:8765`, but several things on a real Windows box
can block an external agent from reaching it. If the connector times out, check
in order. (The server itself accepts LAN/remote clients by default — its
DNS-rebinding host check is disabled and the **one-time token is the only access
gate**, so nothing extra is needed server-side for a remote agent to connect.)

**1. Windows Firewall — open the port (run elevated):**

```powershell
New-NetFirewallRule -DisplayName "win-agent" -Direction Inbound -LocalPort 8765 -Protocol TCP -Action Allow
```

**2. Network profile.** If the adapter is on the **Public** profile, inbound is
locked down harder. For a trusted LAN, switch to Private:

```powershell
Get-NetConnectionProfile                                         # see InterfaceAlias + NetworkCategory
Set-NetConnectionProfile -InterfaceAlias WLAN -NetworkCategory Private
```

**3. Third-party security suites (common gotcha).** Products like 360 / 火绒 /
电脑管家 ship their *own* firewall that blocks inbound **independently** of the
Windows rule above, and can even kill SSH sessions or drop loopback/tunnel
traffic. If the port rule looks right but you still time out, add `win-agent.exe`
(and port 8765) to that product's allowlist, or temporarily exit it to confirm
it's the cause.

**4. Unsigned-exe warnings.** SmartScreen / AV may flag the unsigned PyInstaller
exe — allow it, or sign it (see *Build* below).

**Prefer not to expose a port? Tunnel instead** — only the agent needs to reach
the server:

- **SSH local forward** (OpenSSH is already on the box), run on the agent host:
  `ssh -N -L 8765:127.0.0.1:8765 <user>@<windows-ip>`, then point the agent at
  `http://127.0.0.1:8765/mcp`. (If a security suite breaks even this, allowlist
  sshd / loopback there too.)
- **Tailscale** on both ends → point the agent at the Windows box's Tailscale IP.
  Encrypted; no router port-forward needed.

> `sfc` / `dism` / registry writes need elevation — start the server (or `.exe`)
> as Administrator for those tools to succeed.

## Tools

**Read** (safe): `get_system_info`, `get_bugcheck_events`, `get_app_crashes`,
`get_error_events`, `list_minidumps`, `parse_minidump`, `get_top_processes`,
`get_disk_health`, `test_connectivity`, `check_dns`, `get_services`,
`get_startup_items`, `get_pending_reboot`, `get_restore_status`,
`get_proxy_config`, `get_hosts_file`, `get_wifi_status`, `scan_large_items`,
`analyze_component_store`, `get_update_history`.

**Write** (audited, no approval gate by design): `restart_service`,
`stop_service`, `start_service`, `set_service_startmode`, `flush_dns`,
`clear_temp_files`, `kill_process`, `disable_startup_item`, `run_sfc`,
`run_dism`, `create_restore_point`, `reset_winsock`, `reset_tcpip`,
`restart_adapter`, `clean_component_store`, `empty_recycle_bin`,
`reset_update_components`.

**Escape hatch**: `run_command(command, shell, timeout)` — run any
PowerShell/cmd. Use it when no curated tool fits.

## Safety model (intentionally light)

- One-time bearer token gates `/mcp` (header **or** `?token=` for browsers);
  in stdio mode nothing is exposed over the network at all; in relay mode the
  PC only dials OUT (no inbound port) and the credential is issued & stored on
  the relay, enforced there BEFORE tunneling and re-checked end-to-end by the
  PC.
- **No per-action approval** — the server trusts its authenticated caller.
- Every write + `run_command` is appended to `~/.win-agent/audit.jsonl`
  (timestamp, tool, exact command, args, result).
- Heavier repairs expect a `create_restore_point` first — the tool
  descriptions tell the agent to take one, giving the user a rollback path.
- `run_sfc` / `run_dism` / registry writes / `netsh` resets need elevation —
  run the server elevated if you want those to succeed.

## Develop & test

On a non-Windows dev box, unit tests run with mocked PowerShell output:

```bash
python -m pip install -e ".[dev]"
python -m pytest            # 76 tests, all pure-logic + server assembly + relay/tunnel e2e
```

Smoke-test the server locally with canned data:

```bash
py -m win_agent --demo --host 127.0.0.1 --port 8765 --token demo
# then in another shell: list tools / call get_system_info over MCP
```

Cross-platform tools (`get_top_processes`) return real data even in demo mode;
PowerShell/CIM tools return the canned `DemoBackend` outputs.

## How it fits together

```
win_agent/
  powershell.py   run_command()/run_ps() — injectable backend (tests/demo)
  server.py       FastMCP + pure-ASGI bearer-token middleware + uvicorn; serve_stdio() for local mode
  tunnel.py       outbound tunnel client (--relay): publish this PC via a public relay
  relay_server.py the relay itself (`win-agent relay` on an Ubuntu VPS; see deploy/)
  audit.py        append-only JSONL audit log
  tools/          one module per concern; each parse_* is a pure function
    events.py     BugCheck / app-crash / error parsing
    minidump_tool list + parse .dmp (faulting module)
    network.py    connectivity reads (ping / DNS)
    network_repair proxy/hosts/WiFi inspection + winsock/TCP-IP reset, adapter restart
    restore.py    system restore points + pending-reboot detection
    storage.py    disk-usage scan, WinSxS analyze/clean, recycle bin
    wupdate.py    update history + update-component reset
    ...
deploy/           systemd unit + Caddyfile for the public relay
```

## Build a single Windows `.exe`

> **Windows 7 builds are DIFFERENT**: they must be produced on the Win7
> machine's build factory (`C:\Users\Administrator\wa-build`) — a dev-box
> build is dead on arrival on Win7. See **AGENTS.md** for the full recipe
> and the PS 2.0 compatibility rules.

PyInstaller can bundle the server into one `.exe` that runs without Python.
**It must be built on Windows** (no cross-compile). On a Windows box:

```powershell
py -m pip install pyinstaller
py -m pip install -e .
pyinstaller --clean win-agent.spec
dist\win-agent.exe --host 0.0.0.0 --port 8765
```

The spec (`win-agent.spec`) already `collect_all`s the dynamic-import-heavy
deps (`mcp`, `starlette`, `uvicorn`, `sse_starlette`, …), bundles the tray
deps (`pystray`, `PIL`), and builds a **windowed** exe (`console=False`) so the
tray icon is the UI and no console pops up. Notes:

- `sfc` / `dism` / HKLM registry writes need elevation — either run the exe as
  Administrator, or uncomment `uac_admin=True` in the spec to always elevate.
- One-file PyInstaller exes are sometimes flagged by SmartScreen/AV; signing
  with a code-signing certificate silences that.

## Roadmap (not yet built)

- `sfc`/`dism` progress streaming.
- Deeper minidump analysis (call-stack, WinDbg `!analyze` bridge).
- Defender status + on-demand scan, PnP problem-device enumeration,
  audio diagnostics.
