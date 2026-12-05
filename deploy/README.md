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
