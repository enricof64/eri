# SPDX-License-Identifier: AGPL-3.0-only
"""The egress proxy over real local sockets (no network)."""
import asyncio

from browser_agent import netpolicy
from browser_agent.proxy import EgressProxy


async def _origin():
    """A tiny HTTP origin on 127.0.0.1 that answers with keep-alive."""
    seen = []

    async def handle(r, w):
        data = await r.read(65536)
        seen.append(data)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: keep-alive\r\n\r\nok")
        await w.drain()
        w.close()
    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1], seen


async def _ask(port, raw):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(raw)
    await w.drain()
    out = await asyncio.wait_for(r.read(65536), 5)
    w.close()
    return out


def test_private_destination_refused(monkeypatch):
    monkeypatch.delenv("BROWSER_ALLOWED_HOSTS", raising=False)

    async def go():
        p = await EgressProxy().start()
        try:
            out = await _ask(p.port, b"CONNECT 10.0.0.1:443 HTTP/1.1\r\nHost: 10.0.0.1:443\r\n\r\n")
            assert out.startswith(b"HTTP/1.1 403") and b"private" in out
            out = await _ask(p.port, b"GET http://127.0.0.1:9/ HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert out.startswith(b"HTTP/1.1 403")
            assert p.last_refusal("10.0.0.1")
        finally:
            await p.close()
    asyncio.run(go())


def test_rebinding_name_refused(monkeypatch):
    monkeypatch.setattr(netpolicy, "RESOLVER", lambda h, p: ["192.168.0.10"])

    async def go():
        p = await EgressProxy().start()
        try:
            out = await _ask(p.port, b"CONNECT evil.example:443 HTTP/1.1\r\n\r\n")
            assert out.startswith(b"HTTP/1.1 403")
        finally:
            await p.close()
    asyncio.run(go())


def test_allowed_http_forwarded_with_connection_close(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", "127.0.0.1")

    async def go():
        srv, port, seen = await _origin()
        p = await EgressProxy().start()
        try:
            out = await _ask(p.port, (f"GET http://127.0.0.1:{port}/a?b=1 HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                                      "Proxy-Connection: keep-alive\r\nProxy-Authorization: x\r\n\r\n").encode())
            assert out.startswith(b"HTTP/1.1 200") and out.endswith(b"ok")
            assert b"Connection: close" in out and b"keep-alive" not in out
            req = seen[0]
            assert req.startswith(b"GET /a?b=1 HTTP/1.1") and b"Proxy-" not in req
            assert b"Connection: close" in req
        finally:
            await p.close()
            srv.close()
    asyncio.run(go())


def test_connect_tunnel(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", "127.0.0.1")

    async def go():
        srv, port, seen = await _origin()
        p = await EgressProxy().start()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", p.port)
            w.write(f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n\r\n".encode())
            await w.drain()
            head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
            assert head.startswith(b"HTTP/1.1 200")
            w.write(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            await w.drain()
            body = await asyncio.wait_for(r.read(65536), 5)
            assert body.endswith(b"ok")
            w.close()
        finally:
            await p.close()
            srv.close()
    asyncio.run(go())


def test_garbage_and_non_http_refused():
    async def go():
        p = await EgressProxy().start()
        try:
            out = await _ask(p.port, b"GET ftp://example.com/ HTTP/1.1\r\n\r\n")
            assert out.startswith(b"HTTP/1.1 403")
            out = await _ask(p.port, b"GET /relative HTTP/1.1\r\n\r\n")
            assert out.startswith(b"HTTP/1.1 403")
        finally:
            await p.close()
    asyncio.run(go())
