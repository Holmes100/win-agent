# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller spec for win-agent.
#
# Build ON WINDOWS (PyInstaller cannot cross-compile):
#     py -m pip install pyinstaller
#     py -m pip install -e .
#     pyinstaller --clean win-agent.spec
#     # -> dist\win-agent.exe --host 0.0.0.0 --port 8765
#
# To always run elevated (needed for sfc/dism/registry writes), uncomment the
# uac_admin=True line below. Otherwise tell users to "Run as administrator".

from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hiddenimports = [], [], []

# These pull in a lot of dynamically-imported code, so collect them wholesale.
for pkg in ["mcp", "starlette", "sse_starlette", "uvicorn", "uvicorn.logging",
            "python_multipart", "pydantic", "pydantic_core", "httpx_sse", "anyio",
            "httpx", "httpcore", "h11", "sniffio", "certifi", "idna",
            "pystray", "PIL", "websockets"]:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass  # package optional / not installed

# psutil ships a platform binary; make sure its submodules are found.
hiddenimports += collect_submodules("psutil")

# Windows 7 compatibility shims. The py3.11 build still needs a handful of
# Win8+-only system DLLs; ship shim DLLs inside the onefile bundle (extracted
# to the _MEIPASS root, on the DLL search path) so a stock Win7 SP1 + UCRT box
# runs with no manual DLL placement:
#   api-ms-win-core-path-l1-1-0  PathCch*            (Wine-based, nalexandru)
#   synch-shim.dll               WaitOnAddress family (local MinGW shim)
#   bcrypt-shim.dll              ProcessPrng           (Rust/pydantic-core)
#   vcruntime140_1               x64 EH runtime (belt-and-braces)
#
# NOTE: _pydantic_core.pyd is PATCHED to import these under the non-api-ms
# names "synch-shim.dll"/"bcrypt-shim.dll" — the loader gives api-ms* names
# special treatment that skips the application directory on Win7, so the
# original names could never resolve to our shims. Keep the patch in sync
# if pydantic_core is ever upgraded.
import os as _os
for _dll in ("api-ms-win-core-path-l1-1-0.dll",
             "synch-shim.dll",
             "bcrypt-shim.dll",
             "k32shim.dll",
             "vcruntime140_1.dll"):
    _p = _os.path.join(_os.path.abspath(SPECPATH), _dll)
    if _os.path.exists(_p):
        binaries.append((_p, "."))

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    excludes=["pytest", "tests", "rpds", "referencing"],
)

# Hard-strip any rpds artifacts that slipped in via dependency walks:
# the bundled rpds.pyd is a broken patch and nothing in this build imports it.
a.binaries = [e for e in a.binaries if 'rpds' not in os.path.basename(str(e[0])).lower()]
a.datas = [e for e in a.datas if 'rpds' not in str(e[0]).lower()]
pyz = PYZ(a.pure)

# One-file build (single .exe; unpacks to temp on run — fine for a start-once server).
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="win-agent",
    console=False,         # windowed: no console window; tray icon is the UI,
                           # stdout/stderr are redirected to win-agent.stdout.log
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # icon="assets/icon.ico",   # drop an .ico next to this file to brand it
    # uac_admin=True,           # uncomment to always request elevation
)
