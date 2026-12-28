# -*- mode: python ; coding: utf-8 -*-
# Win7 onefile spec — RUN THIS ON THE WIN7 BUILD FACTORY ONLY
# (see AGENTS.md: a dev-box build is dead on arrival on Windows 7).
#
# Deploy to C:\Users\Administrator\wa-build\build-win7.spec and build with
#   schtasks /run /tn WABuild   (build.bat: python.exe -m PyInstaller ...
#   --distpath dist --workpath build build-win7.spec)
#
# Minimal on purpose: every dependency comes from the factory's own
# (Win7-patched) site-packages — patched pydantic_core/_bcrypt/_rust/rpds
# import k32shim.dll / synch-shim.dll / bcrypt-shim.dll by non-api-ms names,
# and those three shim DLLs are bundled below so they resolve from _MEI.
a = Analysis(
    ['run.py'],
    pathex=[],
    binaries=[
        ('k32shim.dll', '.'),
        ('synch-shim.dll', '.'),
        ('bcrypt-shim.dll', '.'),
    ],
    datas=[],
    hiddenimports=[],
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
    console=False,  # windowed like the regular build: double-click = tray only
    icon=None,
)
