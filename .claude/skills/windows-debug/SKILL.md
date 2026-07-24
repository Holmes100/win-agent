---
name: windows-debug
description: Diagnose and fix problems on a Windows PC through the connected win-agent MCP server — read event logs, blue screens, app crashes, processes, disk health, network, services, and updates; run PowerShell. Use when the user reports a Windows issue (crashes/BSOD, slowness, boot problems, network, a service not starting, Windows Update failing) and the win-agent MCP server is connected.
when_to_use: When the user asks to troubleshoot, diagnose, or fix a Windows machine, or mentions blue screen / BSOD / crash / freeze / slow / laggy / boot / startup / network down / can't connect / DNS / service won't start / Windows Update failing — and a win-agent MCP server (tools like get_system_info, get_bugcheck_events) is connected.
---

# Windows debugging via win-agent

You debug a Windows PC through a **win-agent** MCP server — an SSH-like endpoint
that exposes structured tools (`get_*`, `restart_service`, `run_command`, …).
**Prefer these curated tools over raw shell.**

## Prerequisite
A win-agent MCP server must be connected. You'll see tools like `get_system_info`
and `get_bugcheck_events`. If they're absent, tell the user to start win-agent on
the PC and add it:

```
claude mcp add --transport http win-agent http://<windows-ip>:8765/mcp \
  --header "Authorization: Bearer <token>"
```

## Core method (always)
1. **Read first.** Gather evidence with read-only tools before changing anything.
   Start with `get_system_info` (OS, uptime, RAM) to orient.
2. **Correlate, don't jump.** Cross-reference events, processes, and timeline —
   e.g. "all three blue screens fault the same driver within minutes of boot."
3. **Hypothesize → verify.** State the hypothesis, confirm with another tool
   before concluding or acting.
4. **Explain before you write.** For any change (restart a service, kill a
   process, registry edit, `sfc`/`dism`), say what you'll do and the impact,
   then run it. Prefer the smallest effective action.
5. **`run_command` is the escape hatch** — only when no curated tool fits.

Write actions are audited server-side; there is **no approval gate**, so be
deliberate and reversible where possible.

## Playbooks

### Blue screen / random reboot
1. `get_bugcheck_events` → note each **code, name, params, time**.
2. A **repeating code/driver** across events = prime suspect.
3. `list_minidumps` → `parse_minidump` the newest dump to confirm the faulting module.
4. `get_error_events` around the same times for corroborating errors.
5. Conclude: name the faulting driver/module + frequency; advise update/rollback/disable.
- Decode codes in [references/bugcheck-codes.md](references/bugcheck-codes.md).

### App keeps crashing
`get_app_crashes` → `faulting_application` + `faulting_module` + `exception_code`.
A repeating `ntdll.dll` / `0xc0000005` points at the app; a specific third-party
module points at that module.

### Slow / laggy / high resource use
1. `get_top_processes` (n=10) → CPU and memory hogs.
2. `get_disk_health` → unhealthy disk or a nearly full volume (`FreeGB`).
3. `get_system_info` — long uptime? a reboot may clear it.
4. Slow **boot**: `get_startup_items` (heavy autoruns).
Act on the biggest hog; `restart_service` / `kill_process` for a stuck process.

### Can't reach a host / website / DNS
1. `test_connectivity` host=<name> port=<443 or 80> → `PingSucceeded`? `TcpTestSucceeded`?
2. DNS suspect: `check_dns` name=<name> → does it resolve?
3. Widespread failures: local resolver → `flush_dns`, then re-test.
4. `get_error_events` for DNS/Dhcp/network providers in the window.

### Service won't start / misbehaving
1. `get_services` — inspect the `suspicious` list (Auto-start but Stopped).
2. Try `start_service` / `restart_service`.
3. `get_error_events` filtered to that service's provider and time.
4. Must auto-start: `set_service_startmode` Automatic.

### Windows Update failing
`get_update_status`, then `get_error_events` for `Microsoft-Windows-WindowsUpdateClient`.
Suspect system-file corruption → `run_sfc` then `run_dism` (server must be
**elevated**; both are slow).

### "Something's off" (triage)
`get_system_info` → `get_error_events` (last 24–48h) → read the top errors and
branch into one of the playbooks above.

## Tool quick-ref
- **Orient:** `get_system_info`
- **Crashes:** `get_bugcheck_events`, `get_app_crashes`, `get_error_events`, `list_minidumps`, `parse_minidump`
- **Performance:** `get_top_processes`, `get_disk_health`
- **Network:** `test_connectivity`, `check_dns`
- **State:** `get_services`, `get_startup_items`
- **Fixes:** `restart_service`, `stop_service`, `start_service`, `set_service_startmode`, `flush_dns`, `clear_temp_files`, `kill_process`, `disable_startup_item`, `run_sfc`, `run_dism`
- **Anything else:** `run_command(command, shell="powershell"|"cmd", timeout)`

## Limits & gotchas
- `parse_minidump`, `run_sfc`, `run_dism`, and HKLM writes need the server running **elevated** (admin).
- Event tools take `since_hours` / `top` / `levels` — scope them; never dump whole logs.
- `run_command` output is truncated; for big data pipe through `ConvertTo-Json` or `Select -First N`.
- Decode bugcheck codes: [references/bugcheck-codes.md](references/bugcheck-codes.md).
