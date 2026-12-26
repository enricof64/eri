# SPDX-License-Identifier: MPL-2.0
"""A sandbox session gets the Coding MCP only; the Brain MCP (personal data) is not written to its config and the
egress proxy refuses it without the `brain` claim. Invented data."""
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import config, egress, engine_config, tokens
from code_runner.session_run import RunMixin
from conftest import EGRESS_KEY

URLS = dict(mcp_brain_url="http://b.invalid/mcp", mcp_coding_url="http://c.invalid/mcp")


def test_config_without_brain_has_only_the_coding_mcp():
    s = config.Settings(**URLS)
    m = engine_config._mcp_config(s, "http://code-egress:8080/v1", "tok", brain=False)
    assert "eri-brain" not in m["mcpServers"] and "eri-coding" in m["mcpServers"]
    assert "eri-brain" not in json.dumps(m)
    assert "eri-brain" in engine_config._mcp_config(s, "http://code-egress:8080/v1", "tok")["mcpServers"]  # default as before


class Fake(RunMixin):
    def __init__(self, s, host=False):
        self.s = s
        self.host = host

    def host_always(self, sess):
        return self.host


@pytest.mark.parametrize("flag,host,kid,want", [
    (True, False, False, True),      # default: as today
    (False, False, False, False),    # flag off: a project session has no Brain MCP
    (False, True, False, True),      # a host-project session keeps it
    (False, True, True, False),      # never a board child
    (True, False, True, False),
])
def test_sandbox_brain_rule(flag, host, kid, want):
    s = config.Settings(brain_mcp_in_sandbox=flag, **URLS)
    assert Fake(s, host)._sandbox_brain(SimpleNamespace(), kid) is want


def test_no_brain_url_no_brain():
    assert Fake(config.Settings(mcp_coding_url="http://c.invalid/mcp"))._sandbox_brain(SimpleNamespace(), False) is False


def test_flag_default_is_on(monkeypatch):
    monkeypatch.delenv("CODE_BRAIN_MCP_IN_SANDBOX", raising=False)
    config.reset()
    assert config.settings().brain_mcp_in_sandbox is True
    monkeypatch.setenv("CODE_BRAIN_MCP_IN_SANDBOX", "0")
    config.reset()
    assert config.settings().brain_mcp_in_sandbox is False
    config.reset()


@pytest.fixture
def cl(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_MCP_BRAIN_URL", "http://b.invalid/mcp")
    monkeypatch.setenv("CODE_MCP_CODING_URL", "http://c.invalid/mcp")
    monkeypatch.setattr(egress, "read_secret", lambda p: "bearer" if p == "f" else "")
    monkeypatch.setenv("CODE_MCP_TOKEN_FILE", "f")
    hits = []

    def up(req):
        hits.append(str(req.url))
        return httpx.Response(200, json={"ok": 1})
    egress.TRANSPORT = httpx.MockTransport(up)
    with TestClient(egress.app) as c:
        yield c, hits
    egress.TRANSPORT = None


def h(**kw):
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, "s1", [], 60, mcp=True, **kw)}


def test_proxy_default_unchanged(cl):
    c, hits = cl
    assert c.post("/mcp/eri-brain", headers=h(), json={}).status_code == 200


def test_proxy_requires_the_brain_claim_when_asked(cl, monkeypatch):
    c, hits = cl
    monkeypatch.setenv("CODE_EGRESS_BRAIN_REQUIRES_CLAIM", "1")
    r = c.post("/mcp/eri-brain", headers=h(), json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "egress.mcp_brain" and not hits
    assert c.post("/mcp/eri-coding", headers=h(), json={}).status_code == 200      # the coding MCP is unaffected
    assert c.post("/mcp/eri-brain", headers=h(brain=True), json={}).status_code == 200
    assert c.post("/mcp/eri-brain/x", headers=h(), json={}).status_code == 403
