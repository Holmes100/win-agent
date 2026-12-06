"""The escape hatch: run an arbitrary command.

This is the "more than SSH" lever pulled all the way — when no curated tool
fits, the agent can run anything. It is audited like every other write action.

Long output: the default call returns HEAD + TAIL (never drops the prefix,
which holds banners/headers/errors); the middle is summarized with a hint.
The agent pages through the middle with out_offset/out_limit.
"""

from __future__ import annotations

from typing import Any

from ..powershell import run_command
from . import _state

HEAD = 12000
TAIL = 8000
DEFAULT_LIMIT = HEAD + TAIL  # 20000 — matches the historical cap
ERR_TAIL = 4000


def _page(text: str, offset: int | None, limit: int) -> dict[str, Any]:
    total = len(text)
    if offset is None:
        if total > limit:
            tail_n = limit - HEAD
            seg = text[:HEAD] + (
                f"\n…[中段省略 {total - limit} 字符 — "
                f"用 out_offset={HEAD} 翻页,每页 out_limit]…\n" + text[-tail_n:]
            )
            return {"text": seg, "total": total, "truncated": True,
                    "has_more": True}
        return {"text": text, "total": total, "truncated": False,
                "has_more": False}
    offset = max(0, min(offset, total))
    seg = text[offset:offset + limit]
    out: dict[str, Any] = {"text": seg, "total": total, "truncated": offset > 0,
                           "has_more": offset + limit < total}
    if out["has_more"]:
        out["next_offset"] = offset + limit
    return out


async def run_shell(command: str, shell: str = "powershell",
                    timeout: float = 120.0,
                    out_offset: int | None = None,
                    out_limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """Run an arbitrary command in powershell / cmd and return the output.

    shell is 'powershell' (default) or 'cmd'.

    Long-output policy: out_limit=20000 by default. A default call on longer
    output returns HEAD (12000) + TAIL (8000) with a paging hint — the prefix
    (banners/headers/errors) is never dropped. Page the middle with
    out_offset (0-based) and out_limit; the response carries total/has_more/
    next_offset.
    """
    r = await run_command(command, shell=shell, timeout=timeout)
    if _state.audit:
        _state.audit.log(tool="run_command", args={"shell": shell},
                         command=command[:1000], result=r.stdout[:1000],
                         error="" if r.ok else r.stderr[:500])
    out = r.stdout or ""
    err = r.stderr or ""

    page = _page(out, out_offset, max(1, min(out_limit, 200000)))
    result: dict[str, Any] = {
        "ok": r.ok,
        "returncode": r.returncode,
        "stdout": page["text"],
        "total_bytes": page["total"],
        "truncated": page["truncated"],
    }
    if page.get("has_more"):
        result["has_more"] = True
        result["stdout_hint"] = (
            f"head+tail shown; middle omitted — call again with "
            f"out_offset=12000 (then next_offset) to page through")
    else:
        result["has_more"] = page["has_more"]
    if "next_offset" in page:
        result["next_offset"] = page["next_offset"]

    err_page = _page(err, None, ERR_TAIL)
    result["stderr"] = err_page["text"]
    if err_page["truncated"]:
        result["stderr_truncated"] = True
    return result


def register(mcp) -> None:
    mcp.add_tool(run_shell, name="run_command",
                 description="Run an arbitrary command and return stdout/stderr. "
                             "Params: command, shell ('powershell' default, or 'cmd'), "
                             "timeout (seconds, default 120). Long stdout: default call "
                             "returns head(12000)+tail(8000) with total_bytes/truncated; "
                             "page the middle with out_offset (0-based) and out_limit "
                             "(response carries next_offset). Use this when no curated "
                             "tool fits. Audited.")
