# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""SPEC §427: hand-off records on tickets, brain-assist's half. Flag AGENT_HANDOFF_RECORD off = every route 404 and
the other ticket routes untouched. On: the target must be an agent the caller may consult; the assignee reports
only through its own identity; a blocked agent posts a card; the recovery re-runs ONCE with the note, then fails
with the warning and pushes the requester, never a third try; nothing here closes a ticket.
Fictional people only (alice, bob)."""
import asyncio

import httpx
import pytest

from assist.tickets import agent_gateway as gw
from assist.tickets import handoff
from test_agent_gateway import BASE, TID, WS, FakeNotify, _mem0, _token, world  # noqa: F401

AS = "as_01JDDDDDDDDDDDDDDDDDDDDDDD"
SEO = {"id": "a" * 32, "name": "seo-agent", "meta": {"can_consult": True, "callable": True}}
WRITER = {"id": "b" * 32, "name": "writer", "meta": {"callable": True}}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("AGENT_HANDOFF_RECORD", "1")


@pytest.fixture
def roster(monkeypatch):
    """consult.consultable without the agents store: SEO opted in to consult, WRITER is callable."""
    from assist.agents import consult

    def fake_consultable(p, caller=None):
        rows = [SEO, WRITER]
        if caller is not None:
            rows = [a for a in rows if (a.get("meta") or {}).get("callable") and a["id"] != caller["id"]]
        return rows
    monkeypatch.setattr(consult, "consultable", fake_consultable)


def _routes(fake, box, status="queued"):
    import json as _json

    def rec(fn):
        def h(req):
            box["calls"].append((req.method, req.url.path, dict(req.url.params),
                                 _json.loads(req.content) if req.content else None, dict(req.headers)))
            return fn(req)
        return h

    def asg(extra=None):
        return {"id": AS, "ticket": "ACME-1", "ticket_id": TID, "assignee": WRITER["id"], "requester": SEO["id"],
                "mode": "work", "origin": "routine", "status": status, "depth": 1, "root_id": AS,
                "parent_id": None, **(extra or {})}
    fake.routes[f"POST {BASE}/tickets/{TID}/assignments"] = rec(lambda r: httpx.Response(201, json={"assignment": asg()}))
    fake.routes[f"GET {BASE}/tickets/{TID}/assignments"] = rec(lambda r: httpx.Response(
        200, json={"ticket_id": TID, "assignments": [asg()], "tree": [asg()]}))
    fake.routes[f"GET {BASE}/assignments"] = rec(lambda r: httpx.Response(200, json={"assignments": [asg()]}))
    fake.routes[f"GET {BASE}/assignments/{AS}"] = rec(lambda r: httpx.Response(200, json={"assignment": asg()}))
    box["rec"] = rec
    return asg


def test_flag_off_every_handoff_route_is_404(client, fake, world, roster):
    h = _token(fake, "sbmcp_agent", name="seo-agent")
    for method, path, body in (("POST", "/v1/work/agent/tickets/ACME-1/handoff", {"to": "writer"}),
                               ("GET", "/v1/work/agent/tickets/ACME-1/assignments", None),
                               ("GET", "/v1/work/agent/assignments", None),
                               ("GET", f"/v1/work/agent/assignments/{AS}", None),
                               ("POST", f"/v1/work/agent/assignments/{AS}/report", {"status": "running"})):
        r = client.request(method, path, headers=h, **({"json": body} if body else {}))
        assert r.status_code == 404 and r.json()["error"]["code"] == "tickets.handoff_off", path
    assert not [c for c in world["calls"] if "assignments" in c[1]]            # nothing reached eri-brain-api
    # the ordinary ticket tools are exactly as before
    assert client.get("/v1/work/agent/tickets/ACME-1", headers=h).status_code == 200
    assert client.post("/v1/work/agent/tickets/ACME-1/comments", headers=h, json={"body": "ok"}).status_code == 201


def test_handoff_to_a_callable_agent(client, fake, world, on, roster):
    _routes(fake, world)
    h = _token(fake, "sbmcp_agent", name="seo-agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/handoff", headers=h,
                    json={"to": "Writer", "mode": "work", "message": "Review the draft titles",
                          "done_when": "3 titles proposed"})
    assert r.status_code == 201, r.text
    assert r.json()["assignment"]["assignee"] == WRITER["id"] and r.json()["woken"] is False   # no runner registered
    post = [c for c in world["calls"] if c[0] == "POST" and c[1].endswith("/assignments")][0]
    # eri-brain-api sees the caller as its stored agent, the target as the stored agent id
    assert post[2]["via"] == f"eri:{SEO['id']}" and post[3]["to"] == WRITER["id"]
    assert post[3]["done_when"] == "3 titles proposed"
    comment = [c for c in world["calls"] if c[0] == "POST" and c[1].endswith(f"/tickets/{TID}/comments")]
    assert comment and "Review the draft titles" in comment[0][3]["body"]
    # the ticket row was never written
    assert not _mem0(world, "PATCH")


def test_refusals_are_precise(client, fake, world, on, roster):
    _routes(fake, world)
    # a token that is not an agent
    h = _token(fake, "sbmcp_plain", name="claude-code")
    r = client.post("/v1/work/agent/tickets/ACME-1/handoff", headers=h, json={"to": "writer"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "handoff.caller_unknown"
    # a caller that did not opt in to consult
    h2 = _token(fake, "sbmcp_writer", name="writer")
    r = client.post("/v1/work/agent/tickets/ACME-1/handoff", headers=h2, json={"to": "seo-agent"})
    assert r.json()["error"]["code"] == "handoff.cannot_consult"
    # a target that is not callable / not in this space / itself
    h3 = _token(fake, "sbmcp_seo", name="seo-agent")
    for to in ("ghost", "seo-agent"):
        r = client.post("/v1/work/agent/tickets/ACME-1/handoff", headers=h3, json={"to": to})
        assert r.status_code == 403 and r.json()["error"]["code"] == "handoff.not_callable", to
    assert client.post("/v1/work/agent/tickets/ACME-1/handoff", headers=h3, json={}).status_code == 422
    # read-only token
    h4 = _token(fake, "sbmcp_ro", name="seo-agent", capabilities=["tickets.read"])
    assert client.post("/v1/work/agent/tickets/ACME-1/handoff", headers=h4,
                       json={"to": "writer"}).json()["error"]["code"] == "token.capability"
    assert not [c for c in world["calls"] if c[0] == "POST" and c[1].endswith("/assignments")]


def test_reports_go_as_the_stored_agent_and_blocked_posts_a_card(client, fake, world, on, roster, monkeypatch):
    from assist import notify
    n = FakeNotify()
    monkeypatch.setattr(notify, "notify", n)
    asg = _routes(fake, world)
    fake.routes[f"PATCH {BASE}/assignments/{AS}"] = world["rec"](lambda r: httpx.Response(
        200, json={"assignment": asg({"status": "blocked", "outcome": "needs the brand guide"})}))
    h = _token(fake, "sbmcp_writer", name="writer")
    r = client.post(f"/v1/work/agent/assignments/{AS}/report", headers=h,
                    json={"status": "blocked", "outcome": "needs the brand guide"})
    assert r.status_code == 200 and r.json()["assignment"]["status"] == "blocked"
    patch = [c for c in world["calls"] if c[0] == "PATCH" and c[1].endswith(f"/assignments/{AS}")][0]
    assert patch[2]["via"] == f"eri:{WRITER['id']}" and patch[3] == {"status": "blocked", "outcome": "needs the brand guide"}
    # the card: a comment on the ticket and one push to the person
    comment = [c for c in world["calls"] if c[0] == "POST" and c[1].endswith(f"/tickets/{TID}/comments")]
    assert comment and comment[0][3]["body"] == "blocked: needs the brand guide"
    assert [u for u, _p in n.sent] == ["alice"] and "ACME-1" in n.sent[0][1]["title"]
    # the ticket row was never written
    assert not [c for c in world["calls"] if c[0] == "PATCH" and c[1].endswith(f"/tickets/{TID}")]


def test_someone_elses_assignment_is_refused_by_the_record(client, fake, world, on, roster):
    fake.routes[f"PATCH {BASE}/assignments/{AS}"] = lambda r: httpx.Response(
        403, json={"detail": "x"}, headers={"X-Error-Code": "handoff.not_yours"})
    h = _token(fake, "sbmcp_seo", name="seo-agent")
    r = client.post(f"/v1/work/agent/assignments/{AS}/report", headers=h, json={"status": "done", "result": "x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "handoff.not_yours"


def test_no_model_tool_writes_the_record():
    from assist.tools import REGISTRY
    assert [n for n in REGISTRY if "handoff" in n.lower() or "hand_off" in n.lower()] == []


# ── the wake lane and the restart rule ────────────────────────────────────────────────

class Mem:
    """What eri-brain-api would say, minimal: the §427 restart rule on one assignment."""

    def __init__(self):
        self.a = {"id": AS, "space_id": WS, "ticket": "ACME-1", "person": "alice", "assignee": WRITER["id"],
                  "requester": SEO["id"], "mode": "work", "origin": "routine", "status": "running", "restarts": 0}
        self.reports = []

    def routes(self, fake):
        fake.routes["GET mem0/v1/internal/assignments/running"] = lambda r: httpx.Response(
            200, json={"assignments": [self.a] if self.a["status"] == "running" else []})
        fake.routes[f"POST {BASE}/assignments/{AS}/restart"] = self.restart
        fake.routes[f"PATCH {BASE}/assignments/{AS}"] = self.report

    def restart(self, req):
        from brain_core.scopes import assignments as asg
        d = asg.restart_decision(self.a["status"], self.a["restarts"])
        out = {"decision": d, "assignment": dict(self.a)}
        if d == "rerun":
            self.a.update(status="queued", restarts=1)
            out.update(note=asg.RESTART_NOTE, assignment=dict(self.a))
        elif d == "fail":
            self.a.update(status="failed")
            out.update(warning=asg.FAIL_WARNING, assignment=dict(self.a))
        return httpx.Response(200, json=out)

    def report(self, req):
        import json
        body = json.loads(req.content)
        self.reports.append((dict(req.url.params)["via"], body))
        self.a["status"] = body["status"]
        return httpx.Response(200, json={"assignment": dict(self.a)})


def test_restart_reruns_once_with_the_note_then_fails_and_pushes(fake, on, monkeypatch):
    mem = Mem()
    mem.routes(fake)
    notes, pushed = [], []

    async def runner(a, note):
        notes.append(note)
        return "done text"
    handoff.set_runner(runner)

    async def push(person, a, warning):
        pushed.append((person, warning))

    async def go():
        out1 = await handoff.recover(push)                      # first cut: re-run once with the note
        await asyncio.sleep(0.05)
        mem.a.update(status="running")                          # the re-run is cut again by another restart
        out2 = await handoff.recover(push)
        await asyncio.sleep(0.05)
        out3 = await handoff.recover(push)                      # nothing is running: no third try
        return out1, out2, out3
    try:
        out1, out2, out3 = asyncio.run(go())
    finally:
        handoff.set_runner(None)
    assert out1 == {"rerun": 1, "failed": 0, "ignored": 0}
    assert notes == ["check what you already did before repeating any step"]          # ran ONCE, with the note
    assert out2["failed"] == 1 and out2["rerun"] == 0 and mem.a["status"] == "failed"
    assert pushed == [("alice", "interrupted twice by a restart: some steps may have taken effect")]
    assert out3 == {"rerun": 0, "failed": 0, "ignored": 0}
    assert len(notes) == 1
    # the lane reported as the stored agent
    assert all(via == f"eri:{WRITER['id']}" for via, _b in mem.reports)
    assert [b["status"] for _v, b in mem.reports] == ["running", "done"]


def test_recover_does_nothing_with_the_flag_off(fake, monkeypatch):
    monkeypatch.delenv("AGENT_HANDOFF_RECORD", raising=False)
    mem = Mem()
    mem.routes(fake)
    assert asyncio.run(handoff.recover()) == {"rerun": 0, "failed": 0, "ignored": 0}
    assert mem.a["status"] == "running" and not mem.reports


def test_a_run_that_raises_is_a_failed_result_and_no_runner_means_waiting(fake, on):
    mem = Mem()
    mem.routes(fake)

    async def boom(a, note):
        raise RuntimeError("x")
    a = {**mem.a, "status": "queued"}
    assert asyncio.run(handoff.run_assignment(a, "alice")) == "no_runner" and not mem.reports
    handoff.set_runner(boom)
    try:
        assert asyncio.run(handoff.run_assignment(a, "alice")) == "failed"
    finally:
        handoff.set_runner(None)
    assert [b["status"] for _v, b in mem.reports] == ["running", "failed"]


def test_texts_match_the_shared_model():
    from brain_core.scopes import assignments as asg
    assert (handoff.RESTART_NOTE, handoff.FAIL_WARNING) == (asg.RESTART_NOTE, asg.FAIL_WARNING)
