# SPDX-License-Identifier: AGPL-3.0-only
"""Project routines (SPEC §106.2): recurring work on the existing scheduler.

* CRUD from the project page, permissions (owner, a member without ticket edit);
* a run creates the ticket from the template AS the member, once per run;
* with an agent, the agent works on the ticket and its answer is ERI's comment,
  its tokens go to the project's budget (§106.3);
* the budget's hard stop skips the run; routines stay out of /v1/schedules;
* each run is in the project's activity (§105.2).
Fictional people: alice (owner), bob (member)."""
import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

import spaces_golden as g
from assist import notify, spaces, work_budget
from assist.schedules import runner, store

TZ = "Europe/Paris"
WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "w-7k2m9q4z"
AG = "w-7k2m9q4z-agents"
PID = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
TID = "tk_01JBBBBBBBBBBBBBBBBBBBBBBB"
GID = "tg_01JCCCCCCCCCCCCCCCCCCCCCCC"
BASE = f"mem0/v1/internal/spaces/{WS}"
H = {"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}
HB = {"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS}
URL = f"/v1/app/spaces/{WS}/projects/{PID}/routines"
DAILY = {"kind": "daily", "time": "09:00"}


def at(*a) -> float:
    return datetime(*a, tzinfo=ZoneInfo(TZ)).timestamp()


def _ctx(user):
    if user not in ("alice", "bob"):
        return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner" if user == "alice" else "member", "project_scope": "all",
        "projects": [], "readable": [SC, AG], "writable": [SC, AG], "code": user == "alice",
        "code_project_ids": [PID] if user == "alice" else [],
        "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                  "instructions": "", "status": "active"}})


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, **kw):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    g.setup_world(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("SCHEDULES_STORE", str(tmp_path / "schedules.sqlite"))
    monkeypatch.setenv("SCHEDULES_TZ", TZ)
    monkeypatch.setenv("WORK_BUDGET_STORE", str(tmp_path / "work_budget.sqlite"))
    monkeypatch.setenv("WORK_STATUS_STORE", str(tmp_path / "work_status.sqlite"))
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    runner.register_agent_resolver(None)
    spaces.reset_cache()
    box = {"tickets": [], "comments": [], "notify": fn}

    def ok(payload):
        return lambda req: httpx.Response(200, json=payload)

    def goals(req):
        return httpx.Response(200, json={"project_id": PID, "goals": [], "max_goals": 5,
                                         "can_edit": req.url.params.get("as_user") == "alice"})

    def create_ticket(req):
        body = json.loads(req.content)
        box["tickets"].append({"body": body, "via": req.url.params.get("via"),
                               "as_user": req.url.params.get("as_user"),
                               "key": req.headers.get("idempotency-key")})
        return httpx.Response(201, json={"id": TID, "key": "ACME-7", "title": body["title"],
                                         "body": body.get("body", ""),
                                         "goal": {"id": GID, "title": "Beta pubblica",
                                                  "description": "Aprire la beta a dicembre"}})

    def comment(req):
        box["comments"].append({"body": json.loads(req.content), "via": req.url.params.get("via")})
        return httpx.Response(201, json={"id": "tc_1"})

    fake.routes[f"GET {BASE}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    fake.routes[f"GET {BASE}/projects"] = ok({"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "links": [], "has_repo": False}]})
    fake.routes[f"GET {BASE}/projects/{PID}/goals"] = goals
    fake.routes[f"POST {BASE}/projects/{PID}/tickets"] = create_ticket
    fake.routes[f"POST {BASE}/tickets/{TID}/comments"] = comment
    fake.routes[f"GET {BASE}/tickets/feed"] = ok({"events": []})
    fake.routes[f"GET {BASE}/tickets"] = ok({"tickets": [], "next_cursor": None})
    yield box
    runner.register_agent_resolver(None)


def _create(client, **template):
    tpl = {"title": "Revisione settimanale", "body": "Controlla i ticket aperti.", "labels": ["routine"],
           "goal_id": GID, **template}
    r = client.post(URL, headers=H, json={"name": "Revisione", "schedule": DAILY, "template": tpl})
    assert r.status_code == 201, r.text
    return r.json()


def _run(routine_id, t):
    store.update(routine_id, {"next_run": t}, touch=False)
    assert len(runner.tick(t)) == 1
    asyncio.run(runner.run_pending(t))
    return store.runs_for(routine_id, 5)[0]


def test_crud_and_pause(client, world):
    r = _create(client)
    assert r["template"]["goal_id"] == GID and r["enabled"] and r["next_run"] and r["run_as"] == "alice"
    lst = client.get(URL, headers=H).json()
    assert lst["can_edit"] and [x["id"] for x in lst["routines"]] == [r["id"]]
    p = client.patch(f"{URL}/{r['id']}", headers=H, json={"enabled": False}).json()
    assert p["enabled"] is False and p["next_run"] is None
    assert client.delete(f"{URL}/{r['id']}", headers=H).json()["status"] == "deleted"
    assert client.get(URL, headers=H).json()["routines"] == []


def test_member_without_ticket_edit_cannot_write(client, world):
    r = _create(client)
    lst = client.get(URL, headers=HB)
    assert lst.status_code == 200 and lst.json()["can_edit"] is False
    assert client.post(URL, headers=HB, json={"name": "x", "schedule": DAILY,
                                              "template": {"title": "x"}}).status_code == 403
    assert client.patch(f"{URL}/{r['id']}", headers=HB, json={"enabled": False}).status_code == 403
    assert client.post(f"{URL}/{r['id']}/run", headers=HB).status_code == 403
    assert client.delete(f"{URL}/{r['id']}", headers=HB).status_code == 403


def test_run_creates_the_ticket_once_as_the_member(client, world):
    r = _create(client, assignee="bob")
    run = _run(r["id"], at(2026, 10, 28, 9, 0))
    assert run["status"] == "ok" and run["result"] == "ACME-7"
    [t] = world["tickets"]
    assert t["as_user"] == "alice" and t["via"] == "eri:routine" and t["key"] == f"routine-{run['id']}"
    assert t["body"] == {"title": "Revisione settimanale", "body": "Controlla i ticket aperti.",
                         "labels": ["routine"], "goal_id": GID, "assignee": "bob"}
    assert world["comments"] == []                          # no agent: nobody comments
    assert client.get(URL, headers=H).json()["routines"][0]["last_ticket"] == "ACME-7"


def test_agent_works_on_the_ticket_and_its_tokens_are_counted(client, fake, world):
    r = _create(client, agent_id="eri")
    fake.llm_reply("Tre ticket aperti, nessuno bloccato.")
    run = _run(r["id"], at(2026, 10, 28, 9, 0))
    assert run["status"] == "ok" and run["error"] is None
    assert world["tickets"][0]["body"]["assignee"] == "agent:eri"
    task = fake.llm_requests[-1]["messages"][1]["content"]
    assert "ACME-7" in task and "Beta pubblica" in task and "Aprire la beta" in task   # the why
    [c] = world["comments"]
    assert c["body"] == {"body": "Tre ticket aperti, nessuno bloccato.", "as_eri": True}
    assert c["via"] == "eri:routine"
    v = work_budget.summary(WS, PID)
    assert v["usage"]["runs"] == 1 and "routine" in v["by_source"]


def test_hard_stop_skips_the_run(client, world):
    r = _create(client)
    assert client.put(f"/v1/app/spaces/{WS}/projects/{PID}/budget", headers=H,
                      json={"monthly_tokens": 100, "hard_stop": True}).status_code == 200
    work_budget.record(WS, PID, "code", "s1", "local-model", 90, 20)
    run = _run(r["id"], at(2026, 10, 28, 9, 0))
    assert run["status"] == "skipped" and world["tickets"] == []
    assert world["notify"].sent and world["notify"].sent[-1]["user_id"] == "alice"
    # the owner lifts it for the month: the next run creates its ticket
    client.post(f"/v1/app/spaces/{WS}/projects/{PID}/budget/override", headers=H)
    assert _run(r["id"], at(2026, 10, 29, 9, 0))["status"] == "ok" and len(world["tickets"]) == 1


def test_routines_stay_out_of_the_schedules_list(client, world):
    _create(client)
    r = client.get("/v1/schedules", headers=H)
    assert r.status_code == 200 and r.json().get("schedules", []) == []


def test_runs_are_in_the_activity(client, world):
    r = _create(client)
    _run(r["id"], at(2026, 10, 28, 9, 0))
    a = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/activity", headers=H).json()
    [it] = [x for x in a["items"] if x["kind"] == "routine_run"]
    assert it["ref"] == "ACME-7" and it["actor_kind"] == "agent" and it["for"] == "alice"
    assert "routines" not in a["errors"]
