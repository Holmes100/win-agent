"""PyInstaller entry point.

Must stay at the repo top level and use ONLY absolute imports. PyInstaller runs
this file as ``__main__``; if we pointed it at ``win_agent/__main__.py`` instead,
that module would run without package context and its relative imports
(``from .server import ...``) would raise
"attempted relative import with no known parent package".

Normal use stays ``python -m win_agent``; this file exists purely so the frozen
.exe imports the package correctly.
"""

import os as _os
import sys as _sys

# --- boot diagnostics: everything below lands in win-agent-diag.log next to
# the exe, BEFORE the first risky import, so Win7-style failures leave a
# full trail instead of just a cryptic message box. ---
_diag_path = _os.path.join(_os.path.dirname(_os.path.abspath(_sys.executable)),
                           "win-agent-diag.log")
_diag_lines = []


def _diag(msg):
    _diag_lines.append(msg)


try:
    import ctypes as _ct
    _diag("=== boot %s ===" % _sys.version.replace("\n", " "))
    _diag("exe=" + _sys.executable)
    _mei = getattr(_sys, "_MEIPASS", "")
    _diag("_MEIPASS=" + (_mei or "(not frozen)"))
    if _mei:
        import glob as _glob
        for _p in sorted(_glob.glob(_os.path.join(_mei, "*.dll"))):
            _sz = str(_os.path.getsize(_p))
            _diag("  bundled dll: " + _os.path.basename(_p) + " " + _sz + "B")
        _diag("--- ctypes load probes ---")
        for _dll in ("_pydantic_core.cp311-win_amd64.pyd",
                     "bcryptprimitives.dll",
                     "api-ms-win-core-path-l1-1-0.dll",
                     "api-ms-win-core-synch-l1-2-0.dll",
                     "vcruntime140_1.dll",
                     "vcruntime140.dll",
                     "python311.dll"):
            _p = _os.path.join(_mei, _dll)
            if not _os.path.exists(_p):
                _diag("  FILE MISSING: " + _dll)
                continue
            try:
                _ct.WinDLL(_p)
                _diag("  LOAD OK: " + _dll)
            except OSError as _e:
                _diag("  LOAD FAIL: %s winerror=%s msg=%s" % (_dll, getattr(_e, "winerror", "?"), _e))
    _diag("--- module imports ---")
    for _mod in ("pydantic_core", "pydantic", "mcp"):
        try:
            __import__(_mod)
            _diag("  import OK: " + _mod)
        except BaseException as _e:
            import traceback as _tb
            _diag("  import FAIL: " + _mod + " -> " + repr(_e))
            _diag(_tb.format_exc())
    try:
        with open(_diag_path, "w", encoding="utf-8") as _f:
            _f.write("\n".join(_diag_lines) + "\n")
    except OSError:
        # exe dir read-only: fall back to %TEMP%
        import tempfile as _tf
        with open(_os.path.join(_tf.gettempdir(), "win-agent-diag.log"), "w", encoding="utf-8") as _f:
            _f.write("\n".join(_diag_lines) + "\n")
except BaseException:
    pass  # diagnostics must never block boot; the real error surfaces below

from win_agent.__main__ import main

if __name__ == "__main__":
    main()
