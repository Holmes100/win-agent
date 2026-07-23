"""The escape hatch: run an arbitrary command.

This is the "more than SSH" lever pulled all the way — when no curated tool
fits, the agent can run anything. It is audited like every other write action.
"""

from __future__ import annotations

from typing import Any

from ..powershell import run_command
from . import _state


async def run_shell(command: str, shell: str = "powershell",
                    timeout: float = 120.0) -> dict[str, Any]:
    """Run an arbitrary command in powershell / cmd and return the output.

    shell is 'powershell' (default) or 'cmd'. Output is truncated to keep tool
    results manageable.
    """
    r = await run_command(command, shell=shell, timeout=timeout)
    if _state.audit:
        _state.audit.log(tool="run_command", args={"shell": shell},
                         command=command[:1000], result=r.stdout[:1000],
                         error="" if r.ok else r.stderr[:500])
    out = r.stdout or ""
    if len(out) > 20000:
        out = out[-20000:]
    return {
        "ok": r.ok,
        "returncode": r.returncode,
        "stdout": out,
        "stderr": (r.stderr or "")[-4000:],
    }


def register(mcp) -> None:
    mcp.add_tool(run_shell, name="run_command",
                 description="Run an arbitrary command and return stdout/stderr. "
                             "Params: command, shell ('powershell' default, or 'cmd'), "
                             "timeout (seconds, default 120). Use this when no curated tool "
                             "fits. Audited.")
