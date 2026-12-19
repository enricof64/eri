# SPDX-License-Identifier: MPL-2.0
"""The wire: a fake Docker daemon on a unix socket behind the real proxy."""
import asyncio
import json
import os

from conftest import LABEL, good_body

from docker_proxy.server import Proxy

FULL_ID = "f" * 64


class FakeDaemon:
    """Records every request; answers like dockerd for the few calls used."""

    def __init__(self, labelled_ids=("abc123",)):
        self.requests = []
        self.labelled_ids = labelled_ids

    async def handle(self, reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        lines = head.split("\r\n")
        method, target, _ = lines[0].split(" ")
        headers = {k.lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
        n = int(headers.get("content-length", "0"))
        body = await reader.readexactly(n) if n else b""
        self.requests.append({"method": method, "target": target, "headers": headers, "body": body})
        if "/attach" in target:
            writer.write(b"HTTP/1.1 101 UPGRADED\r\nContent-Type: application/vnd.docker.raw-stream\r\n"
                         b"Connection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
            await writer.drain()
            data = await reader.read()          # until the client half-closes
            writer.write(b"echo:" + data)
            await writer.drain()
            writer.close()
            return
        if target.endswith("/json") and "/containers/" in target and method == "GET":
            ref = target.split("/containers/")[1].split("/")[0]
            if ref == "missing":
                return self._send(writer, 404, {"message": "No such container: missing"})
            labels = {LABEL: "s1"} if ref in self.labelled_ids else {"other": "x"}
            return self._send(writer, 200, {"Id": FULL_ID, "Config": {"Labels": labels}})
        if target.endswith("/containers/create") or "/containers/create?" in target:
            return self._send(writer, 201, {"Id": FULL_ID, "Warnings": []})
        return self._send(writer, 200 if method == "GET" else 204, {} if method == "GET" else None)

    @staticmethod
    def _send(writer, status, obj):
        body = json.dumps(obj).encode() if obj is not None else b""
        writer.write(f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n"
                     f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
        writer.close()


async def _run(tmp, cfg, client_fn, daemon=None):
    from dataclasses import replace
    daemon = daemon or FakeDaemon()
    up = os.path.join(tmp, "up.sock")
    front = os.path.join(tmp, "front.sock")
    dsrv = await asyncio.start_unix_server(daemon.handle, path=up)
    proxy = Proxy(replace(cfg, upstream=up))
    psrv = await asyncio.start_unix_server(proxy.handle, path=front)
    try:
        result = await client_fn(front)
    finally:
        psrv.close()
        dsrv.close()
    return daemon, proxy, result


async def _request(sock, raw: bytes, half_close=False):
    r, w = await asyncio.open_unix_connection(sock)
    w.write(raw)
    await w.drain()
    if half_close:
        w.write_eof()
    data = await r.read()
    w.close()
    return data


def _req(method, target, body=b"", extra=""):
    return (f"{method} {target} HTTP/1.1\r\nHost: docker\r\nUser-Agent: Docker-Client/27\r\n{extra}"
            f"Content-Length: {len(body)}\r\n\r\n").encode() + body


def _status(resp: bytes) -> int:
    return int(resp.split(b" ", 2)[1])


def test_privileged_create_is_403_and_never_reaches_docker(tmp_path, cfg, roots):
    body = json.dumps(good_body(roots, hc_Privileged=True)).encode()
    daemon, proxy, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(
        s, _req("POST", "/v1.47/containers/create?name=eri-code-x-1", body))))
    assert _status(resp) == 403 and b"privileged" in resp.lower()
    assert daemon.requests == [] and proxy.stats["denied"] == 1


def test_root_bind_is_403(tmp_path, cfg, roots):
    body = json.dumps(good_body(roots, hc_Binds=["/:/host"])).encode()
    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(
        s, _req("POST", "/v1.47/containers/create", body))))
    assert _status(resp) == 403 and daemon.requests == []


def test_good_create_is_forwarded_verbatim(tmp_path, cfg, roots):
    body = json.dumps(good_body(roots)).encode()
    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(
        s, _req("POST", "/v1.47/containers/create?name=eri-code-x-1", body))))
    assert _status(resp) == 201
    [req] = daemon.requests
    assert req["target"] == "/v1.47/containers/create?name=eri-code-x-1"
    assert req["body"] == body and req["headers"]["connection"] == "close"


def test_chunked_body_is_decoded(tmp_path, cfg, roots):
    body = json.dumps(good_body(roots)).encode()
    chunked = b"".join(f"{len(body[i:i + 100]):x}\r\n".encode() + body[i:i + 100] + b"\r\n"
                       for i in range(0, len(body), 100)) + b"0\r\n\r\n"
    raw = (b"POST /v1.47/containers/create HTTP/1.1\r\nHost: docker\r\n"
           b"Transfer-Encoding: chunked\r\n\r\n" + chunked)
    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(s, raw)))
    assert _status(resp) == 201 and daemon.requests[0]["body"] == body


def test_smuggling_shapes_are_400(tmp_path, cfg):
    raws = [
        b"POST /v1.47/containers/abc123/start HTTP/1.1\r\nContent-Length: 0\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
        b"POST /v1.47/containers/abc123/start HTTP/1.1\r\nContent-Length: 0\r\nContent-Length: 5\r\n\r\n",
        b"POST /v1.47/containers/abc123/start HTTP/1.1\r\nTransfer-Encoding: gzip\r\n\r\n",
        b"POST /v1.47/containers/abc123/start HTTP/2.0\r\n\r\n",
        b"POST  /v1.47/containers/abc123/start HTTP/1.1\r\n\r\n",
        b"POST /v1.47/containers/abc123/start HTTP/1.1\r\nBad Header: x\r\n\r\n",
    ]

    async def go(s):
        return [await _request(s, r) for r in raws]
    daemon, _, resps = asyncio.run(_run(str(tmp_path), cfg, go))
    assert [_status(r) for r in resps] == [400] * len(raws)
    assert daemon.requests == []


def test_body_too_large(tmp_path, cfg):
    from dataclasses import replace
    small = replace(cfg, max_body=10)
    daemon, _, resp = asyncio.run(_run(str(tmp_path), small, lambda s: _request(
        s, _req("POST", "/v1.47/containers/create", b"x" * 11))))
    assert _status(resp) == 400 and daemon.requests == []


def test_labelled_container_ops_use_the_full_id(tmp_path, cfg):
    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(
        s, _req("POST", "/v1.47/containers/abc123/kill?signal=KILL"))))
    assert _status(resp) == 204
    assert [r["target"] for r in daemon.requests] == [
        "/v1.47/containers/abc123/json", f"/v1.47/containers/{FULL_ID}/kill?signal=KILL"]


def test_unlabelled_container_is_403(tmp_path, cfg):
    async def go(s):
        out = []
        for m, t in (("POST", "/v1.47/containers/postgres/kill"), ("DELETE", "/v1.47/containers/postgres"),
                     ("GET", "/v1.47/containers/postgres/json"), ("GET", "/v1.47/containers/postgres/logs"),
                     ("POST", "/v1.47/containers/postgres/attach?stream=1&stdout=1")):
            out.append(await _request(s, _req(m, t)))
        return out
    daemon, _, resps = asyncio.run(_run(str(tmp_path), cfg, go))
    assert [_status(r) for r in resps] == [403] * 5
    assert all(r["target"].endswith("/json") for r in daemon.requests)   # only the label checks


def test_missing_container_is_404(tmp_path, cfg):
    _, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(
        s, _req("POST", "/v1.47/containers/missing/kill"))))
    assert _status(resp) == 404


def test_denied_endpoint_never_reaches_docker(tmp_path, cfg):
    async def go(s):
        return [await _request(s, _req(m, t)) for m, t in (
            ("POST", "/v1.47/containers/abc123/exec"), ("GET", "/v1.47/info"),
            ("POST", "/v1.47/images/create?fromImage=alpine"), ("GET", "/v1.47/volumes"))]
    daemon, _, resps = asyncio.run(_run(str(tmp_path), cfg, go))
    assert [_status(r) for r in resps] == [403] * 4 and daemon.requests == []
    assert b"docker-proxy: denied" in resps[0]


def test_list_gets_the_label_filter(tmp_path, cfg):
    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(
        s, _req("GET", "/v1.47/containers/json?all=1"))))
    assert _status(resp) == 200
    assert "eri.code.session" in daemon.requests[0]["target"].replace("%22", "").replace("%2E", ".")


def test_attach_is_spliced_both_ways_with_half_close(tmp_path, cfg):
    raw = (b"POST /v1.47/containers/abc123/attach?stream=1&stdin=1&stdout=1 HTTP/1.1\r\n"
           b"Host: docker\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\nhello-stdin")
    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(s, raw, half_close=True)))
    assert resp.startswith(b"HTTP/1.1 101")
    assert resp.endswith(b"echo:hello-stdin")
    att = daemon.requests[-1]
    assert att["target"].startswith(f"/v1.47/containers/{FULL_ID}/attach")
    assert att["headers"]["upgrade"] == "tcp"


def test_upstream_down_is_502(tmp_path, cfg):
    from dataclasses import replace

    async def go():
        front = os.path.join(str(tmp_path), "f.sock")
        proxy = Proxy(replace(cfg, upstream=os.path.join(str(tmp_path), "nope.sock")))
        srv = await asyncio.start_unix_server(proxy.handle, path=front)
        try:
            return await _request(front, _req("GET", "/_ping"))
        finally:
            srv.close()
    assert _status(asyncio.run(go())) == 502


def test_chunk_size_and_length_parsers_are_strict():
    import asyncio
    import pytest
    from docker_proxy import server
    from docker_proxy.server import BadRequest

    async def run(raw, headers):
        r = asyncio.StreamReader()
        r.feed_data(raw)
        r.feed_eof()
        return await server.read_body(r, headers, 1024)

    for size in (b"0x5", b"+5", b"5_0", b"-1"):
        with pytest.raises(BadRequest):
            asyncio.run(run(size + b"\r\nhello\r\n0\r\n\r\n", [("transfer-encoding", "chunked")]))
    with pytest.raises(BadRequest):
        asyncio.run(run(b"", [("content-length", "٥")]))
