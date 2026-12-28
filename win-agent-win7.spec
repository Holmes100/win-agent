# -*- mode: python ; coding: utf-8 -*-
# Win7 onefile spec — RUN THIS ON THE WIN7 BUILD FACTORY ONLY
# (see AGENTS.md: a dev-box build is dead on arrival on Windows 7).
#
# Mirrors win-agent.spec (the regular build): same collect_all coverage of the
# dynamically-imported deps (mcp/uvicorn/starlette/pystray/PIL/psutil ...) and
# a windowed exe (double-click = tray only, no console). ONLY two things
# differ from the regular build: the exe name, and the three Win7 shim DLLs
# bundled here so the patched pyds (which import k32shim.dll / synch-shim.dll /
# bcrypt-shim.dll by non-api-ms names) resolve them from the _MEI root.
#
# Deploy to C:\Users\Administrator\wa-build\build-win7.spec and build with
#   schtasks /run /tn WABuild   (build.bat: python.exe -m PyInstaller ...
#   --distpath dist --workpath build build-win7.spec)
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hiddenimports = [], [], []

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
    ['run.py'],
    pathex=[],
    binaries=binaries + [
        ('k32shim.dll', '.'),
        ('synch-shim.dll', '.'),
        ('bcrypt-shim.dll', '.'),
    ],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=['pytest', 'PyInstaller', 'pip', 'wheel'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='win-agent-win7',
    debug=False,
    strip=False,
    upx=False,
    console=False,  # windowed: double-click = tray only, no console window
    icon=None,
)
