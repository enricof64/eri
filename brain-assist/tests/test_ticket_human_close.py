# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §423: human-only completion. With AGENT_PROPOSED_DONE on, an agent token that asks for done/cancelled
never closes anything (not with policy `allow`, not with `approve`): the ticket goes to review as «proposed done»,
a comment says so and the person gets one push. Flag off = today's behaviour (approval card / allow).
Fictional people only (alice, bob)."""
import httpx
import pytest

from assist.tickets import agent_gateway as gw
from test_agent_gateway import BASE, PID, TID, WS, FakeNotify, _mem0, _token, world  # noqa: F401


def _patches(box):
    return [c[3] for c in _mem0(box, "PATCH")]


def _closed(box):
    return [b for b in _patches(box) if (b or {}).get("status") == "done"]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("AGENT_PROPOSED_DONE", "1")


def test_flag_off_is_todays_behaviour(client, fake, world):
    h = _token(fake, "sbmcp_agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "done"})
    assert r.status_code == 200 and r.json()["status"] == "approval_pending"
    gw.set_policy(WS, gw.validate_policy({"close": "allow"}), "alice")
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "done"})
    assert r.status_code == 200 and _closed(world)                          # `allow` still closes


@pytest.mark.parametrize("policy", ["approve", "allow", "deny"])
def test_agent_token_cannot_close_whatever_the_policy(client, fake, world, on, policy):
    gw.set_policy(WS, gw.validate_policy({"close": policy}), "alice")
    h = _token(fake, "sbmcp_agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h,
                    json={"status": "done", "note": "all checks pass"})
    assert r.status_code == 202, r.text
    d = r.json()
    assert d["state"] == "proposed_done" and d["ticket"] == "ACME-1"
    assert not _closed(world)
    # no `review` status in this workflow: first `started` one plus the label
    assert d["moved_to"] == "In corso"
    assert _patches(world)[-1] == {"version": 3, "status": "in_progress", "labels": ["proposed-done"]}
    comment = [c for c in world["calls"] if c[0] == "POST" and c[1].endswith(f"/tickets/{TID}/comments")]
    assert comment and comment[0][3] == {"body": "proposed done: all checks pass"}


def test_cancelled_is_covered_too(client, fake, world, on):
    h = _token(fake, "sbmcp_agent")
    fake.routes[f"GET {BASE}/projects/{PID}/workflow"] = lambda r: httpx.Response(200, json={"statuses": [
        {"id": "todo", "name": "Da fare", "category": "unstarted"},
        {"id": "rev", "name": "In review", "category": "review"},
        {"id": "done", "name": "Fatto", "category": "done"},
        {"id": "nope", "name": "Annullato", "category": "cancelled"}]})
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "annullato"})
    assert r.status_code == 202 and r.json()["moved_to"] == "In review"
    assert _patches(world)[-1] == {"version": 3, "status": "rev"}          # a review status: no label
    assert not [b for b in _patches(world) if b.get("status") in ("done", "nope")]


def test_the_write_path_itself_refuses_a_close(client, fake, world, on):
    """Belt and braces: even a future caller of `_write` with the `close` op cannot reach a final state."""
    import asyncio
    gw.set_policy(WS, gw.validate_policy({"close": "allow"}), "alice")
    agent = gw.Agent(person="alice", space_id=WS, token_name="claude-code")
    with pytest.raises(Exception) as e:
        asyncio.run(gw._write(agent, ["close"], "PATCH", "x", json_body={}, summary="s", target="t"))
    assert getattr(e.value, "code", "") == "agent.close_human_only"
    assert not _closed(world)


def test_second_proposal_changes_nothing(client, fake, world, on):
    h = _token(fake, "sbmcp_agent")
    fake.routes[f"GET {BASE}/tickets/ACME-1"] = lambda r: httpx.Response(200, json={
        "id": TID, "key": "ACME-1", "project_id": PID, "version": 4, "reporter": "bob", "assignee": None,
        "status": "in_progress", "status_category": "started", "labels": ["proposed-done"], "title": "x"})
    n = len(world["calls"])
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "done"})
    assert r.status_code == 202 and r.json()["state"] == "proposed_done"
    assert not [c for c in world["calls"][n:] if c[0] in ("PATCH", "POST")]


def test_the_person_is_pushed_once(client, fake, world, on, monkeypatch):
    from assist import notify
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    h = _token(fake, "sbmcp_agent", name="weekly-bot")
    client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "done"})
    assert [u for u, _p in fn.sent] == ["bob"]                               # the reporter
    assert "ACME-1" in fn.sent[0][1]["title"] and "weekly-bot" in fn.sent[0][1]["body"]


def test_other_transitions_and_humans_are_untouched(client, fake, world, on):
    h = _token(fake, "sbmcp_agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "in_progress"})
    assert r.status_code == 200 and _patches(world)[-1] == {"status": "in_progress", "version": 3}
    # a human principal never goes through the agent gateway: a personal token is refused here
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers={"Authorization": "Bearer sbmcp_alice"},
                    json={"status": "done"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "agent.space_token_required"
    assert not _closed(world)


def test_no_model_tool_can_close_or_decide():
    from assist.tools import REGISTRY
    bad = [n for n in REGISTRY if any(w in n.lower() for w in ("proposed_done", "close_ticket", "approve_proposal"))]
    assert bad == []


def test_a_former_member_is_not_pushed_and_the_space_always_goes(client, fake, world, on, monkeypatch):
    from assist import notify
    fn = FakeNotify()
    seen = []

    async def spy(user_id, payload, channel=None, **kw):
        seen.append((user_id, kw.get("space")))
        return await fn(user_id, payload, channel, **kw)
    monkeypatch.setattr(notify, "notify", spy)
    fake.routes[f"GET {BASE}/tickets/ACME-1"] = lambda r: httpx.Response(200, json={
        "id": TID, "key": "ACME-1", "project_id": PID, "version": 3, "reporter": "bob", "assignee": "ghost",
        "status": "todo", "status_category": "unstarted", "title": "x"})
    h = _token(fake, "sbmcp_agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "done"})
    assert r.status_code == 202
    assert [u for u, _s in seen] == ["bob"] and seen[0][1] and seen[0][1]["id"] == WS     # `ghost` is skipped


def test_a_read_only_token_proposes_nothing(client, fake, world, on):
    h = _token(fake, "sbmcp_ro", capabilities=["tickets.read"])
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "done"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "token.capability"
