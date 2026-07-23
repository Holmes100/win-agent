"""PyInstaller entry point.

Must stay at the repo top level and use ONLY absolute imports. PyInstaller runs
this file as ``__main__``; if we pointed it at ``win_agent/__main__.py`` instead,
that module would run without package context and its relative imports
(``from .server import ...``) would raise
"attempted relative import with no known parent package".

Normal use stays ``python -m win_agent``; this file exists purely so the frozen
.exe imports the package correctly.
"""

from win_agent.__main__ import main

if __name__ == "__main__":
    main()
