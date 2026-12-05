# win-agent relay deployment (public Ubuntu VPS)

The relay is part of this same package — nothing extra to install:

```bash
sudo apt install -y python3 python3-pip caddy
pip3 install win-agent        # or: git clone + pip3 install .
```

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

## 3. TLS with Caddy (auto-HTTPS)

Copy `deploy/Caddyfile.example` to `/etc/caddy/Caddyfile`, fix the domain,
then `sudo systemctl reload caddy`. Caddy terminates TLS on 443 and proxies to
the relay on 127.0.0.1:8790 — agents and clients use plain https URLs.

## 4. Use it

On each Windows PC (flags only — no config file; bake them into a shortcut or
a logon scheduled task):

```powershell
win-agent.exe --relay wss://mcp.example.com --host-code mom-pc --token <fixed-secret>
```

From any agent, anywhere — the same two fields every MCP client takes:

```jsonc
{ "mcpServers": { "win-agent-mom-pc": {
    "type": "http", "url": "https://mcp.example.com/host/mom-pc/mcp",
    "headers": { "Authorization": "Bearer <fixed-secret>" } } } }
```

Rules of thumb:

- **Host codes are permanent in practice.** By default the relay is fully
  stateless (no files): after a relay restart, each PC's tunnel reconnects
  automatically within seconds and re-claims its code. The first registration
  with a token owns the code while it lives; later registrations must present
  the same token. Optionally pass `--hosts-file <path>` to persist ownership
  across relay restarts even when a PC is offline during the restart.
- **Use a fixed `--token`** on relayed machines (a random per-launch token
  would invalidate the client config on every restart).
- The MCP token still applies end-to-end (Authorization is forwarded
  untouched) — same semantics on LAN and relay.
- LAN-first: `/host/<code>/info` reports the machine's advertised LAN URL;
  when the agent client is on the same network, that direct URL is faster.
  The relay URL always works either way.
