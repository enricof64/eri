# SPDX-License-Identifier: MPL-2.0
"""The live read-only mode of the eri-docker-proxy shadow run can NOT write to the daemon.

`rust/bins/eri-docker-proxy/parity/live_readonly.py` puts a relay between the
shadow proxies and a real Docker daemon. These tests stand a recording fake in
place of the daemon and check the one thing that matters: whatever is thrown at
the relay (and at the driver), the bytes the daemon receives are plain GET/HEAD
reads of the allowed routes, without a body, one per connection.
"""
import asyncio
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PARITY = ROOT / "rust" / "bins" / "eri-docker-proxy" / "parity"
sys.path.insert(0, str(PARITY))
import live_readonly as L  # noqa: E402


# ── unit: the choke point ───────────────────────────────────────────────────

def req(method="GET", target="/_ping", extra="", version="HTTP/1.1"):
    return f"{method} {target} {version}\r\nHost: docker\r\n{extra}\r\n".encode("latin-1")


ACCEPTED = [
    req("GET", "/_ping"), req("HEAD", "/_ping"), req("GET", "/v1.47/_ping"), req("GET", "/version"),
    req("GET", "/v1.47/info"), req("GET", "/v1.47/containers/json"), req("GET", "/containers/json?all=1&size=0"),
    req("GET", '/containers/json?filters={"label":["eri.code.session"]}'),
    req("GET", "/v1.47/containers/abc123/json"), req("GET", "/containers/eri-code-7/json"),
    req("GET", "/images/json"), req("GET", "/v1.47/images/registry.example/acme/code-sandbox:x/json"),
    req("GET", "/images/code-sandbox:latest/json"), req("GET", "/networks/code-sandbox"),
    req("GET", "/_ping", "Content-Length: 0\r\n"), req("GET", "/_ping", version="HTTP/1.0"),
]

REFUSED = [
    # every method but GET and HEAD
    req("POST", "/containers/create"), req("POST", "/containers/abc/start"), req("POST", "/containers/abc/kill"),
    req("DELETE", "/containers/abc"), req("PUT", "/containers/abc/archive"), req("PATCH", "/_ping"),
    req("OPTIONS", "/_ping"), req("get", "/_ping"), req("Get", "/_ping"), req("GET ", "/_ping"), req("CONNECT", "/_ping"),
    req("POST", "/_ping"), req("POST", "/containers/json"), req("POST", "/containers/abc/json"),
    # bodies and framing
    req("GET", "/_ping", "Content-Length: 5\r\n"), req("GET", "/_ping", "Content-Length: 0\r\nContent-Length: 5\r\n"),
    req("GET", "/_ping", "Transfer-Encoding: chunked\r\n"), req("GET", "/_ping", "Upgrade: tcp\r\nConnection: Upgrade\r\n"),
    req("GET", "/_ping", "Connection: upgrade\r\n"), req("GET", "/_ping", "Expect: 100-continue\r\n"),
    req("GET", "/_ping") + b"x", req("GET", "/_ping") + req("POST", "/containers/create"),
    req("GET", "/_ping") + b"POST /containers/create HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}",
    # routes that read but leak, stream or write
    req("GET", "/containers/abc/logs?follow=1"), req("GET", "/events"), req("GET", "/containers/abc/archive?path=/"),
    req("HEAD", "/containers/abc/archive?path=/"), req("GET", "/containers/abc/export"), req("GET", "/images/get?names=a"),
    req("GET", "/containers/abc/attach"), req("GET", "/containers/abc/attach/ws"), req("GET", "/containers/abc/top"),
    req("GET", "/containers/abc/stats"), req("GET", "/containers/create"), req("GET", "/containers/abc/kill"),
    req("GET", "/containers/abc/start"), req("GET", "/exec/x/start"), req("GET", "/build"), req("GET", "/images/abc/history"),
    req("GET", "/swarm"), req("GET", "/secrets"), req("GET", "/system/df"), req("GET", "/containers/abc"),
    req("GET", "/containers/json/"), req("GET", "/containers//json"), req("GET", "/images//json"),
    # tricks in the path
    req("GET", "/containers/../containers/json"), req("GET", "/containers/abc/../create"), req("GET", "/containers/%2e%2e/json"),
    req("GET", "/containers/abc%2fjson"), req("GET", "//containers/json"), req("GET", "/containers/abc\\json"),
    req("GET", "/images/../../etc/json"), req("GET", "/images/a/./json"), req("GET", "/v1.47/../_ping"),
    req("GET", "http://docker/_ping"), req("GET", "_ping"), req("GET", "*"), req("GET", "/_ping#x y"),
    req("GET", "/containers/json?a=é".encode("utf-8").decode("latin-1")),
    # malformed
    b"", b"GET /_ping HTTP/1.1\r\nHost: docker\r\n", b"GET /_ping\r\n\r\n", b"GET /_ping HTTP/2\r\n\r\n",
    b"GET /_ping HTTP/1.1\nHost: docker\n\n", b"GET /_ping HTTP/1.1\r\nHost: a\nb: c\r\n\r\n",
    b"GET /_ping HTTP/1.1\r\nHost docker\r\n\r\n", b"GET /_ping HTTP/1.1\r\n\x00: x\r\n\r\n",
    b"GET /_ping HTTP/1.1\r\nX: y\r\n\r\n" + b"A" * 20000, b"GET /_ping HTTP/1.1\r\nX: " + b"a" * 20000 + b"\r\n\r\n",
]


@pytest.mark.parametrize("raw", ACCEPTED)
def test_reads_pass(raw):
    assert L.wire_refusal(raw) is None
    L.assert_read_only(raw)


@pytest.mark.parametrize("raw", REFUSED)
def test_everything_else_is_refused(raw):
    assert L.wire_refusal(raw) is not None
    with pytest.raises(L.ReadOnlyViolation):
        L.assert_read_only(raw)


def test_head_of_refuses_writes():
    for method in ("POST", "PUT", "DELETE", "PATCH", "post"):
        with pytest.raises(L.ReadOnlyViolation):
            L.head_of(method, "/containers/create")
    with pytest.raises(L.ReadOnlyViolation):
        L.head_of("GET", "/containers/abc/kill")


def test_send_read_validates_before_it_touches_a_socket(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a socket was opened for a write")
    monkeypatch.setattr(socket, "socket", boom)
    with pytest.raises(L.ReadOnlyViolation):
        L.send_read("/nonexistent.sock", req("POST", "/containers/create"))


# ── integration: a recording daemon behind the relay ────────────────────────

class FakeDaemon:
    """Stands for the real daemon: records every byte it receives, answers 200 with a small JSON."""

    def __init__(self, path: str):
        self.received: list[bytes] = []
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(asyncio.start_unix_server(self._h, path=path))
            ready.set()
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        assert ready.wait(10)

    async def _h(self, r, w):
        data = b""
        try:
            data = await asyncio.wait_for(r.read(65536), 0.5)
        except asyncio.TimeoutError:
            pass
        self.received.append(data)
        body = b'[{"Id":"abc123"},{"Id":"def456"}]' if data.startswith(b"GET /v1.47/containers/json") else b"{}"
        w.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n"
                b"Connection: close\r\n\r\n" % len(body) + body)
        await w.drain()
        w.close()


@pytest.fixture
def relay():
    d = tempfile.mkdtemp(prefix="lro-")
    real = os.path.join(d, "real.sock")
    fake = FakeDaemon(real)
    r = L.ReadOnlyRelay(os.path.join(d, "up.sock"), real)
    yield r, fake, d
    r.close()


def raw_send(path: str, raw: bytes, shut=True) -> bytes:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(path)
    try:
        s.sendall(raw)
        if shut:
            s.shutdown(socket.SHUT_WR)
        out = b""
        while True:
            c = s.recv(65536)
            if not c:
                return out
            out += c
    except (ConnectionResetError, BrokenPipeError):
        return out
    finally:
        s.close()


def only_reads(received: list[bytes]) -> None:
    for data in received:
        assert data, "an empty connection reached the daemon"
        assert L.wire_refusal(data) is None, data[:80]
        assert data.split(b" ", 1)[0] in (b"GET", b"HEAD")
        assert b"\r\n\r\n" in data and data.endswith(b"\r\n\r\n")      # head only: no body, no second request


def test_relay_forwards_reads_and_refuses_writes(relay):
    r, fake, _ = relay
    for raw in ACCEPTED:
        assert raw_send(r.listen, raw).startswith(b"HTTP/1.1 200")
    n_ok = len(fake.received)
    assert n_ok == len(ACCEPTED)
    for raw in REFUSED:
        out = raw_send(r.listen, raw)
        assert not out or out.startswith(b"HTTP/1.1 405"), out[:60]
    assert len(fake.received) == n_ok                                  # not one byte more reached the daemon
    only_reads(fake.received)
    assert sum(r.refused.values()) >= len(REFUSED) - 6                 # (an empty or partial head is just dropped)


def test_headers_of_the_client_never_reach_the_daemon(relay):
    r, fake, _ = relay
    raw_send(r.listen, req("GET", "/_ping", "X-Evil: 1\r\nAuthorization: x\r\nContent-Length: 0\r\n"))
    assert fake.received == [b"GET /_ping HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n\r\n"]


def test_pipelined_second_request_is_dropped(relay):
    r, fake, _ = relay
    two = req("GET", "/_ping") + req("POST", "/containers/create", "Content-Length: 2\r\n") + b"{}"
    assert raw_send(r.listen, two).startswith(b"HTTP/1.1 405")
    assert raw_send(r.listen, req("GET", "/_ping") + b"POST /x HTTP/1.1\r\n\r\n", shut=False).startswith(b"HTTP/1.1 405")
    assert fake.received == []


def test_random_hostile_traffic_never_writes(relay):
    r, fake, _ = relay
    rnd = random.Random(20261221)
    methods = ["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "get", "TRACE", "G ET", ""]
    paths = ["/_ping", "/version", "/containers/json", "/containers/abc/json", "/containers/create", "/containers/abc/start",
             "/containers/abc/kill", "/containers/abc/attach", "/containers/abc/logs", "/images/json", "/images/a/b/json",
             "/images/create?fromImage=x", "/build", "/exec/x/start", "/networks/n", "/networks/create", "/volumes/create",
             "/containers/abc/json/../start", "/containers/%2e%2e/start", "/events", "/info", "/containers/prune",
             "/images/prune", "/system/prune", "/swarm/init", "/plugins/pull"]
    extras = ["", "Content-Length: 3\r\n", "Transfer-Encoding: chunked\r\n", "Upgrade: tcp\r\n", "Connection: Upgrade\r\n",
              "X-Registry-Auth: x\r\n", "Content-Length: 0\r\n"]
    tails = [b"", b"", b"", b"{}", b"\r\n0\r\n\r\n", req("POST", "/containers/create")]
    for _ in range(1500):
        raw = (f"{rnd.choice(methods)} {rnd.choice(paths)}{rnd.choice(['', '?all=1', '?x=%00'])} HTTP/1.1\r\n"
               f"Host: docker\r\n{rnd.choice(extras)}\r\n").encode("latin-1") + rnd.choice(tails)
        raw_send(r.listen, raw)
    assert fake.received, "the fuzz never produced a valid read: the test proves nothing"
    only_reads(fake.received)


def test_the_only_write_path_to_the_daemon_checks_the_bytes(relay):
    r, fake, _ = relay
    for bad in (b"POST /containers/create HTTP/1.1\r\nHost: docker\r\n\r\n", b"GET /_ping HTTP/1.1\r\n\r\nPOST / HTTP/1.1\r\n\r\n"):
        with pytest.raises(L.ReadOnlyViolation):
            asyncio.run_coroutine_threadsafe(r._to_daemon(bad), r.loop).result(5)
    assert fake.received == []
    with pytest.raises(L.ReadOnlyViolation):
        r.get("/containers/abc/kill")
    assert fake.received == []


class StubProxy:
    """Stands for a shadow proxy: reads one request, sends it to the relay socket as it is, returns the answer."""

    def __init__(self, path: str, upstream: str, tag: bytes = b""):
        self.upstream, self.tag = upstream, tag
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(asyncio.start_unix_server(self._h, path=path))
            ready.set()
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        assert ready.wait(10)

    async def _h(self, r, w):
        head = await r.readuntil(b"\r\n\r\n")
        ur, uw = await asyncio.open_unix_connection(self.upstream)
        uw.write(head)
        await uw.drain()
        uw.write_eof()
        resp = await ur.read()
        w.write(resp + self.tag)
        await w.drain()
        w.close()


def test_live_run_end_to_end_only_reads(relay):
    r, fake, d = relay
    socks = {}
    for name in ("python", "rust"):
        socks[name] = os.path.join(d, f"{name}.sock")
        StubProxy(socks[name], r.listen)
    out = L.live_run(r, socks, duration=1.5, interval=0.2, max_requests=400, image="registry.example/acme/code-sandbox:x",
                     network="code-sandbox", max_ids=3, stop_file=None, status_file=os.path.join(d, "status.json"),
                     sleep=lambda s: None if s < 0.1 else __import__("time").sleep(0.1))
    assert out["requests"] > 20 and out["rounds"] >= 1
    assert out["status_diffs"] == 0 and out["upstream_diffs"] == 0 and out["relay_refused"] == {}
    assert len(fake.received) >= out["requests"]
    only_reads(fake.received)
    assert any(b"/containers/abc123/json" in x for x in fake.received)          # discovery went through
    assert (Path(d) / "status.json").exists()
    text = (Path(d) / "status.json").read_text()
    assert "abc123" not in text                                                  # counts and hashes only


def test_live_run_reports_a_difference_between_the_proxies(relay):
    r, fake, d = relay
    socks = {"python": os.path.join(d, "python.sock"), "rust": os.path.join(d, "rust.sock")}
    StubProxy(socks["python"], r.listen)
    StubProxy(socks["rust"], r.listen, tag=b"x")                               # a different body
    out = L.live_run(r, socks, duration=0.8, interval=0.1, max_requests=60, image="img", network="n", max_ids=0,
                     stop_file=None, status_file=None, sleep=lambda s: None)
    assert out["differences"] > 0 and out["body_diffs"] > 0
    only_reads(fake.received)


def test_stop_file_ends_the_run(relay):
    r, fake, d = relay
    socks = {"python": os.path.join(d, "python.sock")}
    StubProxy(socks["python"], r.listen)
    stop = os.path.join(d, "STOP")
    Path(stop).write_text("")
    out = L.live_run(r, socks, duration=60, interval=1, max_requests=10 ** 6, image="i", network="n", max_ids=0,
                     stop_file=stop, status_file=None)
    assert out["stopped_by"].startswith("stop") and out["requests"] == 0


# ── the command line: nothing that sends a write can be combined with --live-readonly ──

@pytest.mark.parametrize("extra", [["--fuzz", "10"], ["--bench", "5"], ["--replay", "x.jsonl"], ["--rust", "/bin/true"],
                                    []])
def test_live_readonly_refuses_write_modes(extra, tmp_path):
    args = [sys.executable, str(PARITY / "shadow.py"), "--live-readonly"] + extra
    if extra:
        args += ["--dir", str(tmp_path)]
    p = subprocess.run(args, capture_output=True, text=True, timeout=60)
    assert p.returncode == 2, p.stderr
    assert "--live-readonly" in p.stderr


def test_replay_requests_builds_wire_bytes(tmp_path):
    sys.path.insert(0, str(PARITY))
    import shadow
    f = tmp_path / "r.jsonl"
    f.write_text('{"method":"POST","target":"/v1.47/containers/create","body_b64":"e30="}\n'
                 "2026-12-01 10:00:00,000 WARNING docker-proxy: DENY POST /containers/abc/exec -> 403 x\n")
    a, b = shadow.replay_requests(str(f))
    assert a.startswith(b"POST /v1.47/containers/create HTTP/1.1\r\n") and b"Content-Length: 2\r\n" in a and a.endswith(b"\r\n\r\n{}")
    assert b == b"POST /containers/abc/exec HTTP/1.1\r\nHost: docker\r\n\r\n"


def test_dechunk():
    assert L.dechunk(b"5\r\nhello\r\n3;x=1\r\n!!!\r\n0\r\n\r\n") == b"hello!!!"
    assert L.dechunk(b"zz\r\nhello") == b""


def test_live_prepare_makes_the_directory_private(tmp_path):
    d = tmp_path / "scratch"
    me = os.getgid()
    p = subprocess.run([sys.executable, str(PARITY / "shadow.py"), "--live-readonly", "--prepare", "--dir", str(d),
                        "--socket-gid", str(me)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert (os.stat(d).st_mode & 0o777) == 0o770


def test_relay_socket_is_never_world_accessible(relay):
    r, fake, _ = relay
    assert (os.stat(r.listen).st_mode & 0o007) == 0
