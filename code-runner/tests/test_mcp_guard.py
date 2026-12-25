# SPDX-License-Identifier: MPL-2.0
"""Egress MCP guard (audit 25/12, F1): read allowlist, runner-signed grants, method filter, volume cap, bound token.
A fake MCP server and invented data only."""
import asyncio
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import egress, mcp_ctl, mcp_guard, tokens
from code_runner.config import Settings
from conftest import EGRESS_KEY

PROOF = "p" * 40


class FakeMcp:
    def __init__(self):
        self.seen = []

    def __call__(self, req):
        self.seen.append(req.content)
        assert req.headers["authorization"] == "Bearer the-mcp-bearer"
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "x" * 100}]}})


def rpc(method, params=None, i=1):
    d = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        d["params"] = params
    return d


def call(tool, args=None):
    return rpc("tools/call", {"name": tool, "arguments": args or {}})


def setup(monkeypatch, mode="enforce", **extra):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_MCP_BRAIN_URL", "http://brain.invalid/mcp")
    monkeypatch.setenv("CODE_MCP_CODING_URL", "http://coding.invalid/mcp")
    monkeypatch.setenv("CODE_MCP_GUARD", mode)
    monkeypatch.setenv("CODE_MCP_PROOF_KEY", PROOF)
    for k, v in extra.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(egress, "read_secret", lambda p: "the-mcp-bearer" if p == "bearer-file" else "")
    monkeypatch.setenv("CODE_MCP_TOKEN_FILE", "bearer-file")
    egress.GUARD = mcp_guard.State()
    fake = FakeMcp()
    egress.TRANSPORT = httpx.MockTransport(fake)
    return fake


@pytest.fixture
def cl(monkeypatch):
    fake = setup(monkeypatch)
    with TestClient(egress.app) as c:
        yield c, fake
    egress.TRANSPORT = None


def hdr(sid="s1", bind=False, **kw):
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, sid, [], 60, mcp=True, bind=bind, **kw)}


def post_ctl(c, body, sig):
    return c.post("/internal/mcp-ctl", content=body, headers={"X-Eri-Sig": sig})


def test_read_tool_passes_and_is_counted(cl):
    c, fake = cl
    r = c.post("/mcp/eri-brain", headers=hdr(), json=call("search_memories", {"query": "invented gardening note"}))
    assert r.status_code == 200 and len(fake.seen) == 1
    u = egress.GUARD.usage["s1"]
    assert u["calls"] == 1 and u["bytes_out"] > 0 and u["tools"] == {"search_memories": 1}


def test_write_tool_needs_a_grant(cl):
    c, fake = cl
    r = c.post("/mcp/eri-brain", headers=hdr(), json=call("delete_memory", {"id": "m-1"}))
    assert r.status_code == 403 and r.json()["error"]["code"] == "egress.mcp_guard" and not fake.seen


def test_grant_is_single_use_and_bound_to_arguments(cl):
    c, fake = cl
    body, sig = mcp_guard.make_grant(PROOF, "s1", "eri-brain", "add_memory", {"text": "invented"})
    assert post_ctl(c, body, sig).json() == {"ok": True}
    # other arguments: refused, the grant is kept
    assert c.post("/mcp/eri-brain", headers=hdr(), json=call("add_memory", {"text": "other"})).status_code == 403
    assert c.post("/mcp/eri-brain", headers=hdr(), json=call("add_memory", {"text": "invented"})).status_code == 200
    # one time
    assert c.post("/mcp/eri-brain", headers=hdr(), json=call("add_memory", {"text": "invented"})).status_code == 403
    assert len(fake.seen) == 1


def test_grant_is_bound_to_session_and_server(cl):
    c, _ = cl
    body, sig = mcp_guard.make_grant(PROOF, "s1", "eri-brain", "add_memory")
    post_ctl(c, body, sig)
    assert c.post("/mcp/eri-coding", headers=hdr(), json=call("add_memory")).status_code == 403
    assert c.post("/mcp/eri-brain", headers=hdr("s2"), json=call("add_memory")).status_code == 403
    assert c.post("/mcp/eri-brain", headers=hdr("s1"), json=call("add_memory")).status_code == 200


def test_forged_or_expired_grants_are_refused(cl):
    c, _ = cl
    body, _sig = mcp_guard.make_grant(PROOF, "s1", "eri-brain", "add_memory")
    assert post_ctl(c, body, "0" * 64).status_code == 403
    assert post_ctl(c, body, mcp_guard.sign("q" * 40, body)).status_code == 403     # signed with another key
    old, osig = mcp_guard.make_grant(PROOF, "s1", "eri-brain", "add_memory", now=1000)
    assert post_ctl(c, old, osig).status_code == 403
    assert c.post("/mcp/eri-brain", headers=hdr(), json=call("add_memory")).status_code == 403


def test_the_egress_token_alone_cannot_mint(cl):
    c, _ = cl
    # a session token is not a proof key: signing with it does not work
    body, _ = mcp_guard.make_grant(PROOF, "s1", "eri-brain", "add_memory")
    assert post_ctl(c, body, mcp_guard.sign(EGRESS_KEY, body)).status_code == 403


@pytest.mark.parametrize("method", ["resources/read", "prompts/get", "sampling/createMessage",
                                    "logging/setLevel", "completion/complete"])
def test_other_methods_are_refused(cl, method):
    c, fake = cl
    assert c.post("/mcp/eri-brain", headers=hdr(), json=rpc(method, {})).status_code == 403
    assert not fake.seen


def test_harness_methods_pass(cl):
    c, fake = cl
    for m in ("initialize", "tools/list", "ping"):
        assert c.post("/mcp/eri-brain", headers=hdr(), json=rpc(m, {})).status_code == 200
    assert c.post("/mcp/eri-brain", headers=hdr(),
                  json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 200


def test_client_response_garbage_and_hidden_batch_are_refused(cl):
    c, fake = cl
    assert c.post("/mcp/eri-brain", headers=hdr(), json={"jsonrpc": "2.0", "id": 1, "result": {}}).status_code == 403
    assert c.post("/mcp/eri-brain", headers=hdr(), content=b"not json").status_code == 403
    batch = [call("search_memories", {"query": "a"}), call("create_task", {"title": "t"})]
    assert c.post("/mcp/eri-brain", headers=hdr(), json=batch).status_code == 403
    assert not fake.seen


def test_volume_cap_trips_and_alerts(monkeypatch, caplog):
    setup(monkeypatch, CODE_MCP_MAX_CALLS="3")
    with TestClient(egress.app) as c, caplog.at_level(logging.INFO, logger="code-runner.egress"):
        codes = [c.post("/mcp/eri-brain", headers=hdr(), json=call("search_documents", {"q": "x"})).status_code
                 for _ in range(5)]
    egress.TRANSPORT = None
    assert codes == [200, 200, 200, 403, 403]
    assert egress.STATS["mcp_trips"] >= 1
    assert any("ALERT volume cap" in r.message for r in caplog.records)


def test_byte_cap_trips(monkeypatch):
    setup(monkeypatch, CODE_MCP_MAX_BYTES="150")
    with TestClient(egress.app) as c:
        codes = [c.post("/mcp/eri-brain", headers=hdr(), json=call("get_document", {"id": "d"})).status_code
                 for _ in range(3)]
    egress.TRANSPORT = None
    assert codes[0] == 200 and codes[-1] == 403


def test_logs_carry_names_and_sizes_not_content(monkeypatch, caplog):
    setup(monkeypatch)
    with TestClient(egress.app) as c, caplog.at_level(logging.INFO, logger="code-runner.egress"):
        c.post("/mcp/eri-brain", headers=hdr(), json=call("search_memories", {"query": "SECRET-INVENTED-PHRASE"}))
    egress.TRANSPORT = None
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "search_memories" in text and "req_bytes=" in text and "SECRET-INVENTED-PHRASE" not in text


def test_bound_token_works_from_one_peer_and_dies_with_the_session(cl):
    c, fake = cl
    h = hdr("s9", bind=True)
    assert c.post("/mcp/eri-brain", headers=h, json=call("list_tasks")).status_code == 200
    egress.GUARD.bound["s9"] = "10.9.9.9"                   # the first peer was somebody else
    assert c.post("/mcp/eri-brain", headers=h, json=call("list_tasks")).status_code == 403
    body, sig = mcp_guard.make_bind(PROOF, "s9", "testclient")
    post_ctl(c, body, sig)
    assert c.post("/mcp/eri-brain", headers=h, json=call("list_tasks")).status_code == 200
    body, sig = mcp_guard.make_revoke(PROOF, "s9")
    post_ctl(c, body, sig)
    assert c.post("/mcp/eri-brain", headers=h, json=call("list_tasks")).status_code == 403


def test_audit_mode_logs_but_relays(monkeypatch, caplog):
    fake = setup(monkeypatch, mode="audit")
    with TestClient(egress.app) as c, caplog.at_level(logging.INFO, logger="code-runner.egress"):
        r = c.post("/mcp/eri-brain", headers=hdr(), json=call("delete_memory", {"id": "m"}))
    egress.TRANSPORT = None
    assert r.status_code == 200 and len(fake.seen) == 1
    assert any("WOULD-DENY" in rec.message for rec in caplog.records)


def test_off_is_todays_behaviour(monkeypatch):
    fake = setup(monkeypatch, mode="off")
    with TestClient(egress.app) as c:
        r = c.post("/mcp/eri-brain", headers=hdr(), content=b"anything at all")
        ctl = c.post("/internal/mcp-ctl", content=b"{}", headers={"X-Eri-Sig": "x"})
    egress.TRANSPORT = None
    assert r.status_code == 200 and len(fake.seen) == 1 and ctl.status_code == 403
    assert egress.GUARD.usage == {}


def test_unset_mode_defaults_to_off(monkeypatch):
    monkeypatch.delenv("CODE_MCP_GUARD", raising=False)
    assert egress.cfg()["mcp_guard"] == "off"
    monkeypatch.setenv("CODE_MCP_GUARD", "bogus")
    assert egress.cfg()["mcp_guard"] == "off"


# ── runner side ─────────────────────────────────────────────────────────────
class Pol:
    def _is_mcp(self, t):
        return t == "mcp" or t.startswith("eri-brain_")

    def _mcp_server(self, t, a):
        return "eri-brain"

    def _mcp_tool_part(self, t):
        return t[len("eri-brain_"):] if t.startswith("eri-brain_") else None


def test_call_of_normalises_gateway_and_direct_forms():
    p = Pol()
    assert mcp_ctl.call_of(p, "eri-brain_add_memory", {"text": "t"}) == ("eri-brain", "add_memory", {"text": "t"})
    assert mcp_ctl.call_of(p, "mcp", {"tool": "eri-brain_add_memory", "args": '{"text": "t"}'}) == \
        ("eri-brain", "add_memory", '{"text": "t"}')
    assert mcp_guard.args_hash('{"text": "t"}') == mcp_guard.args_hash({"text": "t"})


def test_runner_grant_reaches_the_proxy(env, monkeypatch):
    monkeypatch.setenv("CODE_MCP_GUARD", "enforce")
    monkeypatch.setenv("CODE_MCP_PROOF_KEY", PROOF)
    from code_runner import config
    config.reset()
    s = config.settings()
    assert mcp_ctl.active(s)
    got = []

    def handler(req):
        got.append((req.content, req.headers["x-eri-sig"]))
        return httpx.Response(200, json={"ok": True})
    mcp_ctl.TRANSPORT = httpx.MockTransport(handler)
    async def drive():
        assert await mcp_ctl.grant(s, "s1.m1", Pol(), "eri-brain_add_memory", {"text": "t"})
        assert await mcp_ctl.revoke(s, "s1.m1")
        assert not await mcp_ctl.grant(s, "s1.m1", Pol(), "bash", {"command": "ls"})
    try:
        asyncio.run(drive())
    finally:
        mcp_ctl.TRANSPORT = None
    doc = mcp_guard.open_signed(PROOF, *got[0])
    assert doc["tool"] == "add_memory" and doc["sid"] == "s1.m1"


def test_runner_is_inert_when_off(env, monkeypatch):
    from code_runner import config
    monkeypatch.delenv("CODE_MCP_GUARD", raising=False)
    config.reset()
    assert not mcp_ctl.active(config.settings())
    assert not asyncio.run(mcp_ctl.grant(config.settings(), "s", Pol(), "eri-brain_add_memory", {}))
