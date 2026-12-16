# SPDX-License-Identifier: MPL-2.0
"""Audit V4-C2: network identity, container names, start-time mount re-check,
slow clients and header hygiene. Payload shapes are RECORDED from a real docker
CLI (fixtures/recorded_create.json: sandbox.py / pyexec.py argv -> create body)."""
import asyncio
import json
import os
from dataclasses import replace

import pytest
from conftest import IMAGE, LABEL, good_body

from docker_proxy.rules import Denied, check_create, check_start, route
from docker_proxy.server import BadRequest, Proxy, read_body, read_head
from test_server import FULL_ID, FakeDaemon, _req, _request, _run, _status

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "recorded_create.json")


def _recorded(roots):
    text = open(FIX).read().replace('"/p/', f'"{roots["projects"]}/').replace('"/s/', f'"{roots["state"]}/') \
        .replace(":/p/", f":{roots['projects']}/").replace(":/s/", f":{roots['state']}/")
    d = json.loads(text)
    d.pop("_about")
    return d


@pytest.fixture
def recorded(roots):
    for sub in ("wt-code-demo-1", "demo/.git/worktrees/wt-code-demo-1"):
        os.makedirs(os.path.join(roots["projects"], sub), exist_ok=True)
    for sub in ("sessions/s1/agent", "envs/e1"):
        os.makedirs(os.path.join(roots["state"], sub), exist_ok=True)
    os.makedirs(os.path.join(roots["projects"], "tc"), exist_ok=True)
    return _recorded(roots)


# ── what sandbox.py really sends is accepted ────────────────────────────────

@pytest.mark.parametrize("which", ["engine", "check", "selftest", "pyworker"])
def test_recorded_real_cli_payloads_pass(cfg, roots, recorded, which):
    rec = recorded[which]
    cfg2 = replace(cfg, images=cfg.images + ("registry.example/acme/code-sandbox:",))
    name = rec["line"].split("name=")[1].split(" ")[0]
    route("POST", f"/v1.47/containers/create?name={name}", cfg2)
    assert rec["body"]["NetworkingConfig"] == {"EndpointsConfig": {}}     # the CLI sends no alias
    check_create(rec["body"], cfg2)


def test_the_real_cli_sends_exactly_these_network_fields(recorded):
    for rec in recorded.values():
        assert rec["body"]["NetworkingConfig"] == {"EndpointsConfig": {}}
        assert rec["body"]["HostConfig"]["NetworkMode"] in ("code-sandbox", "none")
        for k in ("Dns", "DnsOptions", "DnsSearch", "ExtraHosts", "Links"):
            assert not rec["body"]["HostConfig"].get(k)
        assert not rec["body"].get("MacAddress")


# ── V4-C2 (1): network identity ─────────────────────────────────────────────

ENDPOINT_ATTACKS = [
    {"Aliases": ["code-egress"]},
    {"DNSNames": ["code-egress"]},
    {"Aliases": ["code-egress"], "DNSNames": ["code-egress"]},
    {"IPAMConfig": {"IPv4Address": "172.30.0.2"}},
    {"IPAddress": "172.30.0.2"},
    {"Links": ["eri-brain-api"]},
    {"MacAddress": "02:42:ac:11:00:02"},
    {"DriverOpts": {"com.docker.network.endpoint.sysctls": "net.ipv4.conf.IFNAME.src_valid_mark=1"}},
    {"NetworkID": "abc"},
    {"Gateway": "172.30.0.1"},
]


@pytest.mark.parametrize("ep", ENDPOINT_ATTACKS)
def test_endpoint_identity_is_denied(cfg, roots, ep):
    denied = pytest.raises(Denied, check_create, good_body(roots, NetworkingConfig={"EndpointsConfig": {"code-sandbox": ep}}), cfg)
    assert "endpoint field" in denied.value.reason


@pytest.mark.parametrize("nc", [
    {"EndpointsConfig": {"code-maps": {}}},          # another network than NetworkMode
    {"EndpointsConfig": {"code-sandbox": {}}, "Extra": {"x": 1}},
    {"Aliases": ["code-egress"]},
    "x", [],
])
def test_networking_config_shape_is_structural(cfg, roots, nc):
    if nc == []:
        return                                        # an empty list is "empty" for the CLI's zero values
    with pytest.raises(Denied):
        check_create(good_body(roots, NetworkingConfig=nc), cfg)


@pytest.mark.parametrize("nc", [None, {}, {"EndpointsConfig": {}}, {"EndpointsConfig": None},
                                {"EndpointsConfig": {"code-sandbox": {}}},
                                {"EndpointsConfig": {"code-sandbox": {"Aliases": None, "DNSNames": None,
                                                                      "IPAMConfig": None, "Links": None,
                                                                      "MacAddress": ""}}}])
def test_endpoint_shapes_the_cli_may_send(cfg, roots, nc):
    check_create(good_body(roots, NetworkingConfig=nc), cfg)


@pytest.mark.parametrize("over", [
    {"hc_Dns": ["10.0.0.9"]}, {"hc_DnsSearch": ["evil.test"]}, {"hc_DnsOptions": ["ndots:9"]},
    {"hc_ExtraHosts": ["code-egress:10.0.0.9"]}, {"hc_Links": ["eri-brain-api:db"]},
    {"hc_NetworkMode": "container:abc"}, {"hc_NetworkMode": "host"}, {"hc_NetworkMode": "bridge"},
    {"hc_Sysctls": {"net.ipv4.ip_forward": "1"}}, {"hc_UTSMode": "host"},
    {"MacAddress": "02:42:ac:11:00:02"}, {"Hostname": "code-egress"}, {"Domainname": "evil.test"},
    {"NetworkDisabled": False, "ExposedPorts": {"80/tcp": {}}},
])
def test_other_network_identity_fields_are_denied(cfg, roots, over):
    with pytest.raises(Denied):
        check_create(good_body(roots, **over), cfg)


@pytest.mark.parametrize("name", ["code-egress", "eri-brain-api", "eri-code-", "brain-assist", "x-eri-code-1",
                                  "eri-codeegress", "/code-egress"])
def test_container_name_cannot_claim_a_service_dns_name(cfg, name):
    with pytest.raises(Denied):
        route("POST", f"/v1.47/containers/create?name={name}", cfg)


@pytest.mark.parametrize("name", ["eri-code-abc-1", "eri-py-0123456789ab", "eri-maps-job1", "eri-code-selftest-77"])
def test_runner_container_names_pass(cfg, name):
    assert route("POST", f"/v1.47/containers/create?name={name}", cfg).action == "create"


# ── TOCTOU at start ─────────────────────────────────────────────────────────

def _inspect(roots, binds):
    return {"Id": FULL_ID, "Config": {"Labels": {LABEL: "s1"}}, "HostConfig": {"Binds": binds, "Privileged": False},
            "Mounts": [{"Type": "bind", "Source": b.split(":")[0], "Destination": b.split(":")[1]} for b in binds]}


def test_start_recheck_passes_when_nothing_changed(cfg, roots):
    check_start(_inspect(roots, good_body(roots)["HostConfig"]["Binds"]), cfg)


def test_start_recheck_catches_a_directory_swapped_for_a_symlink(cfg, roots):
    wt = os.path.join(roots["projects"], "wt-code-demo-1")
    binds = [f"{wt}:/work:rw"]
    check_create(good_body(roots, hc_Binds=binds), cfg)                 # create: a real directory
    os.rename(wt, wt + ".real")
    os.symlink(os.path.join(roots["base"], "outside"), wt)               # between create and start
    with pytest.raises(Denied) as e:
        check_start(_inspect(roots, binds), cfg)
    assert "not canonical" in e.value.reason


def test_start_recheck_catches_a_removed_directory(cfg, roots):
    wt = os.path.join(roots["projects"], "wt-code-demo-1")
    os.rmdir(wt)
    with pytest.raises(Denied):
        check_start(_inspect(roots, [f"{wt}:/work:rw"]), cfg)


def test_start_through_the_proxy_is_403_after_the_swap_and_never_reaches_the_daemon(tmp_path, cfg, roots):
    wt = os.path.join(roots["projects"], "wt-code-demo-1")
    binds = [f"{wt}:/work:rw"]
    os.rename(wt, wt + ".real")
    os.symlink(os.path.join(roots["base"], "outside"), wt)

    class D(FakeDaemon):
        def _send(self, writer, status, obj):
            if isinstance(obj, dict) and obj.get("Id") == FULL_ID:
                obj = _inspect(roots, binds)
            FakeDaemon._send(writer, status, obj)

    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(
        s, _req("POST", "/v1.47/containers/abc123/start")), daemon=D()))
    assert _status(resp) == 403 and b"not canonical" in resp
    assert [r["target"] for r in daemon.requests] == ["/v1.47/containers/abc123/json"]   # no start forwarded


# ── wire hygiene ────────────────────────────────────────────────────────────

def _head(reader_bytes: bytes, **kw):
    async def go():
        r = asyncio.StreamReader()
        r.feed_data(reader_bytes)
        r.feed_eof()
        return await read_head(r, **kw)
    return asyncio.run(go())


@pytest.mark.parametrize("bad", [
    b"X-A: a\nTransfer-Encoding: chunked",
    b"X-A: a\rb",
    b"X-A: a\x00b",
    b"X-A: a\x7fb",
])
def test_control_characters_in_header_values_are_rejected(bad):
    with pytest.raises(BadRequest):
        _head(b"POST /v1.47/containers/create HTTP/1.1\r\nHost: docker\r\n" + bad + b"\r\n\r\n")


def test_tab_in_a_value_is_fine():
    _head(b"GET /_ping HTTP/1.1\r\nX-A: a\tb\r\n\r\n")


def test_header_count_and_line_caps():
    many = b"".join(b"X-%d: v\r\n" % i for i in range(150))
    with pytest.raises(BadRequest) as e:
        _head(b"GET /_ping HTTP/1.1\r\n" + many + b"\r\n")
    assert "too many headers" in str(e.value)
    with pytest.raises(BadRequest) as e:
        _head(b"GET /_ping HTTP/1.1\r\nX-A: " + b"a" * 9000 + b"\r\n\r\n")
    assert "too long" in str(e.value)


def test_bare_lf_never_reaches_the_daemon_as_a_second_header(tmp_path, cfg):
    raw = (b"GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\nX-A: a\nTransfer-Encoding: chunked\r\n\r\n")
    daemon, _, resp = asyncio.run(_run(str(tmp_path), cfg, lambda s: _request(s, raw)))
    assert _status(resp) == 400 and daemon.requests == []


def test_many_tiny_chunks_and_trailers_are_capped():
    async def go(data):
        r = asyncio.StreamReader()
        r.feed_data(data)
        r.feed_eof()
        return await read_body(r, [("Transfer-Encoding", "chunked")], 1 << 20)
    with pytest.raises(BadRequest):
        asyncio.run(go(b"1\r\na\r\n" * 5000 + b"0\r\n\r\n"))
    with pytest.raises(BadRequest):
        asyncio.run(go(b"0\r\n" + b"T: v\r\n" * 100 + b"\r\n"))
    assert asyncio.run(go(b"3\r\nabc\r\n0\r\n\r\n")) == b"abc"


# ── slow-loris ──────────────────────────────────────────────────────────────

def test_slowloris_connections_are_evicted_and_the_slots_free_up(tmp_path, cfg):
    fast = replace(cfg, max_connections=4, head_timeout=0.3, body_timeout=0.3, request_timeout=1.0)

    async def go(front):
        loris = []
        for _ in range(4):                               # fill every slot with a client that never finishes
            r, w = await asyncio.open_unix_connection(front)
            w.write(b"GET /v1.47/_ping HTTP/1.1\r\nHost: dock")      # head never completed
            await w.drain()
            loris.append((r, w))
        await asyncio.sleep(0.05)
        # while they hold the slots, a legitimate request must wait ...
        legit = asyncio.ensure_future(_request(front, _req("GET", "/v1.47/_ping")))
        await asyncio.sleep(0.05)
        assert not legit.done()
        # ... and be served as soon as the deadline evicts them
        resp = await asyncio.wait_for(legit, 3)
        evicted = [await asyncio.wait_for(r.read(), 3) for r, _ in loris]
        for _, w in loris:
            w.close()
        return resp, evicted

    daemon, proxy, (resp, evicted) = asyncio.run(_run(str(tmp_path), fast, go))
    assert _status(resp) == 200
    assert all(_status(e) == 408 for e in evicted)
    assert len(daemon.requests) == 1


def test_slow_body_gets_408(tmp_path, cfg, roots):
    fast = replace(cfg, body_timeout=0.3, request_timeout=2.0)

    async def go(front):
        r, w = await asyncio.open_unix_connection(front)
        w.write(b"POST /v1.47/containers/create?name=eri-code-x-1 HTTP/1.1\r\nHost: docker\r\n"
                b"Content-Length: 5000\r\n\r\n{")
        await w.drain()
        data = await asyncio.wait_for(r.read(), 3)
        w.close()
        return data

    daemon, _, resp = asyncio.run(_run(str(tmp_path), fast, go))
    assert _status(resp) == 408 and daemon.requests == []


def test_drip_feed_is_bounded_by_the_total_deadline(tmp_path, cfg):
    fast = replace(cfg, head_timeout=5.0, body_timeout=5.0, request_timeout=1.0)

    async def go(front):
        r, w = await asyncio.open_unix_connection(front)
        loop = asyncio.get_running_loop()
        end = loop.time() + 0.7                          # keeps dripping, but stops before the 1 s deadline
        i = 0
        raw = b"GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\n"
        while loop.time() < end and i < len(raw):
            w.write(raw[i:i + 1])                        # one byte at a time, never finishing
            await w.drain()
            i += 1
            await asyncio.sleep(0.03)
        data = await asyncio.wait_for(r.read(), 3)
        w.close()
        return data

    _, _, resp = asyncio.run(_run(str(tmp_path), fast, go))
    assert _status(resp) == 408
