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

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    excludes=["pytest", "tests"],
)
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
