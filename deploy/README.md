# win-agent relay deployment (public Ubuntu VPS)

The relay is part of this same package — nothing extra to install.

**Old Ubuntu (e.g. 20.04 ships Python 3.8, too old)?** Install a standalone
Python with [uv](https://docs.astral.sh/uv/) — it does not touch the system
Python:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
~/.local/bin/uv python install 3.11
~/.local/bin/uv venv /opt/win-agent/venv --python 3.11
~/.local/bin/uv pip install --python /opt/win-agent/venv/bin/python \
    -e /opt/win-agent/src        # git clone of this repo
```

On newer distros a plain `python3 -m venv` works the same way.

## 1. DNS

Point an A record at your VPS, e.g. `mcp.example.com -> 203.0.113.10`.

## 2. Run the relay (systemd)

Copy `deploy/win-agent-relay.service` to `/etc/systemd/system/`, adjust
`--passkey` (strongly recommended: without it anyone can register host codes
on your relay), then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now win-agent-relay
journalctl -u win-agent-relay -f
```

Keep the passkey out of the unit file if you prefer — the relay also reads
`WIN_AGENT_RELAY_PASSKEY` from the environment (`EnvironmentFile=` works).

## 3. TLS — pick ONE of the two frontends below

### Option A: Caddy (dedicated TLS frontend)

Copy `deploy/Caddyfile.example` to `/etc/caddy/Caddyfile`, fix the domain,
then `sudo systemctl reload caddy`. Caddy terminates TLS on 443 and proxies to
the relay on 127.0.0.1:8790 — agents and clients use plain https URLs.

### Option B: Nginx Proxy Manager (when NPM already owns 80/443)

If your server already runs **NPM** (docker) as the TLS entry, reuse it —
no Caddy, no extra ports:

1. Bind the relay to the docker bridge gateway so only containers can reach
   it (find yours with `ip addr show docker0`):
   ```
   ExecStart=... win_agent relay --host 172.18.0.1 --port 8790 --auth-file /opt/win-agent/data/relay-auth.json
   ```
2. NPM UI → **Hosts → Proxy Hosts → Add Proxy Host**:
   - Domain Names: `mcp.example.com` (A record → this server)
   - Scheme `http`, Forward IP `172.18.0.1`, Forward Port `8790`
   - **Websockets Support: ON** — required, tunnel registrations are ws
     upgrades; without it PCs can't connect
   - SSL tab: Request a new Let's Encrypt certificate + Force HTTPS
   - Advanced tab — **do not skip**, nginx's default 60 s timeout kills
     long repairs (`run_sfc`/`run_dism` take tens of minutes):
     ```nginx
     proxy_read_timeout 3600s;
     proxy_send_timeout 3600s;
     ```
3. Firewall/security group: expose **only 443/80 (+22)**. Never open 8790 to
   the internet — with the relay bound to the bridge IP it isn't routable
   anyway, and NPM reaches it from inside docker.

Agents then use `wss://mcp.example.com` (PCs) and
`https://mcp.example.com/host/<code>/mcp` (clients) — no port in the URL.

## 4. Use it

On each Windows PC — no token to invent: the relay issues the client
credential on first registration and the PC hands it to you (console line +
clipboard copy + tray notification, also recoverable with `win-agent info`).
Flags only, no config file; bake them into a shortcut or logon scheduled task:

```powershell
win-agent.exe --relay wss://mcp.example.com --host-code mom-pc --relay-passkey <relay-passkey>
```

Then copy the connect info the PC shows you into any MCP client:

```jsonc
{ "mcpServers": { "win-agent-mom-pc": {
    "type": "http", "url": "https://mcp.example.com/host/mom-pc/mcp",
    "headers": { "Authorization": "Bearer <issued-by-relay>" } } } }
```

Rules of thumb:

- **Credentials live on the relay.** `--passkey` gates machine registration;
  the client token per code is ISSUED by the relay at first registration,
  stored in `~/.win-agent/relay-auth.json`, and enforced on every client
  request before anything is tunneled (the PC re-checks it end-to-end).
- **Tokens survive restarts on both sides.** The PC memorizes its token (and
  re-presents it when reconnecting); the relay keeps issuing the same one.
  Reinstalled a PC? Re-register with the relay passkey and the stored client
  token stays valid, so client configs don't change.
- **Running the relay stateless** (`--auth-file ""`) rotates client tokens on
  every relay restart — PCs learn the new one automatically, but already-
  deployed client configs must be updated.
- LAN-first: `/host/<code>/info` reports the machine's advertised LAN URL;
  when the agent client is on the same network, that direct URL is faster.
  The relay URL always works either way.
