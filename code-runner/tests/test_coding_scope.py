# SPDX-License-Identifier: MPL-2.0
"""The Coding MCP is scoped to the session's own project at the egress proxy. Invented data."""
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import coding_scope, config, egress, tokens
from code_runner.session_run import RunMixin
from conftest import EGRESS_KEY


def call(tool, **args):
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}


def chk(doc, scope):
    return coding_scope.check(json.dumps(doc).encode(), scope)


def test_repo_tools_need_an_in_scope_repo():
    assert chk(call("query_graph", repo="garden-app", question="q"), ["garden-app"]) == (None, "")
    assert chk(call("query_graph", repo="other-app", question="q"), ["garden-app"])[1]
    assert chk(call("get_project_doc", repo=None), ["garden-app"])[1]
    assert chk(call("save_project_doc", markdown="x"), ["garden-app"])[1]


def test_project_tools_are_filled_in_or_refused():
    new, why = chk(call("recall_coding_sessions"), ["garden-app"])
    assert why == "" and json.loads(new)["params"]["arguments"]["project"] == "garden-app"
    new, why = chk(call("search_coding_sessions", query="q", project=""), ["garden-app"])
    assert json.loads(new)["params"]["arguments"]["project"] == "garden-app"
    assert chk(call("search_coding_sessions", query="q", project="other-app"), ["garden-app"])[1]
    assert chk(call("recall_coding_sessions"), ["a", "b"])[1]           # ambiguous: refuse, do not guess
    assert chk(call("log_coding_session", project="other-app", summary="s"), ["garden-app"])[1]
    assert chk(call("list_tickets", project="other-app"), ["garden-app"])[1]


def test_spanning_tool_and_no_scope():
    assert chk(call("list_repos"), ["garden-app"])[1]
    assert chk(call("query_graph", repo="garden-app", question="q"), None)[1]      # no claim = nothing allowed
    assert chk(call("query_graph", repo="x", question="q"), [])[1]


def test_wildcard_is_unrestricted_and_other_tools_untouched():
    assert chk(call("list_repos"), ["*"]) == (None, "")
    assert chk(call("get_ticket", key="ACME-1"), ["garden-app"]) == (None, "")
    assert chk({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, ["garden-app"]) == (None, "")


def test_batch_cannot_hide_a_call():
    batch = [call("query_graph", repo="garden-app", question="q"), call("query_graph", repo="other-app", question="q")]
    assert chk(batch, ["garden-app"])[1]


@pytest.fixture
def cl(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_MCP_CODING_URL", "http://c.invalid/mcp")
    monkeypatch.setattr(egress, "read_secret", lambda p: "bearer" if p == "f" else "")
    monkeypatch.setenv("CODE_MCP_TOKEN_FILE", "f")
    seen = []

    def up(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": 1})
    egress.TRANSPORT = httpx.MockTransport(up)
    with TestClient(egress.app) as c:
        yield c, seen
    egress.TRANSPORT = None


def h(scope):
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, "s1", [], 60, mcp=True, scope=scope)}


def test_proxy_modes(cl, monkeypatch):
    c, seen = cl
    bad = call("search_coding_sessions", query="q", project="other-app")
    assert c.post("/mcp/eri-coding", headers=h(["garden-app"]), json=bad).status_code == 200      # off: as before
    monkeypatch.setenv("CODE_EGRESS_CODING_SCOPE", "audit")
    assert c.post("/mcp/eri-coding", headers=h(["garden-app"]), json=bad).status_code == 200
    monkeypatch.setenv("CODE_EGRESS_CODING_SCOPE", "enforce")
    n = len(seen)
    r = c.post("/mcp/eri-coding", headers=h(["garden-app"]), json=bad)
    assert r.status_code == 403 and r.json()["error"]["code"] == "egress.mcp_scope" and len(seen) == n
    r = c.post("/mcp/eri-coding", headers=h(["garden-app"]), json=call("recall_coding_sessions"))
    assert r.status_code == 200 and seen[-1]["params"]["arguments"]["project"] == "garden-app"
    assert c.post("/mcp/eri-coding", headers=h(["*"]), json=bad).status_code == 200


class Fake(RunMixin):
    def __init__(self, s, host):
        self.s, self.host = s, host

    def host_always(self, sess):
        return self.host

    @staticmethod
    def project_of(sess):
        return sess.p


def test_runner_claim():
    on = config.Settings(coding_scope=True)
    assert Fake(on, False)._coding_scope(SimpleNamespace(p="garden-app"), False) == ["garden-app"]
    assert Fake(on, True)._coding_scope(SimpleNamespace(p="server"), False) == ["*"]
    assert Fake(on, True)._coding_scope(SimpleNamespace(p="server"), True) == ["server"]    # a board child is never wide
    assert Fake(on, False)._coding_scope(SimpleNamespace(p=""), False) == []
    assert Fake(config.Settings(), False)._coding_scope(SimpleNamespace(p="x"), False) is None


def test_ledger_tools_stay_inside_the_sessions_project():
    new, why = chk(call("ledger_preflight", subject="file:a.py"), ["garden-app"])
    assert why == "" and json.loads(new)["params"]["arguments"]["project"] == "garden-app"
    for tool in ("ledger_preflight", "ledger_record", "ledger_search", "ledger_feedback", "ledger_claim", "ledger_release",
                 "ledger_claims"):
        assert chk(call(tool, project="other-app"), ["garden-app"])[1], tool
