"""Tests for the chunked file-transfer tools (files.py)."""

import base64
import hashlib
import os

import pytest

from win_agent.tools import files


@pytest.fixture()
def tmp_dst(tmp_path):
    return str(tmp_path / "dest" / "blob.bin")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_push_roundtrip(tmp_path, tmp_dst):
    data = os.urandom(300_000)
    files._sessions.clear()
    sid = files.file_push_begin(tmp_dst, len(data), _sha(data))["session"]
    step = 100_000
    sent = 0
    for off in range(0, len(data), step):
        r = files.file_push_chunk(sid, off, base64.b64encode(data[off:off + step]).decode())
        assert "error" not in r
        sent = r["received"]
    assert sent == len(data)
    done = files.file_push_commit(sid)
    assert done.get("ok") is True
    assert done["sha256"] == _sha(data)
    assert open(tmp_dst, "rb").read() == data
    # no part files left behind
    assert not os.listdir(os.path.dirname(tmp_dst)) or all(
        n == "blob.bin" for n in os.listdir(os.path.dirname(tmp_dst)))


def test_push_offset_mismatch(tmp_dst):
    data = b"hello world"
    sid = files.file_push_begin(tmp_dst, len(data), _sha(data))["session"]
    files.file_push_chunk(sid, 0, base64.b64encode(b"hello").decode())
    r = files.file_push_chunk(sid, 10, base64.b64encode(b"world").decode())
    assert r["error"] == "offset mismatch"
    assert r["expected"] == 5


def test_push_commit_size_mismatch_cleans_part(tmp_dst):
    sid = files.file_push_begin(tmp_dst, 100, _sha(b"x" * 100))["session"]
    files.file_push_chunk(sid, 0, base64.b64encode(b"short").decode())
    r = files.file_push_commit(sid)
    assert r["error"] == "size mismatch"
    assert not os.path.exists(tmp_dst)
    assert not os.listdir(os.path.dirname(tmp_dst))


def test_push_commit_sha_mismatch(tmp_dst):
    data = b"real bytes"
    sid = files.file_push_begin(tmp_dst, len(data), _sha(b"other bytes"))["session"]
    files.file_push_chunk(sid, 0, base64.b64encode(data).decode())
    r = files.file_push_commit(sid)
    assert r["error"] == "sha256 mismatch"
    assert not os.path.exists(tmp_dst)


def test_push_bad_base64_and_unknown_session(tmp_dst):
    sid = files.file_push_begin(tmp_dst, 10, _sha(b"1234567890"))["session"]
    assert "error" in files.file_push_chunk(sid, 0, "!!!not-base64!!!")
    assert "error" in files.file_push_chunk("nope", 0, base64.b64encode(b"x").decode())


def test_pull_roundtrip(tmp_path):
    data = os.urandom(700_000)
    p = str(tmp_path / "up.bin")
    open(p, "wb").write(data)
    info = files.file_pull_begin(p, chunk_size=250_000)
    assert info["total"] == len(data)
    assert info["sha256"] == _sha(data)
    got = b""
    off = 0
    while off < len(data):
        r = files.file_pull_chunk(p, off, info["chunk_size"])
        got += base64.b64decode(r["b64"])
        off += r["bytes"]
    assert got == data


def test_push_begin_requires_args():
    assert "error" in files.file_push_begin("", 10, "abc")
    assert "error" in files.file_push_begin("x.bin", 10, "")
