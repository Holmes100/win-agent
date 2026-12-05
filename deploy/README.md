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

On each Windows PC:

```powershell
win-agent.exe --relay wss://mcp.example.com --host-code mom-pc --token <fixed-secret>
```

From any agent, anywhere:

```bash
claude mcp add --transport http win-agent-mom-pc \
  https://mcp.example.com/host/mom-pc/mcp \
  --header "Authorization: Bearer <fixed-secret>"
```

Rules of thumb:

- **Host codes are permanent.** They live in `~/.win-agent/relay-hosts.json`
  on the relay; the first registration with a token OWNS the code, and later
  registrations must present the same token. Reboots/reconnects on the PC side
  re-attach to the same code.
- **Use a fixed `--token`** on relayed machines (a random per-launch token
  would invalidate the `claude mcp add` config on every restart).
- The MCP token still applies end-to-end (Authorization is forwarded
  untouched) — same semantics on LAN and relay.
- LAN-first: `/host/<code>/info` reports the machine's advertised LAN URL;
  when the agent client is on the same network, that direct URL is faster.
  The relay URL always works either way.
