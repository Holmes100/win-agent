---
name: windows-debug
description: Diagnose and fix problems on a Windows PC through the connected win-agent MCP server — read event logs, blue screens, app crashes, processes, disk health, network, services, and updates; free up disk space; run PowerShell. Use when the user reports a Windows issue (crashes/BSOD, slowness, boot problems, network, a service not starting, Windows Update failing, low disk space / cleanup) and the win-agent MCP server is connected.
when_to_use: When the user asks to troubleshoot, diagnose, or fix a Windows machine, or mentions blue screen / BSOD / crash / freeze / slow / laggy / boot / startup / network down / can't connect / DNS / service won't start / Windows Update failing / disk full / low disk space / 清理磁盘 / C盘满了 / 磁盘空间不足 — and a win-agent MCP server (tools like get_system_info, get_bugcheck_events) is connected.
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

### Freeing up disk space
1. `get_disk_health` → see `FreeGB` per volume; note which drive is low.
2. **Find the real local hogs** with `run_command` — but mind the OneDrive
   gotcha below; size only files that are physically local:
   ```powershell
   Get-ChildItem C:\ -Recurse -Force -File -EA SilentlyContinue |
     Where-Object { ($_.Attributes -band 0x1000) -eq 0 } |  # NOT a cloud placeholder
     Sort-Object Length -Descending | Select-Object -First 20 |
     ForEach-Object { [math]::Round($_.Length/1GB,2).ToString()+' GB  '+$_.FullName }
   ```
   Also check top folders: replace the inner loop with a per-folder `Measure-Object Length -Sum`.
3. Safe to clean directly: `clear_temp_files`; Delivery Optimization cache
   (`...\DeliveryOptimization\Cache\*`); hibernation (`powercfg /h off`, frees
   `hiberfil.sys`); Windows Update download cache (`SoftwareDistribution\Download`).
4. **Never auto-delete user data.** List the big files, say what each is, and
   **confirm with the user before deleting**. Prefer **moving** large files to
   another drive (`robocopy <src> <dst> /MOV /R:1 /W:1`) over deleting them.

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
- To see other users' profiles, system files, or shadow copies, the instance must
  also be **elevated** — a normal-user instance is blind to them and will
  undercount disk usage and miss other users' big files.
- **OneDrive Files On-Demand placeholders** report their full logical size to
  `Get-ChildItem` but occupy ~0 local bytes, and **copying/moving them downloads
  them from the cloud**. To measure *real* local usage, filter out offline files:
  `Where-Object { ($_.Attributes -band 0x1000) -eq 0 }`. Never "move" OneDrive
  placeholders to free space — it does the opposite (downloads gigabytes).
- For destructive actions (deleting files, uninstalling), **state what you'll
  remove and confirm with the user first** — there is no approval gate.
- Event tools take `since_hours` / `top` / `levels` — scope them; never dump whole logs.
- `run_command` output is truncated; for big data pipe through `ConvertTo-Json` or `Select -First N`.
- Decode bugcheck codes: [references/bugcheck-codes.md](references/bugcheck-codes.md).
