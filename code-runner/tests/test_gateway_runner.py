# SPDX-License-Identifier: MPL-2.0
"""The runner side of the egress gateway (docs/dev/eri-code-egress-gateway.md): the flag, the network posture matrix,
the sandbox flags (proxy, DNS, network, egress by address), the self-test flip. Fakes only: no Docker, no network."""
import asyncio
import dataclasses
import json
import os

import pytest

from code_runner import config, gateway, sandbox
from code_runner.engine import PiEngine
from code_runner.workspace import Workspace

GW_KEY = "g" * 40
GW_IP = "192.0.2.53"


def _ws(env, mode="new"):
    return Workspace(mode=mode, path=f"{env['root']}/proj", sid="a" * 32)


def _pairs(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def gw_settings(**over):
    base = dict(full_access=True, gateway=True, gateway_ip=GW_IP, gateway_key=GW_KEY,
                gateway_egress_url="http://192.0.2.54:8080/v1")
    base.update(over)
    return dataclasses.replace(config.settings(), **base)


def fake_docker(internal_by_net):
    async def fake(argv, timeout=60.0):
        net = argv[-1]
        if net not in internal_by_net:
            return {"rc": 1, "out": "", "err": "no such network"}
        return {"rc": 0, "out": "true\n" if internal_by_net[net] else "false\n", "err": ""}
    return fake


def ok(v):
    async def f(s):
        return v
    return f


# ── settings ─────────────────────────────────────────────────────────────────

def test_gateway_settings_from_env(env, monkeypatch, tmp_path):
    s = config.settings()
    assert s.gateway is False and not sandbox.gateway_on(s) and sandbox.sandbox_net(s) == "code-sandbox"
    kf = tmp_path / "k"
    kf.write_text(GW_KEY)
    for k, v in {"CODE_FULL_ACCESS": "1", "CODE_GATEWAY": "1", "CODE_GATEWAY_KEY_FILE": str(kf),
                 "CODE_GATEWAY_IP": GW_IP, "CODE_GATEWAY_EGRESS_URL": "http://192.0.2.54:8080/v1/"}.items():
        monkeypatch.setenv(k, v)
    config.reset()
    s = config.settings()
    assert sandbox.gateway_on(s) and s.gateway_key == GW_KEY and s.gateway_network == "code-sandbox-gw"
    assert sandbox.sandbox_net(s) == "code-sandbox-gw" and sandbox.egress_url_for(s) == "http://192.0.2.54:8080/v1"


def test_the_flag_means_nothing_without_full_access(env):
    s = gw_settings(full_access=False)
    assert not sandbox.gateway_on(s) and sandbox.sandbox_net(s) == "code-sandbox"
    assert sandbox.egress_url_for(s) == s.egress_url and sandbox.gateway_args(s, "tok") == []


# ── network_ok matrix ────────────────────────────────────────────────────────

CASES = [
    # (full_access, gateway, code-sandbox internal, gateway net internal, gateway healthy, key, expected)
    (False, False, True, None, None, GW_KEY, True),        # default regime: internal
    (False, False, False, None, None, GW_KEY, False),
    (False, True, True, None, None, GW_KEY, True),         # flag without full access: ignored
    (True, False, False, None, None, GW_KEY, True),        # full access, no gateway: open network, unchanged
    (True, False, True, None, None, GW_KEY, False),
    (True, True, False, True, True, GW_KEY, True),         # gateway: INTERNAL network + healthy gateway (old net irrelevant)
    (True, True, True, True, True, GW_KEY, True),
    (True, True, False, False, True, GW_KEY, False),       # gateway network not internal: never start
    (True, True, False, True, False, GW_KEY, False),       # gateway down: never fall back to the open network
    (True, True, False, None, True, GW_KEY, None),         # gateway network missing
    (True, True, False, True, True, "short", False),       # no key
    (True, True, False, True, True, "", False),
]


@pytest.mark.parametrize("full,gwflag,old_int,gw_int,healthy,key,expected", CASES)
def test_network_ok_matrix(env, monkeypatch, full, gwflag, old_int, gw_int, healthy, key, expected):
    nets = {"code-sandbox": old_int}
    if gw_int is not None:
        nets["code-sandbox-gw"] = gw_int
    monkeypatch.setattr(sandbox, "exec_cmd", fake_docker(nets))
    monkeypatch.setattr(sandbox, "gateway_healthy", ok(bool(healthy)))
    s = gw_settings(full_access=full, gateway=gwflag, gateway_key=key)
    assert asyncio.run(sandbox.network_ok(s)) is expected


def test_gateway_healthy_uses_the_health_url(env, monkeypatch):
    import httpx
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(200 if req.url.host == "up.example" else 503)

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    assert asyncio.run(sandbox.gateway_healthy(gw_settings(gateway_health_url="http://up.example:3128/health"))) is True
    assert asyncio.run(sandbox.gateway_healthy(gw_settings(gateway_health_url="http://down.example:3128/health"))) is False
    assert seen == ["http://up.example:3128/health", "http://down.example:3128/health"]


# ── sandbox flags ────────────────────────────────────────────────────────────

def test_engine_argv_in_gateway_mode(env):
    s = gw_settings()
    tok = gateway.mint_token(GW_KEY, "a" * 32, 60)
    argv = sandbox.engine_argv(s, _ws(env), "a" * 32, 1, f"{env['state']}/sessions/x/agent",
                               PiEngine.command("eri-nothink", "a" * 32), full_access=True, gateway_token=tok)
    assert _pairs(argv, "--network") == ["code-sandbox-gw"]
    assert _pairs(argv, "--dns") == [GW_IP]
    envs = _pairs(argv, "-e")
    want = f"http://eri:{tok}@{GW_IP}:3128"
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        assert f"{k}={want}" in envs
    assert "NO_PROXY=192.0.2.54,localhost,127.0.0.1" in envs and "NODE_USE_ENV_PROXY=1" in envs
    # nothing else crosses: no egress or MCP key, only this session's gateway token
    assert not any("EGRESS_KEY" in e or "MCP" in e for e in envs)
    assert "--privileged" not in argv and "--network=host" not in argv


def test_engine_argv_without_the_flag_is_unchanged(env):
    s = dataclasses.replace(config.settings(), full_access=True)
    argv = sandbox.engine_argv(s, _ws(env), "a" * 32, 1, f"{env['state']}/sessions/x/agent",
                               PiEngine.command("eri-nothink", "a" * 32), full_access=True, gateway_token="ignored")
    assert _pairs(argv, "--network") == ["code-sandbox"] and "--dns" not in argv
    assert not any(e.startswith(("HTTPS_PROXY", "https_proxy")) for e in _pairs(argv, "-e"))


def test_no_token_no_proxy_flags(env):
    s = gw_settings()
    argv = sandbox.engine_argv(s, _ws(env), "a" * 32, 1, f"{env['state']}/a", ["pi"], gateway_token="")
    assert _pairs(argv, "--network") == ["code-sandbox-gw"] and "--dns" not in argv     # still on the closed network


def test_check_argv_stays_offline_in_gateway_mode(env):
    argv = sandbox.check_argv(gw_settings(), _ws(env, "new"), "a" * 32, "pytest -q")
    assert _pairs(argv, "--network") == ["none"]


# ── self-test ────────────────────────────────────────────────────────────────

def test_selftest_script_in_gateway_mode(env):
    s = gw_settings()
    tok = gateway.mint_token(GW_KEY, "selftest", 60)
    argv = sandbox.selftest_argv(s, "egress-token", ["http://198.51.100.1"], gateway_token=tok)
    assert _pairs(argv, "--network") == ["code-sandbox-gw"] and _pairs(argv, "--dns") == [GW_IP]
    envs = dict(e.split("=", 1) for e in _pairs(argv, "-e") if "=" in e)
    assert envs["GW_IP"] == GW_IP and envs["GW_TOK"] == tok and envs["GW_PROBE"] == "github.com:443"
    assert envs["EGRESS"] == "http://192.0.2.54:8080/v1" and json.loads(envs["BLOCKED"]) == ["http://198.51.100.1"]
    script = argv[-1]
    assert "ProxyHandler({})" in script and "gw_allowed" in script and "gw_unlisted" in script and "gw_private" in script
    compile(script, "selftest", "exec")                                   # the embedded program is valid Python


def test_selftest_endpoint_flips_in_gateway_mode(env, monkeypatch):
    from fastapi.testclient import TestClient

    from code_runner import api
    for k, v in {"CODE_FULL_ACCESS": "1", "CODE_GATEWAY": "1", "CODE_GATEWAY_KEY": GW_KEY, "CODE_GATEWAY_IP": GW_IP}.items():
        monkeypatch.setenv(k, v)
    config.reset()
    monkeypatch.setattr(sandbox, "network_ok", ok(True))
    out = {}

    async def fake_exec(argv, timeout=60.0):
        return {"rc": 0, "out": json.dumps(out) + "\n", "err": ""}

    monkeypatch.setattr(sandbox, "exec_cmd", fake_exec)
    c = TestClient(api.app)
    h = {"Authorization": "Bearer runner-token"}
    good = {"http://x.example": "blocked: URLError", "gw_allowed": "HTTP/1.1 200 Connection established",
            "gw_unlisted": "HTTP/1.1 403 x", "gw_private": "HTTP/1.1 403 x", "egress": 200}
    body = {"blocked": ["http://x.example"]}
    out.update(good)
    r = c.post("/selftest/egress", json=body, headers=h).json()
    assert r["ok"] is True and r["gateway"] is True
    for bad in ({"http://x.example": "REACHABLE"}, {"gw_allowed": "HTTP/1.1 403 x"}, {"gw_unlisted": "HTTP/1.1 200 ok"},
                {"gw_private": "HTTP/1.1 200 ok"}, {"egress": "error: X"}):
        out.clear()
        out.update(good)
        out.update(bad)
        assert c.post("/selftest/egress", json=body, headers=h).json()["ok"] is False, bad


# ── session start refuses without a healthy gateway ──────────────────────────

def test_session_start_fails_closed(env, monkeypatch):
    from code_runner.session_run import RunMixin
    for k, v in {"CODE_FULL_ACCESS": "1", "CODE_GATEWAY": "1", "CODE_GATEWAY_KEY": GW_KEY, "CODE_GATEWAY_IP": GW_IP}.items():
        monkeypatch.setenv(k, v)
    config.reset()
    monkeypatch.setattr(sandbox, "network_ok", ok(False))

    class Sess:
        error_code = ""
        ws = None

    class M(RunMixin):
        s = config.settings()
        engine_factory = None

    m = M()
    m.engine_factory = m._docker_engine
    sess = Sess()
    with pytest.raises(RuntimeError, match="egress gateway regime"):
        asyncio.run(m._prepare_start(sess))
    assert sess.error_code == "sandbox.network"


# ── the run's gateway token: peer binding and a shorter lifetime ─────────────

def _token_maker(**kw):
    from code_runner.session_run import RunMixin

    class Fake(RunMixin):
        def __init__(self, s):
            self.s = s
    return Fake(gw_settings(**kw))


def test_run_token_is_unbound_and_as_long_as_the_run_by_default(env):
    tok = _token_maker()._gateway_token("s1", 1000, False)
    c = gateway.verify_token(GW_KEY, tok)
    assert c["sid"] == "s1" and "bind" not in c and 900 < c["exp"] - int(__import__("time").time()) <= 1000


def test_run_token_bound_and_shorter(env):
    import time
    tok = _token_maker(gateway_bind_peer=True, gateway_token_ttl_s=300)._gateway_token("s1", 1000, False)
    c = gateway.verify_token(GW_KEY, tok)
    assert c["bind"] == 1 and c["exp"] - int(time.time()) <= 300
    # never longer than the run
    tok = _token_maker(gateway_token_ttl_s=5000)._gateway_token("s1", 1000, False)
    assert gateway.verify_token(GW_KEY, tok)["exp"] - int(time.time()) <= 1000


def test_run_token_none_for_children_or_without_the_regime(env):
    assert _token_maker()._gateway_token("s1", 1000, True) == ""
    assert _token_maker(gateway=False)._gateway_token("s1", 1000, False) == ""


def test_bind_and_ttl_settings_from_env(env, monkeypatch):
    monkeypatch.setenv("CODE_GATEWAY_BIND_PEER", "1")
    monkeypatch.setenv("CODE_GATEWAY_TOKEN_TTL_S", "600")
    config.reset()
    s = config.settings()
    assert s.gateway_bind_peer is True and s.gateway_token_ttl_s == 600
    config.reset()
