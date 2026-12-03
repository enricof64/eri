# SPDX-License-Identifier: AGPL-3.0-only
"""The egress proxy of ERI's browser (SPEC §157.5).

Chromium is launched with this proxy for EVERY scheme and with no bypass
(`<-loopback>`: even localhost goes through it), so the browser itself never
resolves a name nor opens a connection: the proxy does, after
`netpolicy.resolve` vetted the address, and it connects to that vetted
address (no DNS rebinding between the check and the connection).

- `CONNECT host:port` (https, wss): tunnel to the vetted address.
- absolute-form `GET http://host/…` (plain http, ws): forwarded in
  origin-form with `Connection: close` both ways, so a kept-alive connection
  can never carry a second request to another host.
- anything else, or a refused destination: `403` with the reason, and the
  connection is closed.

Two deployments, one code path: in-process on 127.0.0.1 (development, the
tests, a single container) or as its own container `browser-egress` (the
production compose: the browser container sits on an internal network whose
only way out is this proxy, so even a compromised renderer cannot reach the
LAN). Run standalone with `python -m browser_agent.proxy`.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import logging
import os
import sys
from typing import Optional, Tuple
from urllib.parse import urlsplit

from . import netpolicy

log = logging.getLogger("browser-agent.proxy")

MAX_LINE = 8192
MAX_HEADERS = 100
HOP = {"proxy-connection", "proxy-authorization", "connection", "keep-alive", "te",
       "trailer", "upgrade-insecure-requests-ignored"}


class EgressProxy:
    def __init__(self, host: str = "127.0.0.1", port: int = 0, *, max_conns: int = 256,
                 connect_timeout: float = 10.0, idle_timeout: float = 120.0, secret: str = ""):
        self.host, self.port = host, port
        # V4-H2: with a secret, every request must carry `Proxy-Authorization: Basic` with it, so
        # another container on the same Docker network cannot use this proxy as its own way out.
        self._secret = (secret or "").encode()
        self.connect_timeout, self.idle_timeout = connect_timeout, idle_timeout
        self._sem = asyncio.Semaphore(max_conns)
        self._server: Optional[asyncio.base_events.Server] = None
        # what was refused, newest last (host, reason): the API reports it to
        # the model when a navigation fails («blocked: private address»)
        self.refused: list = []

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    async def start(self) -> "EgressProxy":
        self._server = await asyncio.start_server(self._client, self.host, self.port,
                                                  limit=MAX_LINE * 4)
        self.port = self._server.sockets[0].getsockname()[1]
        log.info("egress proxy on %s:%d", self.host, self.port)
        return self

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def last_refusal(self, host: str) -> Optional[str]:
        for h, why in reversed(self.refused):
            if h == host:
                return why
        return None

    def _refuse(self, host: str, why: str) -> None:
        self.refused.append((host, why))
        del self.refused[:-50]
        log.info("egress refused: %s (%s)", host, why)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async with self._sem:
            try:
                await self._serve(reader, writer)
            except Exception as e:  # noqa: BLE001 - one bad connection never stops the proxy
                log.debug("proxy connection error: %s", type(e).__name__)
            finally:
                try:
                    writer.close()
                except Exception:  # noqa: BLE001
                    pass

    async def _read_head(self, reader: asyncio.StreamReader) -> Tuple[str, list]:
        line = await asyncio.wait_for(reader.readline(), self.idle_timeout)
        if not line or len(line) > MAX_LINE:
            raise ValueError("bad request line")
        headers = []
        while True:
            h = await asyncio.wait_for(reader.readline(), self.idle_timeout)
            if h in (b"\r\n", b"\n", b""):
                break
            if len(h) > MAX_LINE or len(headers) >= MAX_HEADERS:
                raise ValueError("headers too large")
            headers.append(h.decode("latin-1").rstrip("\r\n"))
        return line.decode("latin-1").rstrip("\r\n"), headers

    async def _deny(self, writer: asyncio.StreamWriter, host: str, why: str) -> None:
        self._refuse(host, why)
        body = f"Blocked by ERI browser egress policy: {why}\n".encode()
        writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain; charset=utf-8\r\n"
                     b"Connection: close\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
        try:
            await writer.drain()
        except Exception:  # noqa: BLE001
            pass

    def _authorized(self, headers: list) -> bool:
        if not self._secret:
            return True
        for h in headers:
            name, _, val = h.partition(":")
            if name.strip().lower() != "proxy-authorization":
                continue
            scheme, _, cred = val.strip().partition(" ")
            if scheme.lower() != "basic":
                return False
            try:
                _user, _, pw = base64.b64decode(cred.strip(), validate=True).partition(b":")
            except ValueError:
                return False
            return hmac.compare_digest(pw, self._secret)
        return False

    async def _challenge(self, writer: asyncio.StreamWriter) -> None:
        self._refuse("-", "proxy authentication required")
        writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                     b"Proxy-Authenticate: Basic realm=\"eri-browser\"\r\n"
                     b"Connection: close\r\nContent-Length: 0\r\n\r\n")
        try:
            await writer.drain()
        except Exception:  # noqa: BLE001
            pass

    async def _open(self, host: str, port: int) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        ip = await asyncio.to_thread(netpolicy.resolve, host, port)
        return await asyncio.wait_for(asyncio.open_connection(ip, port), self.connect_timeout)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line, headers = await self._read_head(reader)
        except (ValueError, asyncio.TimeoutError):
            return
        parts = line.split(" ")
        if len(parts) != 3:
            return
        method, target, version = parts
        if not self._authorized(headers):
            await self._challenge(writer)
            return
        if method.upper() == "CONNECT":
            host, _, port_s = target.rpartition(":")
            try:
                host, port = netpolicy.clean_host(host), int(port_s)
            except (ValueError, netpolicy.Blocked):
                await self._deny(writer, target[:80], "bad CONNECT target")
                return
            try:
                up_r, up_w = await self._open(host, port)
            except netpolicy.Blocked as e:
                await self._deny(writer, host, str(e))
                return
            except (OSError, asyncio.TimeoutError):
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
                await writer.drain()
                return
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await self._pipe(reader, writer, up_r, up_w)
            return
        u = urlsplit(target)
        if u.scheme.lower() != "http" or not u.hostname:
            await self._deny(writer, (u.hostname or target)[:80], "only http:// in absolute form or CONNECT")
            return
        try:
            host = netpolicy.clean_host(u.hostname)
            port = u.port or 80
        except (ValueError, netpolicy.Blocked):
            await self._deny(writer, target[:80], "bad URL")
            return
        try:
            up_r, up_w = await self._open(host, port)
        except netpolicy.Blocked as e:
            await self._deny(writer, host, str(e))
            return
        except (OSError, asyncio.TimeoutError):
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        out = [f"{method} {path} HTTP/1.1"]
        upgrade = False
        for h in headers:
            name = h.split(":", 1)[0].strip().lower()
            if name == "upgrade":
                upgrade = True
            if name in HOP and not (upgrade and name == "connection"):
                continue
            out.append(h)
        if not upgrade:
            out.append("Connection: close")
        else:
            out.append("Connection: Upgrade")
        up_w.write(("\r\n".join(out) + "\r\n\r\n").encode("latin-1"))
        await up_w.drain()
        await self._pipe(reader, writer, up_r, up_w, rewrite_response=not upgrade)

    async def _pipe(self, c_r, c_w, u_r, u_w, rewrite_response: bool = False) -> None:
        async def up() -> None:
            try:
                while True:
                    chunk = await asyncio.wait_for(c_r.read(65536), self.idle_timeout)
                    if not chunk:
                        break
                    u_w.write(chunk)
                    await u_w.drain()
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    u_w.write_eof()
                except Exception:  # noqa: BLE001
                    pass

        async def down() -> None:
            try:
                if rewrite_response:
                    # the response head: force Connection: close (the client
                    # opens a new proxy connection for its next request)
                    head = b""
                    while b"\r\n\r\n" not in head:
                        chunk = await asyncio.wait_for(u_r.read(4096), self.idle_timeout)
                        if not chunk:
                            break
                        head += chunk
                        if len(head) > 65536:
                            break
                    hdr, sep, rest = head.partition(b"\r\n\r\n")
                    if sep:
                        lines = [ln for ln in hdr.split(b"\r\n")
                                 if ln.split(b":", 1)[0].strip().lower()
                                 not in (b"connection", b"keep-alive", b"proxy-connection")]
                        lines.append(b"Connection: close")
                        c_w.write(b"\r\n".join(lines) + b"\r\n\r\n" + rest)
                    else:
                        c_w.write(head)
                    await c_w.drain()
                while True:
                    chunk = await asyncio.wait_for(u_r.read(65536), self.idle_timeout)
                    if not chunk:
                        break
                    c_w.write(chunk)
                    await c_w.drain()
            except Exception:  # noqa: BLE001
                pass

        t_up = asyncio.create_task(up())
        try:
            await down()
        finally:
            t_up.cancel()
            for w in (u_w, c_w):
                try:
                    w.close()
                except Exception:  # noqa: BLE001
                    pass


def configured_secret() -> str:
    """BROWSER_PROXY_SECRET, or the first line of the file BROWSER_PROXY_SECRET_FILE."""
    path = os.getenv("BROWSER_PROXY_SECRET_FILE", "")
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.getenv("BROWSER_PROXY_SECRET", "").strip()


def anon_allowed() -> bool:
    return os.getenv("BROWSER_PROXY_ALLOW_ANON", "").strip().lower() in ("1", "true", "yes", "on")


async def _main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    secret = configured_secret()
    if not secret and not anon_allowed():
        # Fail closed (V4-H2): listening on every interface with no credential makes the proxy a way
        # out for any container on its network. The old behaviour stays one explicit variable away.
        print("browser-egress: BROWSER_PROXY_SECRET is not set. Refusing to start an open proxy. Set the same "
              "BROWSER_PROXY_SECRET (or _FILE) on browser-agent and browser-egress (openssl rand -hex 32), or, "
              "knowingly and temporarily, BROWSER_PROXY_ALLOW_ANON=1.", file=sys.stderr, flush=True)
        raise SystemExit(2)
    if not secret:
        log.warning("BROWSER_PROXY_ALLOW_ANON=1: the egress proxy accepts any client on its network")
    p = EgressProxy(os.getenv("BROWSER_PROXY_LISTEN", "0.0.0.0"),
                    int(os.getenv("BROWSER_PROXY_PORT", "3128")), secret=secret)
    await p.start()
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(_main())
