"""Large-file transfer: chunked push/pull with sha256 verification.

Tunnel frames cap request bodies at 8 MiB, so big payloads move as base64
chunks (about 5 MiB binary each) through five tools:

- file_push_begin(path, total_bytes, sha256) -> session id
- file_push_chunk(session, offset, b64)      -> append (offset is enforced)
- file_push_commit(session)                  -> verify sha256 + atomic rename
- file_pull_begin(path, chunk_size)          -> total_bytes + sha256
- file_pull_chunk(path, offset, length)      -> base64 slice (<= 5 MiB)

Chunks are written to ``<final>.ft-<sid>`` in the destination directory and
renamed atomically on commit, so a failed transfer never leaves a half file
behind under the real name. Sessions expire after 30 idle minutes. Pushes are
audited like every other write action.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import secrets
import time
from typing import Any

from . import _state

CHUNK_MAX = 5 * 1024 * 1024          # bytes per file_pull_chunk (b64 inflates ~4/3)
SESSION_TTL = 30 * 60                # idle seconds before a session is dropped
_B64_CHUNK = 4 * 1024 * 1024         # binary read size for pull chunks

_sessions: dict[str, dict[str, Any]] = {}


def _now() -> float:
    return time.time()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _gc() -> None:
    now = _now()
    for sid in [s for s, v in _sessions.items() if now - v["touch"] > SESSION_TTL]:
        try:
            v = _sessions.pop(sid)
            if os.path.exists(v["part"]):
                os.remove(v["part"])
        except OSError:
            pass


def file_push_begin(path: str, total_bytes: int, sha256: str) -> dict[str, Any]:
    """Start an upload session; returns the session id to feed file_push_chunk."""
    path = str(path)
    if not path.strip() or str(sha256).strip() == "":
        return {"error": "path and sha256 are required"}
    _gc()
    parent = os.path.dirname(path) or "."
    try:
        os.makedirs(parent, exist_ok=True)
        part = os.path.join(parent, os.path.basename(path) + ".ft-" + secrets.token_hex(6))
        handle = open(part, "wb")
    except OSError as exc:
        return {"error": "cannot open destination: " + str(exc)}
    sid = secrets.token_hex(8)
    _sessions[sid] = {
        "path": path, "part": part, "handle": handle, "total": int(total_bytes),
        "sha256": str(sha256).strip().lower(), "pos": 0, "touch": _now(),
    }
    if _state.audit:
        _state.audit.log(tool="file_push_begin", args={"path": path},
                         command=str(total_bytes), result=sid, error="")
    return {"session": sid, "chunk_max": CHUNK_MAX}


def file_push_chunk(session: str, offset: int, b64: str) -> dict[str, Any]:
    """Append one base64 chunk at the exact offset (enforced, no gaps)."""
    session = str(session)
    v = _sessions.get(session)
    if v is None:
        return {"error": "unknown session"}
    if _now() - v["touch"] > SESSION_TTL:
        _sessions.pop(session, None)
        try:
            os.remove(v["part"])
        except OSError:
            pass
        return {"error": "session expired"}
    offset = int(offset)
    if offset != v["pos"]:
        return {"error": "offset mismatch", "expected": v["pos"], "got": offset}
    try:
        data = base64.b64decode(str(b64), validate=True)
    except (binascii.Error, ValueError):
        return {"error": "invalid base64"}
    v["handle"].write(data)
    v["pos"] += len(data)
    v["touch"] = _now()
    return {"received": v["pos"], "total": v["total"]}


def file_push_commit(session: str) -> dict[str, Any]:
    """Verify the assembled part against sha256 and move it to its final path."""
    session = str(session)
    v = _sessions.pop(session, None)
    if v is None:
        return {"error": "unknown session"}
    v["handle"].close()
    try:
        if v["pos"] != v["total"]:
            os.remove(v["part"])
            return {"error": "size mismatch", "expected": v["total"], "got": v["pos"]}
        digest = _sha256_file(v["part"])
        if digest != v["sha256"]:
            os.remove(v["part"])
            return {"error": "sha256 mismatch", "expected": v["sha256"], "got": digest}
        os.replace(v["part"], v["path"])
    except OSError as exc:
        return {"error": str(exc)}
    if _state.audit:
        _state.audit.log(tool="file_push_commit", args={"path": v["path"]},
                         command=str(v["total"]), result=digest, error="")
    return {"ok": True, "path": v["path"], "bytes": v["pos"], "sha256": digest}


def file_pull_begin(path: str, chunk_size: int = CHUNK_MAX) -> dict[str, Any]:
    """Stat a file for pulling: total size and sha256 (caller slices with file_pull_chunk)."""
    path = str(path)
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return {"error": str(exc)}
    chunk_size = max(1024, min(int(chunk_size), CHUNK_MAX))
    if _state.audit:
        _state.audit.log(tool="file_pull_begin", args={"path": path},
                         command=str(size), result="", error="")
    return {"path": path, "total": size, "sha256": _sha256_file(path), "chunk_size": chunk_size}


def file_pull_chunk(path: str, offset: int, length: int) -> dict[str, Any]:
    """Return one base64 slice of the file."""
    path = str(path)
    offset = int(offset)
    length = max(1, min(int(length), CHUNK_MAX))
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            data = fh.read(length)
    except OSError as exc:
        return {"error": str(exc)}
    return {"offset": offset, "bytes": len(data), "b64": base64.b64encode(data).decode("ascii")}


def register(mcp) -> None:
    mcp.add_tool(file_push_begin, name="file_push_begin",
                 description="Start a large-file upload: pass destination path, total byte count "
                             "and sha256 of the source. Returns a session id; feed it to "
                             "file_push_chunk in <=5MiB base64 chunks, then file_push_commit. Audited.")
    mcp.add_tool(file_push_chunk, name="file_push_chunk",
                 description="Append one base64 chunk to an upload session at the exact offset "
                             "(offset must match the session position; response echoes progress).")
    mcp.add_tool(file_push_commit, name="file_push_commit",
                 description="Finish an upload: verifies size + sha256, then atomically moves the "
                             "file into place. On any mismatch the part file is deleted.")
    mcp.add_tool(file_pull_begin, name="file_pull_begin",
                 description="Stat a file for download: returns total bytes, sha256 and the "
                             "recommended chunk size. Slice it with file_pull_chunk.")
    mcp.add_tool(file_pull_chunk, name="file_pull_chunk",
                 description="Read one base64 slice (offset + length <=5MiB) of a file, for "
                             "chunked download to the caller's machine.")
