# AGENTS.md — operational rules for coding agents working in this repo

## Build matrix — read this before running PyInstaller

There are TWO distribution channels and they MUST be built in different places:

| Channel | Target OS | Build environment |
|---|---|---|
| `win-agent.exe` (regular) | Win8/10/11 | Dev box: `.venv\Scripts\python -m PyInstaller --clean --noconfirm win-agent.spec` |
| `win-agent-win7.exe` (Win7) | **Windows 7** | **ONLY on the Win7 machine's `C:\Users\Administrator\wa-build` factory. NEVER on a Win10/11 dev box.** |

### Why the Win7 build cannot be produced on a modern dev box (2026-12-29, verified the hard way)

1. A dev-box PyInstaller onefile exe **is dead on arrival on Win7**: the
   bootloader child process hangs at 4–5 MB or exits silently. PyInstaller 6.x's
   internal pipeline re-collects binaries after any spec-level `a.binaries`
   surgery, so cp314/Win10-only binaries (api-ms stubs, `GetSystemTimePrecise`
   in pydantic_core) keep leaking in. Five spec-level workarounds were tried;
   all were bypassed by the internal pipeline.
2. The working approach: **build on Win7 itself**. The `wa-build` factory is an
   embeddable Python 3.11.9 with every Win7-compat-patched pyd already in its
   `Lib\site-packages` (k32shim/synch-shim/bcrypt-shim import rewrites,
   GetSystemTimePrecise→GetSystemTime patch, jsonschema 4.17.3), plus
   PyInstaller 6.22.3. Dependency collection then physically cannot pick up
   wrong-environment binaries.
3. `api-ms-win-core-path-l1-1-0.dll` (PyInstaller 6.x bootloader dependency)
   must be present in the Win7 machine's `C:\Windows\System32` — the Win7
   loader skips the application directory for api-ms names but does search
   System32. This is already installed on the fleet Win7 box.

### Win7 build recipe (on the Win7 machine, `C:\Users\Administrator\wa-build`)

The canonical spec lives in the repo as `win-agent-win7.spec` (windowed exe,
bundles the three shim DLLs); deploy it to `wa-build\build-win7.spec` before
building so the factory never drifts from the repo.

0. Reach the box: `ssh administrator@<win7-box-lan-ip>` (credentials with the
   operator; SFTP works; SSH-launched processes run in the interactive session
   despite being spawned by sshd).
1. Patch source **copies** under
   `wa-build\Lib\site-packages\win_agent\` (sftp put the changed files from the
   repo). The repo keeps GitHub-sanitized defaults; the build-machine copy of
   `appconfig.py` carries the real relay passkey so a bare double-click
   auto-registers (fetch it from the operator's master config, never commit it).
2. Free the output path: `taskkill /f /im win-agent-win7.exe` — a running exe
   is file-locked and PyInstaller fails at the final write after ~12 minutes.
3. Kick the build: `schtasks /run /tn WABuild` (runs `build.bat` →
   `python.exe -m PyInstaller --noconfirm --clean --distpath dist --workpath
   build build-win7.spec > build.log 2>&1`, then writes `build-done.txt` with
   `rc=<n>`). Poll for `build-done.txt`; read `build.log` on failure.
4. Relaunch with the tray (schtasks task `WALaunch7` points at
   `dist\win-agent-win7.exe` **without** `--no-tray`) and verify: port 8765
   listening, `~\.win-agent\runtime.json` shows `tray: true` and re-attaches the
   same relay host code + client token, then fetch the exe back into the
   dev repo's `dist\` (canonical output location).

### PS 2.0 compatibility rules for tool scripts (Win7 stock PowerShell)

The Win7 fleet runs PowerShell 2.0. `win_agent/powershell.py` injects a
polyfill (ConvertTo-Json/ConvertFrom-Json/Get-CimInstance) only on kernel 6.1 —
keep new tool scripts inside these constraints or extend the polyfill:

- No PS3+ cmdlets (`Get-CimInstance` is shimmed via `Get-WmiObject`; anything
  else needs its own shim in the polyfill).
- WMI datetime properties come back as strings on the `Get-WmiObject` path —
  convert with `[System.Management.ManagementDateTimeConverter]::ToDateTime()`.
- All `ConvertTo-Json` output goes through the polyfill's hand-rolled writer:
  arrays are emitted one record per line and control chars are escaped; do not
  assume single-line JSON.
- stdout carries a UTF-8 BOM on PS2 (decoded with `utf-8-sig`) and gets
  hard-wrapped at the 80-column console width in SSH sessions without a real
  console (the polyfill widens the buffer; keep long payloads as arrays of
  short records, not one giant line).
- Iron rule learned over five rebuild cycles: **validate polyfill changes on
  the real Win7 box first** (inject via the running agent's `run_command`),
  then spend the ~12-minute rebuild.

## Other repo conventions

- `dist\` is the canonical output location; keep both `win-agent.exe` and
  `win-agent-win7.exe` fresh after builds. Never leave a `win-agent.json` with
  credentials in any distribution directory.
- Releases are named `win-agent-win7-<hash8>.exe` per the repo convention;
  instance cleanup/stop/update match images by the `win-agent` prefix, so
  hashed names stay manageable.
- Run `pytest` before any push; the suite must exit 0 (a `grep` in the pipe
  once swallowed a failing exit code and shipped a broken main).
