# SPDX-License-Identifier: MPL-2.0
"""The agents' door to work tickets (SPEC §66, design work-phase2 §8.2–§8.3).

* only MCP tokens bound to a work space; the token's person acts, as
  themselves, with `via=mcp:<token>`; a project-bound token stays in its
  project; capabilities are honoured;
* the space's policy: allow → done now; approve → an approval of kind
  `tickets` for the token's person with the operation frozen (run by the
  executor only while they are still a member; a ticket changed meanwhile
  fails); deny → 403; a burst of writes asks for approval;
* the policy is read by members and written by owners/admins only.
Fictional people only (alice, bob)."""
import asyncio
import hashlib
import json

import httpx
import pytest

from assist import approvals, notify, spaces
from assist.tickets import agent_gateway as gw

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
PID = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
PID2 = "pr_01JBBBBBBBBBBBBBBBBBBBBBBB"
TID = "tk_01JCCCCCCCCCCCCCCCCCCCCCCC"
BASE = f"mem0/v1/internal/spaces/{WS}"


def _ctx(user, role="owner"):
    if user not in ("alice", "bob"):
        return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner" if user == "alice" else "member", "project_scope": "all",
        "projects": [], "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG,
                                  "name": "Lavoro", "instructions": "", "status": "active"},
        "readable": [SC, AG], "writable": [SC, AG]})


def _token(fake, tok, **extra):
    h = hashlib.sha256(tok.encode()).hexdigest()
    fake.tokens[h] = {"valid": True, "name": extra.pop("name", "claude-code"),
                      "user_scope": f"{SC}+{AG}", "allowed_scopes": [SC, AG], "space_id": WS,
                      "created_by": "alice", **extra}
    return {"Authorization": f"Bearer {tok}"}


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, **kw):
        self.sent.append((user_id, payload))
        return notify.DeliveryResult(user_id=user_id, category="approval", requested="push",
                                     delivered=True, notification_id="n1")


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("AGENT_POLICY_STORE", str(tmp_path / "agent_policy.sqlite"))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setattr(notify, "notify", FakeNotify())
    spaces.reset_cache()
    gw.reset_cache()
    box = {"calls": [], "version": 3, "patch": 200}
    ticket = {"id": TID, "key": "ACME-1", "project_id": PID, "version": 3, "reporter": "bob",
              "assignee": None, "status": "todo", "status_category": "unstarted", "title": "Login lento"}

    def rec(req):
        box["calls"].append((req.method, req.url.path, dict(req.url.params),
                             json.loads(req.content) if req.content else None, dict(req.headers)))

    def ok(payload, status=200):
        def h(req):
            rec(req)
            return httpx.Response(status, json=payload(req) if callable(payload) else payload)
        return h

    def patch(req):
        rec(req)
        if box["patch"] == 409:
            return httpx.Response(409, json={"detail": {"message": "x"}},
                                  headers={"X-Error-Code": "tickets.conflict"})
        return httpx.Response(200, json={**ticket, **json.loads(req.content), "key": "ACME-1"})

    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    fake.routes[f"GET {BASE}/projects"] = ok({"projects": [
        {"id": PID, "key": "ACME", "slug": "acme", "name": "Acme Care", "status": "active"},
        {"id": PID2, "key": "BETA", "slug": "beta", "name": "Beta", "status": "active"}]})
    fake.routes[f"GET {BASE}/tickets"] = ok({"tickets": [ticket], "next_cursor": None})
    fake.routes[f"GET {BASE}/tickets/ACME-1"] = ok(ticket)
    fake.routes[f"GET {BASE}/projects/{PID}/workflow"] = ok({"statuses": [
        {"id": "todo", "name": "Da fare", "category": "unstarted"},
        {"id": "in_progress", "name": "In corso", "category": "started"},
        {"id": "done", "name": "Fatto", "category": "done"}]})
    fake.routes[f"PATCH {BASE}/tickets/{TID}"] = patch
    fake.routes[f"POST {BASE}/tickets/{TID}/comments"] = ok({"id": "tc_1"}, 201)
    fake.routes[f"POST {BASE}/projects/{PID}/tickets"] = ok(lambda r: {**ticket, "key": "ACME-2"}, 201)
    fake.routes[f"POST {BASE}/tickets/{TID}/links"] = ok({"links": []}, 201)
    return box


def _mem0(box, method):
    return [c for c in box["calls"] if c[0] == method]


def test_only_space_tokens(client, fake, world):
    r = client.get("/v1/work/agent/context", headers={"Authorization": "Bearer sbmcp_alice"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "agent.space_token_required"
    assert client.get("/v1/work/agent/context").status_code == 401
    h = _token(fake, "sbmcp_agent")
    d = client.get("/v1/work/agent/context", headers=h).json()
    assert d["person"] == "alice" and d["space_id"] == WS and len(d["projects"]) == 2
    assert d["policy"] == gw.DEFAULT_POLICY


def test_reads_and_allowed_writes_as_the_person(client, fake, world):
    h = _token(fake, "sbmcp_agent")
    assert client.get("/v1/work/agent/tickets?assignee=me", headers=h).status_code == 200
    assert client.get("/v1/work/agent/tickets/ACME-1", headers=h).json()["key"] == "ACME-1"
    r = client.post("/v1/work/agent/tickets/ACME-1/comments", headers=h, json={"body": "Visto."})
    assert r.status_code == 201
    r = client.post("/v1/work/agent/tickets/ACME-1/claim", headers=h)
    assert r.status_code == 200
    claim = _mem0(world, "PATCH")[-1][3]
    assert claim == {"assignee": "alice", "version": 3, "status": "in_progress"}
    r = client.post("/v1/work/agent/tickets/ACME-1/links", headers=h,
                    json={"kind": "pr", "ref": "https://github.com/acme/care/pull/7"})
    assert r.status_code == 201
    for _m, path, params, _b, _h in world["calls"]:
        if "/context" not in path:
            assert params["as_user"] == "alice" and params["via"] == "mcp:claude-code", path
    lst = [c for c in world["calls"] if c[1].endswith("/tickets") and c[0] == "GET"][0]
    assert lst[2]["assignee"] == "alice"
    assert client.post("/v1/work/agent/tickets/ACME-1/links", headers=h,
                       json={"kind": "conversation", "ref": "c1"}).status_code == 422


def test_close_and_edit_others_need_approval(client, fake, world):
    h = _token(fake, "sbmcp_agent")
    n = len(_mem0(world, "PATCH"))
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "fatto"})
    assert r.status_code == 200 and r.json()["status"] == "approval_pending"
    aid = r.json()["approval_id"]
    row = approvals.get(aid)
    assert row["kind"] == "tickets" and row["requested_by"] == "alice" and row["space_id"] == WS
    frozen = json.loads(row["payload"])
    assert frozen["json"] == {"status": "done", "version": 3} and frozen["method"] == "PATCH"
    assert len(_mem0(world, "PATCH")) == n                     # nothing written yet
    # bob reported ACME-1: alice's agent editing it is «edit_others»
    r = client.patch("/v1/work/agent/tickets/ACME-1", headers=h, json={"title": "Login molto lento"})
    assert r.json()["status"] == "approval_pending"
    # the approval's status, for the agent
    d = client.get(f"/v1/work/agent/approvals/{aid}", headers=h).json()
    assert d["status"] == "pending" and d["operation"] == "close"
    other = _token(fake, "sbmcp_other", created_by="bob", name="bob-agent")
    assert client.get(f"/v1/work/agent/approvals/{aid}", headers=other).status_code == 404


def test_the_executor_runs_the_frozen_operation(client, fake, world):
    h = _token(fake, "sbmcp_agent")
    aid = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h,
                      json={"status": "done"}).json()["approval_id"]
    row = approvals.get(aid)
    ok, title, body = asyncio.run(gw.execute_approved(row))
    assert ok and _mem0(world, "PATCH")[-1][3] == {"status": "done", "version": 3}
    world["patch"] = 409
    ok, _t, body = asyncio.run(gw.execute_approved(row))
    assert not ok and "cambiato" in body
    world["patch"] = 200
    spaces.reset_cache()
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx("nobody")
    ok, _t, body = asyncio.run(gw.execute_approved(row))
    assert not ok and body == "space.member_gone"


def test_policy_deny_and_burst(client, fake, world):
    gw.set_policy(WS, gw.validate_policy({"comment": "deny", "max_writes_10m": 2}), "alice")
    h = _token(fake, "sbmcp_agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/comments", headers=h, json={"body": "x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "agent.denied"
    for _ in range(2):
        assert client.post("/v1/work/agent/tickets/ACME-1/links", headers=h,
                           json={"kind": "url", "ref": "https://x.example"}).status_code == 201
    r = client.post("/v1/work/agent/tickets/ACME-1/links", headers=h,
                    json={"kind": "url", "ref": "https://y.example"})
    assert r.json()["status"] == "approval_pending"                 # the third in ten minutes


def test_project_binding_and_capabilities(client, fake, world):
    h = _token(fake, "sbmcp_proj", project_id=PID2, capabilities=["tickets.read"])
    assert client.get("/v1/work/agent/tickets/ACME-1", headers=h).status_code == 404   # ACME is PID
    lst = client.get(f"/v1/work/agent/tickets?project={PID}", headers=h)
    assert lst.status_code == 404
    ctx = client.get("/v1/work/agent/context", headers=h).json()
    assert [p["id"] for p in ctx["projects"]] == [PID2] and ctx["capabilities"] == ["tickets.read"]
    h2 = _token(fake, "sbmcp_ro", capabilities=["tickets.read"])
    r = client.post("/v1/work/agent/tickets/ACME-1/comments", headers=h2, json={"body": "x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "token.capability"


def test_policy_routes(client, fake, world):
    url = f"/v1/app/spaces/{WS}/agent-policy"
    ha = {"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}
    hb = {"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS}
    assert client.get(url, headers=hb).json()["can_edit"] is False
    r = client.put(url, headers=hb, json={"policy": {"close": "allow"}})
    assert r.status_code == 403
    r = client.put(url, headers=ha, json={"policy": {"close": "allow", "read": "approve"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "agent.bad_policy"
    r = client.put(url, headers=ha, json={"policy": {"close": "allow"}})
    assert r.status_code == 200 and r.json()["policy"]["close"] == "allow"
    assert gw.get_policy(WS)["close"] == "allow"
    assert client.get(url, headers={"Authorization": "Bearer sbmcp_alice"}).status_code == 404


def test_decide():
    p = dict(gw.DEFAULT_POLICY)
    assert gw.decide(p, ["create"], False) == "allow"
    assert gw.decide(p, ["create", "assign_others"], False) == "approve"
    assert gw.decide(p, ["create"], True) == "approve"
    assert gw.decide({**p, "create": "deny"}, ["create"], True) == "deny"


def test_a_quarantined_ticket_is_a_stub_and_cannot_be_claimed_or_written(client, fake, world):
    """eri-brain-api answers a quarantined external ticket with a stub (0043) and refuses every write:
    the gateway passes the stub through and the agent can neither read nor work on the ticket."""
    h = _token(fake, "sbmcp_agent")
    msg = "quarantined external ticket, approve it in the dashboard"
    stub = {"quarantined": True, "ref": "ACME-1", "message": msg}
    fake.routes[f"GET {BASE}/tickets/ACME-1"] = lambda r: httpx.Response(200, json=stub)
    refuse = lambda r: httpx.Response(403, json={"detail": msg}, headers={"X-Error-Code": "tickets.quarantined"})  # noqa: E731
    fake.routes[f"PATCH {BASE}/tickets/{TID}"] = refuse
    got = client.get("/v1/work/agent/tickets/ACME-1", headers=h)
    assert got.status_code == 200 and got.json() == {"quarantined": True, "key": "ACME-1", "message": msg}
    assert "title" not in got.json() and "body" not in got.json()
    r = client.post("/v1/work/agent/tickets/ACME-1/claim", headers=h)
    assert r.status_code == 403 and r.json()["error"]["code"] == "tickets.quarantined"
    r = client.post("/v1/work/agent/tickets/ACME-1/comments", headers=h, json={"body": "Visto."})
    assert r.status_code == 403 and r.json()["error"]["code"] == "tickets.quarantined"
    assert [c for c in world["calls"] if c[0] in ("PATCH", "POST") and "/tickets/" in c[1]] == []
