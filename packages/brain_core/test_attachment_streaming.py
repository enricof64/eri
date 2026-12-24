# SPDX-License-Identifier: MPL-2.0
"""Attachments without the whole file in memory: spool, head-only type checks, INSTREAM in chunks, the sandbox fed
in pieces, the quarantine by hard link. Stdlib only (no Pillow/pypdf), so it runs everywhere.

The EICAR string is the harmless industry test file, assembled from pieces so no scanner flags this source.
"""
import hashlib
import os
import socket
import stat
import struct
import threading
import time
import zipfile
import io

import pytest

from brain_core.attachments import body as bodymod, channels, policy
from brain_core.attachments.body import CHUNK, HEAD, Body, Spool
from brain_core.attachments.clamd import AvResult, Clamd
from brain_core.attachments.pipeline import Pipeline
from brain_core.attachments.sandbox import DockerSandbox
from brain_core.attachments.store import Store

EICAR = (b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS" + b"-TEST-FILE!$H+H*")
MB = 1024 * 1024


def spooled(tmp_path, data: bytes, piece: int = 50_000) -> Spool:
    sp = Spool(str(tmp_path))
    for i in range(0, len(data), piece):
        sp.write(data[i:i + piece])
    return sp


def big(n: int, seed: bytes = b"s") -> bytes:
    block = hashlib.sha256(seed).digest() * (MB // 32)
    return (block * (n // len(block) + 1))[:n]


# -- a clamd that speaks the real protocol, with the failure modes of a real one ---------------------------------

class FakeClamd:
    """`normal` | `limit_early` (refuses after `after` bytes and closes, as StreamMaxLength does) | `reset`
    (RST mid-stream) | `stall` (stops reading) | `trickle` (reads slowly, forever)."""

    def __init__(self, behaviour="normal", after=256 * 1024, delay=0.0):
        self.behaviour, self.after, self.delay = behaviour, after, delay
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.max_frame = 0
        self.received = 0
        self.digest = None
        threading.Thread(target=self._loop, daemon=True).start()

    def close(self):
        self.srv.close()

    def _loop(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        try:
            buf = b""
            while b"\0" not in buf:
                buf += c.recv(64)
            _, _, rest = buf.partition(b"\0")
            if self.behaviour in ("stall",):
                time.sleep(5)
                return
            h, tail, found = hashlib.sha256(), b"", False
            while True:
                if self.behaviour == "trickle":
                    time.sleep(0.05)
                while len(rest) < 4:
                    rest += c.recv(1024 if self.behaviour == "trickle" else 65536)
                n = struct.unpack("!I", rest[:4])[0]
                rest = rest[4:]
                if n == 0:
                    break
                self.max_frame = max(self.max_frame, n)
                while len(rest) < n:
                    rest += c.recv(1024 if self.behaviour == "trickle" else 65536)
                frame, rest = rest[:n], rest[n:]
                h.update(frame)
                found = found or EICAR in tail + frame
                tail = frame[-len(EICAR):]
                self.received += n
                if self.received >= self.after and self.behaviour == "limit_early":
                    c.sendall(b"INSTREAM size limit exceeded. ERROR\0")
                    return
                if self.received >= self.after and self.behaviour == "reset":
                    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    return
            self.digest = h.hexdigest()
            time.sleep(self.delay)                      # clamd scans AFTER the last byte arrived: the socket stays silent
            if self.behaviour == "limits_exceeded":     # `AlertExceedsMax yes`: a limit of clamd's own cut the scan short
                c.sendall(b"stream: Heuristics.Limits.Exceeded.MaxFileSize FOUND\0")
                return
            c.sendall(b"stream: Eicar-Test-Signature FOUND\0" if found else b"stream: OK\0")
        except OSError:
            pass
        finally:
            c.close()


# -- policy: the head is enough ----------------------------------------------------------------------------------

def _iso() -> bytes:
    return b"\0" * 0x8001 + b"CD001" + b"\0" * 4096


def _zipb() -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("a", b"x" * 1000)
    return b.getvalue()


CORPUS = [
    ("a.txt", b""), ("a.txt", b"hello"), ("a.txt", b"x" * (HEAD + 10)), ("a.txt", b"x" * 9000 + b"\0"),
    ("a.txt", b"x" * 100 + b"\0"), ("a.txt", b"y" * (2 * MB)), ("a.md", b"# t\n" * 70000),
    ("a.pdf", b"%PDF-1.4\n" + b"0" * (3 * MB)), ("a.png", b"%PDF-1.4\n"), ("a.iso.txt", _iso()), ("disc.txt", _iso()),
    ("a.zip", _zipb()), ("a.txt", _zipb()), ("a.html", b"<html><body>x"), ("a.txt", b"  <!doctype html>"),
    ("a.svg", b"<svg width='1'>"), ("a.txt", b"<?xml version='1.0'?>"), ("a.txt", b"Received: from x\n"),
    ("a.exe.txt", b"hello"), ("a.txt", b"MZ" + b"\0" * 100), ("a.txt", b"\0" * 257 + b"ustar" + b"\0" * 10),
    ("big.txt", b"z" * (11 * MB)), ("Makefile", b"all:\n\ttrue\n"), ("a.csv", b"a,b\n1,2\n"),
]


@pytest.mark.parametrize("name,data", CORPUS, ids=[f"{n}-{len(d)}" for n, d in CORPUS])
def test_policy_verdict_from_head_and_size_equals_full_file(name, data):
    lim = policy.Limits()
    assert policy.decide(name, data[:HEAD], lim, size=len(data)) == policy.decide(name, data, lim)
    assert policy._deny_by_content(data[:HEAD], len(data)) == policy._deny_by_content(data)


# -- spool / body ------------------------------------------------------------------------------------------------

def test_spool_hashes_on_the_way_and_reads_back_in_chunks(tmp_path):
    data = big(3 * MB + 7)
    sp = spooled(tmp_path, data)
    b = sp.body()
    assert (b.size, b.sha256, b.head) == (len(data), hashlib.sha256(data).hexdigest(), data[:HEAD])
    parts = list(b.chunks())
    assert max(len(p) for p in parts) <= CHUNK and b"".join(parts) == data
    assert b"".join(b.chunks()) == data                         # every call starts over
    st = os.stat(sp.path)
    assert stat.S_IMODE(st.st_mode) == 0o600 and stat.S_IMODE(os.stat(os.path.dirname(sp.path)).st_mode) == 0o700
    sp.discard()
    assert not os.path.exists(sp.path)
    sp.discard()                                                # idempotent


def test_sweep_removes_only_stale_spools(tmp_path):
    old, new = Spool(str(tmp_path)), Spool(str(tmp_path))
    os.utime(old.path, (time.time() - 7200, time.time() - 7200))
    assert bodymod.sweep(str(tmp_path), older_than_s=3600) == 1
    assert not os.path.exists(old.path) and os.path.exists(new.path)
    assert bodymod.sweep(str(tmp_path)) == 1 and not os.path.exists(new.path)


# -- store -------------------------------------------------------------------------------------------------------

def test_store_hard_links_a_spool_and_keeps_it_after_discard(tmp_path):
    s = Store(str(tmp_path))
    sp = spooled(tmp_path, b"spooled bytes")
    sha = s.put("alice", sp.body())
    q = s._path("alice", sha)
    assert os.stat(q).st_ino == os.stat(sp.path).st_ino          # no copy
    sp.discard()
    with open(q, "rb") as f:
        assert f.read() == b"spooled bytes"
    assert stat.S_IMODE(os.stat(q).st_mode) == 0o600
    assert s.put("alice", spooled(tmp_path, b"spooled bytes").body()) == sha      # already there: fine


def test_store_put_survives_a_leftover_temp_file(tmp_path):
    """The temporary name used to be `<sha>.<pid>.tmp`. In a container the server is pid 1, so the temp file left by
    a crash (or by a concurrent upload of the same bytes in another thread) made every later copy of those bytes
    fail with FileExistsError: a 500 for that file for ever."""
    s = Store(str(tmp_path))
    data = b"same bytes"
    path = s._path("alice", hashlib.sha256(data).hexdigest())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(f"{path}.{os.getpid()}.tmp", "wb").close()
    assert s.put("alice", data) and s.has("alice", hashlib.sha256(data).hexdigest())


def test_store_concurrent_identical_puts(tmp_path):
    s = Store(str(tmp_path))
    data = big(2 * MB)
    errors = []

    def go():
        try:
            s.put("alice", data)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errors == []
    d = os.path.dirname(s._path("alice", hashlib.sha256(data).hexdigest()))
    assert [f for f in os.listdir(d) if f.endswith(".tmp")] == []


# -- clamd -------------------------------------------------------------------------------------------------------

def test_clamd_streams_a_large_spool_in_frames_of_at_most_chunk(tmp_path):
    f = FakeClamd()
    data = big(20 * MB)
    sp = spooled(tmp_path, data)
    assert Clamd(f"tcp://127.0.0.1:{f.port}", timeout=10).scan(sp.body()) == AvResult("clean")
    assert f.digest == hashlib.sha256(data).hexdigest() and f.max_frame <= CHUNK
    sp.discard()


def test_clamd_finds_a_signature_that_straddles_two_chunks(tmp_path):
    f = FakeClamd()
    data = b"a" * (CHUNK - 10) + EICAR + b"b" * 1000
    r = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=10).scan(spooled(tmp_path, data, piece=4096).body())
    assert r.status == "infected" and r.signature == "Eicar-Test-Signature"


def test_clamd_bytes_still_work_and_are_framed():
    f = FakeClamd()
    assert Clamd(f"tcp://127.0.0.1:{f.port}", timeout=10).scan(big(3 * MB)).status == "clean"
    assert f.max_frame <= CHUNK


def test_clamd_size_limit_reply_mid_stream_fails_closed_with_the_reason(tmp_path):
    f = FakeClamd("limit_early", after=512 * 1024)
    r = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=5).scan(spooled(tmp_path, big(30 * MB)).body())
    assert r.status == "error" and r.detail and r.limit          # a limit of clamd's, not a broken scanner


def test_clamd_reset_mid_stream_fails_closed(tmp_path):
    f = FakeClamd("reset", after=512 * 1024)
    r = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=5).scan(spooled(tmp_path, big(30 * MB)).body())
    assert r.status == "error"


def test_clamd_that_stops_reading_times_out(tmp_path):
    f = FakeClamd("stall")
    t0 = time.monotonic()
    r = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=0.5).scan(spooled(tmp_path, big(30 * MB)).body())
    assert r.status == "error" and time.monotonic() - t0 < 4


def test_clamd_total_timeout_bounds_a_slow_reader(tmp_path):
    """Each send makes progress (so the per-operation timeout never fires) but the whole scan must still end."""
    f = FakeClamd("trickle")
    t0 = time.monotonic()
    r = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=3, total_timeout=0.8, rate=10**12).scan(spooled(tmp_path, big(8 * MB)).body())
    assert r.status == "error" and r.detail == "TimeoutError" and time.monotonic() - t0 < 3.5


# -- sandbox feed ------------------------------------------------------------------------------------------------

def test_docker_sandbox_feeds_header_then_the_body_in_pieces(tmp_path):
    seen = tmp_path / "stdin.bin"
    stub = tmp_path / "docker"
    stub.write_text("#!/bin/sh\ncat > '%s'\necho '{\"v\":1,\"ok\":true}'\n" % seen)
    stub.chmod(0o755)
    data = b"%PDF-1.4\n" + big(5 * MB)
    sp = spooled(tmp_path, data)
    out = DockerSandbox(image="x", docker_bin=str(stub), timeout_s=20).run("r.pdf", sp.body())
    assert out.strip() == b'{"v":1,"ok":true}'
    got = seen.read_bytes()
    head, _, rest = got.partition(b"\n")
    assert head == b'{"v": 1, "name": "r.pdf"}' and rest == data


# -- pipeline with a spooled body --------------------------------------------------------------------------------

class Rn:
    accepts_body = True

    def __init__(self):
        self.got = None

    def run(self, name, data, limits=None):
        self.got = data
        return b'{"v":1,"ok":true,"kind":"pdf","text":"ok","images":[],"truncated":false,"stats":{}}'


def test_pipeline_streams_a_large_share_file_and_quarantines_it_by_link(tmp_path):
    f = FakeClamd()
    store = Store(str(tmp_path))
    data = big(30 * MB)
    sp = spooled(tmp_path, data)
    o = Pipeline(store, Clamd(f"tcp://127.0.0.1:{f.port}", timeout=10), Rn()).process(
        "alice", "big.bin", sp.body(), channel="share", source="share")
    assert (o.verdict, o.reason, o.sha256) == ("delivered", "av_only", hashlib.sha256(data).hexdigest())
    assert f.digest == o.sha256 and os.stat(store._path("alice", o.sha256)).st_ino == os.stat(sp.path).st_ino
    sp.discard()
    assert store.has("alice", o.sha256)
    assert store.history("alice")[0]["size"] == len(data)


def test_pipeline_gives_the_sandbox_the_body_not_bytes(tmp_path):
    f = FakeClamd()
    rn = Rn()
    data = b"%PDF-1.4\n" + big(4 * MB)
    o = Pipeline(Store(str(tmp_path)), Clamd(f"tcp://127.0.0.1:{f.port}", timeout=10), rn).process(
        "alice", "r.pdf", spooled(tmp_path, data).body())
    assert o.verdict == "delivered" and isinstance(rn.got, Body) and b"".join(rn.got.chunks()) == data


def test_pipeline_too_large_spool_is_never_quarantined(tmp_path):
    store = Store(str(tmp_path))
    lim = policy.Limits(max_bytes=1 * MB)
    sp = spooled(tmp_path, big(1 * MB + 1))

    class NoAv:
        def scan(self, data):
            raise AssertionError("must not be scanned")
    o = Pipeline(store, NoAv(), Rn(), lim).process("alice", "a.pdf", sp.body())
    assert (o.verdict, o.reason) == ("rejected", policy.R_TOO_LARGE)
    assert not os.path.exists(os.path.join(str(tmp_path), "quarantine", __import__(
        "brain_core.attachments.store", fromlist=["owner_key"]).owner_key("alice")))


def test_pipeline_head_checks_reject_what_full_checks_reject(tmp_path):
    store = Store(str(tmp_path))
    for name, data, channel, trust in [("a.txt", _zipb() + big(2 * MB), "mail", "unknown"),
                                       ("a.txt", _zipb() + big(2 * MB), "mail", "trusted"),
                                       ("x", b"MZ" + big(1 * MB), "whatsapp", "trusted")]:
        o = Pipeline(store, None, Rn(), trusted_mode=channels.MODE_AV_ONLY).process(
            "alice", name, spooled(tmp_path, data).body(), channel=channel, trust=trust,
            media_kind="document" if channel == "whatsapp" else "file", mime="application/pdf")
        assert o.verdict == "rejected", (name, channel, trust, o)


def test_clamd_max_file_size_alert_is_a_limit_not_malware(tmp_path):
    """With `AlertExceedsMax yes` clamd answers `Heuristics.Limits.Exceeded.* FOUND`: the file was NOT fully scanned."""
    f = FakeClamd("limits_exceeded")
    r = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=5).scan(spooled(tmp_path, big(2 * MB)).body())
    assert r.status == "error" and r.limit and r.signature == "" and r.detail == "scan limits exceeded"


def test_clamd_ordinary_failures_are_not_limits(tmp_path):
    f = FakeClamd("reset", after=512 * 1024)
    assert not Clamd(f"tcp://127.0.0.1:{f.port}", timeout=5).scan(spooled(tmp_path, big(30 * MB)).body()).limit
    assert not Clamd("tcp://127.0.0.1:1", timeout=1).scan(b"x").limit


def test_clamd_a_big_file_gets_time_to_be_scanned_after_the_last_byte(tmp_path):
    """The verdict of a big file comes seconds after the stream ended: the wait scales with the size (`rate`)."""
    data = big(4 * MB)
    f = FakeClamd(delay=1.5)
    slow = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=0.5, total_timeout=1, rate=MB)       # 4 MiB at 1 MiB/s: +4 s
    assert slow.scan(spooled(tmp_path, data).body()).status == "clean"
    f2 = FakeClamd(delay=1.5)
    fixed = Clamd(f"tcp://127.0.0.1:{f2.port}", timeout=0.5, total_timeout=1, rate=10**12)  # no allowance: times out
    assert fixed.scan(spooled(tmp_path, data).body()).status == "error"


def test_clamd_scan_time_allowance_is_bounded_by_the_total(tmp_path):
    f = FakeClamd(delay=10)
    t0 = time.monotonic()
    r = Clamd(f"tcp://127.0.0.1:{f.port}", timeout=0.5, total_timeout=1, rate=4 * MB).scan(spooled(tmp_path, big(4 * MB)).body())
    assert r.status == "error" and time.monotonic() - t0 < 5          # 1 s + 1 s allowance, never the 10 s of the daemon


def test_pipeline_reports_a_scanner_limit_as_its_own_reason(tmp_path):
    class LimitAv:
        def scan(self, data):
            return AvResult("error", detail="INSTREAM size limit exceeded. ERROR", limit=True)

    pl = Pipeline(Store(str(tmp_path)), LimitAv(), None)
    o = pl.process("alice", "big.bin", b"x" * 100, channel="share", source="share", trust="trusted")
    assert (o.verdict, o.reason) == ("rejected", policy.R_AV_LIMIT) == ("rejected", "av_size_limit")
    # a broken scanner is still `blocked` (and still fails closed)
    class DownAv:
        def scan(self, data):
            return AvResult("error", detail="OSError")
    o2 = Pipeline(Store(str(tmp_path)), DownAv(), None).process("alice", "a.bin", b"x", channel="share", source="share", trust="trusted")
    assert (o2.verdict, o2.reason) == ("blocked", "av_unavailable")
