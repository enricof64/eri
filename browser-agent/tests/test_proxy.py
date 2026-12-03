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
        monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", f"127.0.0.1:{port}")      # V4-H2: the port is named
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
        monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", f"127.0.0.1:{port}")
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


# ── V4-H2: the proxy is not an open relay for the Docker network ────────────

import base64


def _basic(secret, user="eri"):
    return "Proxy-Authorization: Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode() + "\r\n"


def test_v4h2_secret_required_on_connect_and_plain_http(monkeypatch):
    async def go():
        srv, port, seen = await _origin()
        monkeypatch.setenv("BROWSER_ALLOWED_HOSTS", f"127.0.0.1:{port}")
        p = await EgressProxy(secret="s3cret-v4h2").start()
        try:
            for raw in (f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n\r\n",
                        f"GET http://127.0.0.1:{port}/ HTTP/1.1\r\nHost: x\r\n\r\n",
                        f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\n{_basic('wrong')}\r\n",
                        f"GET http://127.0.0.1:{port}/ HTTP/1.1\r\n{_basic('s3cret-v4h2x')}\r\n",
                        f"GET http://127.0.0.1:{port}/ HTTP/1.1\r\nProxy-Authorization: Bearer s3cret-v4h2\r\n\r\n"):
                out = await _ask(p.port, raw.encode())
                assert out.startswith(b"HTTP/1.1 407") and b"Proxy-Authenticate: Basic" in out, raw
            assert seen == []                                   # nothing reached the origin
            out = await _ask(p.port, (f"GET http://127.0.0.1:{port}/ HTTP/1.1\r\nHost: x\r\n"
                                      f"{_basic('s3cret-v4h2')}\r\n").encode())
            assert out.startswith(b"HTTP/1.1 200") and out.endswith(b"ok")
            assert b"Proxy-Authorization" not in seen[0]       # the secret is not forwarded
        finally:
            await p.close()
            srv.close()
    asyncio.run(go())


def test_v4h2_standalone_refuses_to_start_without_a_secret(monkeypatch, capsys):
    import pytest
    from browser_agent import proxy
    for k in ("BROWSER_PROXY_SECRET", "BROWSER_PROXY_SECRET_FILE", "BROWSER_PROXY_ALLOW_ANON"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(SystemExit) as e:
        asyncio.run(proxy._main())
    assert e.value.code == 2
    assert "BROWSER_PROXY_SECRET" in capsys.readouterr().err


def test_v4h2_secret_from_file_and_explicit_anonymous_opt_out(monkeypatch, tmp_path):
    from browser_agent import proxy
    f = tmp_path / "s"
    f.write_text("from-file\n")
    monkeypatch.setenv("BROWSER_PROXY_SECRET_FILE", str(f))
    monkeypatch.delenv("BROWSER_PROXY_SECRET", raising=False)
    assert proxy.configured_secret() == "from-file"
    monkeypatch.delenv("BROWSER_PROXY_SECRET_FILE")
    assert proxy.configured_secret() == ""
    monkeypatch.setenv("BROWSER_PROXY_ALLOW_ANON", "1")
    assert proxy.anon_allowed() is True
