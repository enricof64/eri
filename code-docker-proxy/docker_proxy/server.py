# SPDX-License-Identifier: MPL-2.0
"""The HTTP/1.1 proxy: one request per client connection, policy from `rules`.

Why a small proxy of our own and not tecnativa/docker-socket-proxy: that one
filters by URL section only (e.g. CONTAINERS=1 POST=1). It cannot look inside
a create body, so "containers + POST" would still allow `Privileged: true`
or a bind mount of `/` — which is the whole point of putting a proxy here.

Wire handling, kept deliberately strict:
- the request head is parsed once (max 64 KiB); `Content-Length` together with
  `Transfer-Encoding`, duplicate lengths or any coding other than `chunked`
  are rejected (no request smuggling);
- the body is read in full (max DOCKER_PROXY_MAX_BODY), validated, and sent
  upstream with an exact `Content-Length`;
- upstream gets `Connection: close` and the response is relayed byte for byte
  until EOF, then the client connection is closed (the docker CLI reconnects);
- attach is a hijacked stream (`Upgrade: tcp`): after the policy check the
  two sockets are spliced in both directions, propagating half-close (the CLI
  closes its write side when stdin ends).
- container operations are forwarded to the container's full ID as returned
  by the label check, so a name cannot be swapped between check and action.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import sys
from typing import List, Tuple

from . import __version__
from .config import Config
from .rules import Denied, Route, check_create, check_start, labelled, route

log = logging.getLogger("docker-proxy")

MAX_HEAD = 64 * 1024
HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer",
       "upgrade", "content-length", "proxy-authorization", "proxy-authenticate"}


class BadRequest(Exception):
    pass


class RequestTimeout(BadRequest):
    """The client was too slow (slow-loris): 408, and the slot is freed."""


Headers = List[Tuple[str, str]]


def _ctl(s: str) -> bool:
    """A control character (bare CR/LF included, NUL, DEL) other than TAB: in a
    header value it would become a second header line towards the daemon, whose
    Go parser accepts a bare LF as a line end."""
    return any((ord(c) < 0x20 and c != "\t") or ord(c) == 0x7F for c in s)


async def read_head(reader: asyncio.StreamReader, max_headers: int = 100,
                    max_line: int = 8 * 1024) -> Tuple[str, str, str, Headers]:
    try:
        raw = await reader.readuntil(b"\r\n\r\n")
    except asyncio.LimitOverrunError:
        raise BadRequest("request head too large") from None
    if len(raw) > MAX_HEAD:
        raise BadRequest("request head too large")
    try:
        text = raw.decode("latin-1")
    except UnicodeDecodeError:  # pragma: no cover - latin-1 decodes anything
        raise BadRequest("bad encoding") from None
    lines = text.split("\r\n")[:-2]
    if len(lines) - 1 > max_headers:
        raise BadRequest("too many headers")
    if any(len(ln) > max_line for ln in lines):
        raise BadRequest("header line too long")
    if any(_ctl(ln) for ln in lines):
        raise BadRequest("control character in the request head")
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[2] not in ("HTTP/1.1", "HTTP/1.0"):
        raise BadRequest("bad request line")
    method, target, version = parts
    if not method.isalpha() or not method.isupper():
        raise BadRequest("bad method")
    headers: Headers = []
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not name or name != name.strip() or any(c in name for c in " \t"):
            raise BadRequest("bad header line")
        headers.append((name, value.strip()))
    return method, target, version, headers


def _get(headers: Headers, name: str) -> List[str]:
    return [v for k, v in headers if k.lower() == name]


MAX_CHUNKS = 4096
MAX_TRAILERS = 32


async def read_body(reader: asyncio.StreamReader, headers: Headers, limit: int) -> bytes:
    cl = _get(headers, "content-length")
    te = _get(headers, "transfer-encoding")
    if cl and te:
        raise BadRequest("both Content-Length and Transfer-Encoding")
    if te:
        if len(te) != 1 or te[0].lower() != "chunked":
            raise BadRequest("unsupported transfer coding")
        parts: List[bytes] = []
        total = chunks = 0
        while True:
            size_line = (await reader.readuntil(b"\r\n"))[:-2].split(b";")[0].strip()
            if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", size_line):
                raise BadRequest("bad chunk size")
            size = int(size_line, 16)
            if size < 0 or total + size > limit:
                raise BadRequest("body too large")
            if size == 0:
                for _ in range(MAX_TRAILERS + 1):
                    if (await reader.readuntil(b"\r\n")) == b"\r\n":   # trailers
                        return b"".join(parts)
                raise BadRequest("too many trailers")
            chunks += 1
            if chunks > MAX_CHUNKS:
                raise BadRequest("too many chunks")
            parts.append(await reader.readexactly(size))
            total += size
            if await reader.readexactly(2) != b"\r\n":
                raise BadRequest("bad chunk terminator")
    if cl:
        if len(set(cl)) != 1 or not (cl[0].isascii() and cl[0].isdigit()):
            raise BadRequest("bad Content-Length")
        n = int(cl[0])
        if n > limit:
            raise BadRequest("body too large")
        return await reader.readexactly(n) if n else b""
    return b""


def _response(status: int, reason: str, message: str) -> bytes:
    body = json.dumps({"message": message}).encode()
    return (f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body


def _upstream_head(method: str, target: str, headers: Headers, body: bytes, upgrade: bool) -> bytes:
    out = [f"{method} {target} HTTP/1.1"]
    for k, v in headers:
        if k.lower() in HOP or k.lower() == "host":
            continue
        out.append(f"{k}: {v}")
    out.append("Host: docker")
    if upgrade:
        out += ["Connection: Upgrade", "Upgrade: tcp"]
    else:
        out.append("Connection: close")
    if body or method in ("POST", "PUT"):
        out.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(out) + "\r\n\r\n").encode("latin-1")


class Proxy:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.sem = asyncio.Semaphore(cfg.max_connections)
        self.stats = {"allowed": 0, "denied": 0}

    async def _open_upstream(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_unix_connection(self.cfg.upstream, limit=MAX_HEAD)

    async def upstream_json(self, path: str) -> Tuple[int, object]:
        """A small GET to the daemon (label check); (status, parsed body)."""
        r, w = await self._open_upstream()
        try:
            w.write(f"GET {path} HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n\r\n".encode())
            await w.drain()
            raw = await r.read()
        finally:
            w.close()
        head, _, body = raw.partition(b"\r\n\r\n")
        status = int(head.split(b" ", 2)[1])
        if b"transfer-encoding: chunked" in head.lower():
            body = _dechunk(body)
        try:
            return status, json.loads(body or b"null")
        except ValueError:
            return status, None

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # Waiting for a slot is bounded too: a flood of idle connections must
        # not queue forever behind the ones that already hold the 64 slots.
        try:
            await asyncio.wait_for(self.sem.acquire(), self.cfg.request_timeout)
        except asyncio.TimeoutError:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
            return
        try:
            try:
                await self._handle(reader, writer)
            except (ConnectionError, asyncio.IncompleteReadError):
                pass
            except Exception:  # noqa: BLE001 - never let one request kill the server
                log.exception("request failed")
            finally:
                try:
                    writer.close()
                except Exception:  # noqa: BLE001
                    pass
        finally:
            self.sem.release()

    async def _deny(self, writer, method, target, status, reason) -> None:
        self.stats["denied"] += 1
        log.warning("DENY %s %s -> %d %s", method, target.split("?")[0], status, reason)
        writer.write(_response(status, {403: "Forbidden", 408: "Request Timeout"}.get(status, "Bad Request"),
                               f"docker-proxy: denied: {reason}"))
        await writer.drain()

    async def _prepare(self, reader, writer, seen: dict):
        """Everything before the forward, under one deadline: head, body, policy
        and (for container operations) the label/mount check at the daemon.
        Returns None when the response was already written."""
        cfg = self.cfg
        try:
            method, target, _version, headers = await asyncio.wait_for(
                read_head(reader, cfg.max_headers, cfg.max_header_line), cfg.head_timeout)
        except asyncio.TimeoutError:
            raise RequestTimeout("request head not received in time") from None
        seen["method"], seen["target"] = method, target
        rt = route(method, target, cfg)
        try:
            body = await asyncio.wait_for(read_body(reader, headers, cfg.max_body), cfg.body_timeout)
        except asyncio.TimeoutError:
            raise RequestTimeout("request body not received in time") from None
        if rt.action == "create":
            try:
                payload = json.loads(body or b"null")
            except ValueError:
                raise Denied("create body is not JSON", 400) from None
            check_create(payload, cfg)
        forward_target = rt.path + ("?" + rt.query if rt.query else "")
        if rt.action == "labelled":
            status, info = await self.upstream_json(
                f"{rt.extra['prefix']}/containers/{rt.container}/json")
            if status == 404:
                writer.write(_response(404, "Not Found", f"No such container: {rt.container}"))
                await writer.drain()
                return None
            if status != 200 or not isinstance(info, dict) or not labelled(info, cfg):
                raise Denied("container is not managed by this proxy (label missing)")
            cid = info.get("Id")
            if not isinstance(cid, str) or not cid.isalnum():
                raise Denied("container inspect without an id")
            if rt.suffix == "/start":
                check_start(info, cfg)    # bind sources are still what create validated
            forward_target = f"{rt.extra['prefix']}/containers/{cid}{rt.suffix}" + \
                ("?" + rt.query if rt.query else "")
        return method, target, headers, body, rt, forward_target

    async def _handle(self, reader, writer) -> None:
        seen = {"method": "-", "target": "-"}
        try:
            try:
                prepared = await asyncio.wait_for(self._prepare(reader, writer, seen),
                                                  self.cfg.request_timeout)
            except asyncio.TimeoutError:
                raise RequestTimeout("request not completed in time") from None
            if prepared is None:
                return
            method, target, headers, body, rt, forward_target = prepared
        except RequestTimeout as e:
            await self._deny(writer, seen["method"], seen["target"], 408, str(e))
            return
        except BadRequest as e:
            await self._deny(writer, seen["method"], seen["target"], 400, str(e))
            return
        except Denied as e:
            await self._deny(writer, seen["method"], seen["target"], e.status, e.reason)
            return
        self.stats["allowed"] += 1
        if self.cfg.log_allowed:
            log.info("ALLOW %s %s", method, forward_target.split("?")[0])
        await self._forward(reader, writer, method, forward_target, headers, body, rt)

    async def _forward(self, reader, writer, method, target, headers, body, rt: Route) -> None:
        try:
            ur, uw = await self._open_upstream()
        except OSError as e:
            writer.write(_response(502, "Bad Gateway", f"docker-proxy: upstream unavailable: {e}"))
            await writer.drain()
            return
        try:
            uw.write(_upstream_head(method, target, headers, body, rt.upgrade) + body)
            await uw.drain()
            if not rt.upgrade:
                await _pipe(ur, writer)
                return
            up = asyncio.ensure_future(_pipe(ur, writer))
            down = asyncio.ensure_future(_pipe(reader, uw, half_close=True))
            await up                     # the daemon ends the stream when the container exits
            down.cancel()
        finally:
            try:
                uw.close()
            except Exception:  # noqa: BLE001
                pass


def _dechunk(data: bytes) -> bytes:
    out = b""
    while data:
        line, _, rest = data.partition(b"\r\n")
        size = int(line.split(b";")[0] or b"0", 16)
        if size == 0:
            break
        out += rest[:size]
        data = rest[size + 2:]
    return out


async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter, half_close: bool = False) -> None:
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk:
                break
            dst.write(chunk)
            await dst.drain()
    except (ConnectionError, asyncio.CancelledError):
        if not half_close:
            raise
        return
    if half_close and dst.can_write_eof():
        try:
            dst.write_eof()
        except OSError:
            pass


async def serve(cfg: Config) -> None:
    proxy = Proxy(cfg)
    if cfg.listen.startswith("unix://"):
        path = cfg.listen[len("unix://"):]
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        old = os.umask(0o177)
        try:
            server = await asyncio.start_unix_server(proxy.handle, path=path, limit=MAX_HEAD)
        finally:
            os.umask(old)
        if cfg.socket_gid is not None:
            os.chown(path, -1, cfg.socket_gid)
        os.chmod(path, cfg.socket_mode)
    elif cfg.listen.startswith("tcp://"):
        host, _, port = cfg.listen[len("tcp://"):].rpartition(":")
        server = await asyncio.start_server(proxy.handle, host=host or "0.0.0.0", port=int(port),
                                            limit=MAX_HEAD)
    else:
        raise SystemExit(f"DOCKER_PROXY_LISTEN must be unix:// or tcp://, got {cfg.listen!r}")
    log.info("docker-proxy %s listening on %s (images=%s networks=%s roots=%s label=%s)",
             __version__, cfg.listen, ",".join(cfg.images), ",".join(cfg.networks),
             ",".join(cfg.bind_roots), cfg.label)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    async with server:
        await stop.wait()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config.from_env()
    problems = cfg.problems()
    if problems:
        for p in problems:
            log.error("config: %s", p)
        sys.exit(2)
    asyncio.run(serve(cfg))


if __name__ == "__main__":
    main()
