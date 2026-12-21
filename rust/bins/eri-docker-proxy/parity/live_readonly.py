# SPDX-License-Identifier: MPL-2.0
"""Read-only access to a REAL Docker daemon for the shadow run of eri-docker-proxy.

The proxies of the shadow pair never see the daemon's socket. They talk to a
relay listening in the scratch directory, and the relay is the only thing that
connects to the real socket. The relay is ONE choke point:

  * every byte that reaches the daemon is written by `ReadOnlyRelay._to_daemon`,
    which validates the exact bytes first (`wire_refusal`) and raises
    `ReadOnlyViolation` instead of writing when anything is off;
  * what is forwarded is rebuilt from the validated method and target alone
    (`GET <target> HTTP/1.1`, `Host: docker`, `Connection: close`): the client's
    headers never reach the daemon, nothing can be smuggled behind them;
  * a connection serves ONE request (no keep-alive, no pipelining, no upgrade);
  * the relay socket is 0600/0660, in a directory that is 0750/0770: the relay is a
    window on the daemon that bypasses the proxies' label checks, so keep the scratch
    directory where no other container mounts it.

What passes: `GET` and `HEAD` of `_ping`, `version`, `info`, `containers/json`,
`containers/<id>/json`, `images/json`, `images/<ref>/json`, `networks/<name>`,
with an optional `/vX.Y` prefix and a plain query string. Everything else is
refused with 405 and counted: every other method, every body, `logs`, `events`,
`archive`, `export`, `images/get`, `attach`, anything with `..`, `%` or `//` in
the path.

The driver of the live run (`live_run`) sends only requests that pass the same
check (`assert_read_only`) before it writes them to a proxy socket.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import socket
import threading
import time
from pathlib import Path

READ_ONLY_METHODS = ("GET", "HEAD")
MAX_HEAD = 16 * 1024
MAX_RESPONSE = 8 * 1024 * 1024

_SEG = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"
_REF = r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}(?:/[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}){0,7}"
ROUTES = (
    ("ping", re.compile(r"/_ping")),
    ("version", re.compile(r"/version")),
    ("info", re.compile(r"/info")),
    ("containers/json", re.compile(r"/containers/json")),
    ("containers/<id>/json", re.compile(rf"/containers/{_SEG}/json")),
    ("images/json", re.compile(r"/images/json")),
    ("images/<ref>/json", re.compile(rf"/images/{_REF}/json")),
    ("networks/<name>", re.compile(rf"/networks/{_SEG}")),
)
_PREFIX = re.compile(r"/v[0-9]{1,3}\.[0-9]{1,3}(?=/)")
_QUERY = re.compile(r'[A-Za-z0-9_=&%.,:{}\[\]"~*@-]{0,1024}')
_TARGET_OK = re.compile(r"[\x21-\x7e]{1,2048}")             # printable ASCII, no space
_FORBIDDEN_HEADERS = ("transfer-encoding", "upgrade", "expect", "te", "trailer")


class ReadOnlyViolation(Exception):
    """Something that is not a plain read reached the choke point."""


def route_class(target: str) -> str | None:
    """The route (ids and refs folded to `<id>` / `<ref>`) if `target` is an allowed read, else None."""
    if not _TARGET_OK.fullmatch(target):
        return None
    path, _, query = target.partition("?")
    if "%" in path or "//" in path or "\\" in path or ".." in path:
        return None
    if not _QUERY.fullmatch(query):
        return None
    path = _PREFIX.sub("", path, count=1)
    for name, rx in ROUTES:
        if rx.fullmatch(path):
            return name
    return None


def wire_refusal(raw: bytes) -> str | None:
    """None when `raw` is exactly ONE bodiless GET/HEAD of an allowed route; otherwise the reason.

    Looks at the bytes themselves, not at metadata: the request line, every header,
    and whatever follows the end of the head (pipelining)."""
    head, sep, rest = raw.partition(b"\r\n\r\n")
    if not sep:
        return "incomplete head"
    if len(head) > MAX_HEAD:
        return "head too large"
    if rest:
        return "bytes after the head (pipelining or body)"
    try:
        text = head.decode("ascii")
    except UnicodeDecodeError:
        return "non-ascii head"
    if "\x00" in text or "\r" in text.replace("\r\n", "") or "\n" in text.replace("\r\n", ""):
        return "bare CR/LF or NUL in the head"
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3:
        return "bad request line"
    method, target, version = parts
    if method not in READ_ONLY_METHODS:
        return f"method {method[:12]!r} is not a read"
    if version not in ("HTTP/1.0", "HTTP/1.1"):
        return "bad http version"
    if route_class(target) is None:
        return "route is not an allowed read"
    for ln in lines[1:]:
        name, colon, value = ln.partition(":")
        if not colon or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
            return "bad header line"
        n, v = name.lower(), value.strip().lower()
        if n == "content-length" and v != "0":
            return "request body"
        if n in _FORBIDDEN_HEADERS:
            return f"header {n} is not allowed"
        if n == "connection" and "upgrade" in v:
            return "upgrade"
    return None


def assert_read_only(raw: bytes) -> None:
    why = wire_refusal(raw)
    if why:
        raise ReadOnlyViolation(why)


def head_of(method: str, target: str) -> bytes:
    """The request the driver sends to a proxy (and the shape the relay forwards)."""
    raw = f"{method} {target} HTTP/1.1\r\nHost: docker\r\n\r\n".encode("ascii")
    assert_read_only(raw)
    return raw


def split_response(resp: bytes) -> tuple[str, bytes]:
    """(status, comparison key) of a response: status code, headers without Date, sha256 of the body.

    Only counts and hashes are kept by the live run: a container's inspect carries its environment."""
    head, _, body = resp.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = lines[0].split(" ", 2)[1] if lines and lines[0].count(" ") >= 1 else "closed"
    keep = [ln for ln in lines[1:] if not ln.lower().startswith("date:")]
    return status, ("\r\n".join(keep)).encode("latin-1") + b"\n" + hashlib.sha256(body).digest()


def dechunk(body: bytes) -> bytes:
    """The body of a chunked response (the daemon answers `Connection: close`, and may chunk)."""
    out = b""
    while body:
        size_line, _, body = body.partition(b"\r\n")
        try:
            size = int(size_line.split(b";")[0], 16)
        except ValueError:
            break
        if size == 0:
            break
        out += body[:size]
        body = body[size + 2:]
    return out


# ── the relay ───────────────────────────────────────────────────────────────

class ReadOnlyRelay:
    """Listens on `listen`, forwards validated reads to the real daemon at `real`. Duck-types the
    `mark()/since()` interface of the scripted daemon of the golden cases."""

    def __init__(self, listen: str, real: str, io_timeout: float = 10.0, gid: int | None = None):
        self.listen, self.real, self.io_timeout = listen, real, io_timeout
        self.requests: list[bytes] = []          # the heads that passed, as the proxies sent them
        self.refused: dict[str, int] = {}
        self.forwarded = 0
        self._lock = threading.Lock()
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            if os.path.exists(listen):
                os.unlink(listen)
            self.loop.run_until_complete(asyncio.start_unix_server(self._handle, path=listen))
            # Whoever can connect here can read the daemon (container inspects carry their Env): 0600 root,
            # or 0660 with the group of the unprivileged Rust image. Never world-accessible.
            if gid is not None:
                os.chown(listen, 0, gid)
            os.chmod(listen, 0o660 if gid is not None else 0o600)
            ready.set()
            self.loop.run_forever()

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        if not ready.wait(10):
            raise RuntimeError("relay did not start")

    # the scripted-daemon interface used by shadow.one()
    def mark(self) -> int:
        with self._lock:
            return len(self.requests)

    def since(self, mark: int) -> list[bytes]:
        with self._lock:
            return list(self.requests[mark:])

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        try:
            os.unlink(self.listen)
        except OSError:
            pass

    # ONE function writes to the real daemon
    async def _to_daemon(self, raw: bytes) -> bytes:
        assert_read_only(raw)                       # the exact bytes, right before they are written
        method, target, _ = raw.split(b"\r\n", 1)[0].decode("ascii").split(" ")
        out = f"{method} {target} HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n\r\n".encode("ascii")
        assert_read_only(out)                       # and what is actually sent
        r, w = await asyncio.wait_for(asyncio.open_unix_connection(self.real, limit=MAX_RESPONSE), self.io_timeout)
        try:
            w.write(out)
            await w.drain()
            data = b""
            while len(data) < MAX_RESPONSE:
                chunk = await asyncio.wait_for(r.read(65536), self.io_timeout)
                if not chunk:
                    break
                data += chunk
            return data
        finally:
            w.close()

    def _refuse_reply(self, why: str) -> bytes:
        body = json.dumps({"message": f"read-only shadow relay: {why}"}).encode()
        return (b"HTTP/1.1 405 Method Not Allowed\r\nContent-Type: application/json\r\n"
                b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
                self._count("unreadable head")
                return
            # anything the client sent after the head (a body, a second request) must be absent
            try:
                extra = await asyncio.wait_for(reader.read(1), 0.05)
            except asyncio.TimeoutError:
                extra = b""
            why = wire_refusal(head + extra)
            if why:
                self._count(why)
                writer.write(self._refuse_reply(why))
                await writer.drain()
                return
            with self._lock:
                self.requests.append(head)
            try:
                resp = await self._to_daemon(head)
            except (OSError, asyncio.TimeoutError):
                self._count("daemon unreachable")
                writer.write(self._refuse_reply("daemon unreachable"))
                await writer.drain()
                return
            self.forwarded += 1
            writer.write(resp)
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    def _count(self, why: str) -> None:
        with self._lock:
            self.refused[why] = self.refused.get(why, 0) + 1

    def get(self, target: str) -> tuple[str, bytes]:
        """A read made by the driver itself (discovery), through the same choke point."""
        raw = head_of("GET", target)
        resp = asyncio.run_coroutine_threadsafe(self._to_daemon(raw), self.loop).result(self.io_timeout + 5)
        head, _, body = resp.partition(b"\r\n\r\n")
        if b"transfer-encoding: chunked" in head.lower():
            body = dechunk(body)
        return head.split(b" ", 2)[1].decode(), body


# ── the live run ────────────────────────────────────────────────────────────

def send_read(sock_path: str, raw: bytes, timeout: float = 15.0) -> bytes:
    assert_read_only(raw)                           # also here: nothing unvalidated reaches a proxy socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(sock_path)
    try:
        s.sendall(raw)
        s.shutdown(socket.SHUT_WR)
        out = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                return out
            out += chunk
    except (ConnectionResetError, BrokenPipeError):
        return out
    finally:
        s.close()


def round_targets(relay: ReadOnlyRelay, image: str, network: str, max_ids: int) -> list[tuple[str, str]]:
    """The reads of one round: fixed routes, then up to `max_ids` inspects of containers the daemon lists."""
    fixed = [("GET", "/v1.47/_ping"), ("HEAD", "/v1.47/_ping"), ("GET", "/_ping"), ("GET", "/version"),
             ("GET", "/v1.47/containers/json"), ("GET", "/v1.47/containers/json?all=1"),
             ("GET", '/v1.47/containers/json?filters={"label":["eri.code.session"]}'),
             ("GET", "/v1.47/images/json"), ("GET", f"/v1.47/images/{image}/json"),
             ("GET", f"/v1.47/networks/{network}"), ("GET", "/v1.47/info"), ("GET", "/v1.47/containers/missing/json")]
    ids: list[str] = []
    try:
        status, body = relay.get("/v1.47/containers/json?all=1")
        if status == "200":
            ids = [c["Id"] for c in json.loads(body)][:max_ids]
    except (ValueError, KeyError, TypeError, OSError, asyncio.TimeoutError):
        pass
    return fixed + [("GET", f"/v1.47/containers/{i}/json") for i in ids]


def live_run(relay: ReadOnlyRelay, socks: dict, *, duration: float, interval: float, max_requests: int,
             image: str, network: str, max_ids: int, stop_file: str | None, status_file: str | None,
             sleep=time.sleep, now=time.monotonic, should_stop=lambda: False) -> dict:
    """Send the same reads to every proxy until `duration` is over, a stop file appears or `max_requests` is hit.
    Keeps counts and hashes only."""
    t_end = now() + duration
    total = rounds = 0
    stat: dict[str, dict[str, dict[str, int]]] = {n: {} for n in socks}      # proxy -> route -> status -> n
    diffs: list[dict] = []
    flaky = body_diffs = status_diffs = upstream_diffs = 0

    def one(path: str, raw: bytes):
        m = relay.mark()
        resp = send_read(path, raw)
        time.sleep(0.002)
        return resp, relay.since(m)

    stopped = "duration"
    while True:
        if should_stop() or (stop_file and os.path.exists(stop_file)):
            stopped = "stop file or signal"
            break
        if now() >= t_end:
            break
        if total >= max_requests:
            stopped = "max requests"
            break
        rounds += 1
        for method, target in round_targets(relay, image, network, max_ids):
            if total >= max_requests or now() >= t_end or should_stop():
                break
            raw = head_of(method, target)
            cls = route_class(target) or "?"
            for attempt in (0, 1):
                got = {n: one(p, raw) for n, p in socks.items()}
                total += len(socks)
                keys = {n: split_response(g[0]) for n, g in got.items()}
                same_status = len({k[0] for k in keys.values()}) == 1
                same_all = len({k[1] for k in keys.values()}) == 1 and same_status
                if same_all or attempt == 1:
                    break                     # a live daemon moves between two calls: one retry
            for n, (st, _) in keys.items():
                stat[n].setdefault(cls, {}).setdefault(st, 0)
                stat[n][cls][st] += 1
            up_equal = len({tuple(g[1]) for g in got.values()}) == 1
            if attempt == 1 and same_all:
                flaky += 1
            if not same_all:
                body_diffs += same_status
                status_diffs += not same_status
                diffs.append({"method": method, "route": cls, "status": {n: k[0] for n, k in keys.items()},
                              "same_status": same_status, "upstream_equal": up_equal,
                              "key_sha": {n: hashlib.sha256(k[1]).hexdigest()[:10] for n, k in keys.items()}})
            elif not up_equal:
                upstream_diffs += 1
                diffs.append({"method": method, "route": cls, "upstream_equal": False})
            sleep(0.05)
        snapshot = {"rounds": rounds, "requests": total, "status_diffs": status_diffs, "body_diffs": body_diffs,
                    "upstream_diffs": upstream_diffs, "flaky_recovered": flaky, "statuses": stat,
                    "relay_forwarded": relay.forwarded, "relay_refused": dict(relay.refused),
                    "last_round_unix": int(time.time())}
        if status_file:
            Path(status_file).write_text(json.dumps(snapshot, indent=1))
        if should_stop() or (stop_file and os.path.exists(stop_file)):
            stopped = "stop file or signal"
            break
        sleep(interval)
    return {"mode": "live-readonly", "stopped_by": stopped, "rounds": rounds, "requests": total,
            "differences": len(diffs), "status_diffs": status_diffs, "body_diffs": body_diffs,
            "upstream_diffs": upstream_diffs, "flaky_recovered": flaky, "statuses": stat,
            "relay_forwarded": relay.forwarded, "relay_refused": dict(relay.refused), "first_differences": diffs[:20]}
