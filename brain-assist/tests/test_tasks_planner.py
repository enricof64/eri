# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §44: «Piano di oggi» (`POST /v1/tasks/plan`) and «Spezza in passi»
(`POST /v1/tasks/breakdown`), on the fake Nextcloud of test_tasks_caldav.

Fictional users: `alice` and `bob` (each with their own Nextcloud account),
`carol` (nothing linked). No network: the model and the calendar are mocked.
"""
import json
from datetime import datetime, timedelta

import httpx
import pytest

from conftest import bearer
from fake_caldav import FakeCalDav

A, B, C = (bearer(f"sbmcp_{u}") for u in ("alice", "bob", "carol"))


@pytest.fixture
def dav(fake):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human"},
        {"user_id": "bob", "display_name": "Bob", "kind": "human"},
        {"user_id": "carol", "display_name": "Carol", "kind": "human"},
    ]
    for u in ("alice", "bob", "carol"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "alice": {"url": "http://dav", "user": "alice", "password": "pa"},
            "bob": {"url": "http://dav", "user": "bob", "password": "pb"}}})
    server = FakeCalDav({"alice": "pa", "bob": "pb"})
    server.add_calendar("alice", "inbox-tasks", "Inbox")
    server.add_calendar("alice", "casa", "Casa")
    server.add_calendar("bob", "tasks", "Tasks")
    orig = fake.handler

    def handler(req):
        if req.url.host == "dav":
            return server.httpx_handler(req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    return server


def _now():
    from assist.dates import tz
    return datetime.now(tz()).replace(hour=9, minute=0, second=0, microsecond=0)


def _lists(client, h=A):
    return {x["name"]: x for x in client.get("/v1/tasks/lists", headers=h).json()["lists"]}


def _add(client, list_id, h=A, **body):
    r = client.post(f"/v1/tasks/lists/{list_id}/tasks", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _alice_day(client):
    now = _now()
    casa = _lists(client)["Casa"]["id"]
    tz = now.tzinfo
    late = _add(client, casa, title="Pagare la bolletta", due=(now - timedelta(days=2)).date().isoformat(), priority=3)
    at10 = _add(client, casa, title="Chiamare il commercialista", due=now.replace(hour=10).isoformat())
    loose = _add(client, casa, title="Ritirare il pacco", due=now.date().isoformat())
    _add(client, casa, title="Domani: dentista", due=(now + timedelta(days=1)).date().isoformat())
    _add(client, casa, title="Già fatta", due=now.date().isoformat(), done=True)
    _add(client, casa, title="Un passo", due=now.date().isoformat(), parent_uid=loose["uid"])
    assert tz is not None
    return now, casa, late, at10, loose


def test_plan_orders_today_validates_refs_and_reads_the_agenda(client, dav, fake):
    now, _, late, at10, loose = _alice_day(client)
    seen = {}

    def events(req):
        seen["user"] = req.url.params.get("user_id")
        return httpx.Response(200, json={"events": [{"title": "Riunione", "start": now.replace(hour=14).isoformat(),
                                                     "end": now.replace(hour=16).isoformat()}]})
    fake.routes["GET mem0/v1/calendar/events"] = events
    fake.llm_reply(json.dumps({"text": "Prima il pacco, poi la bolletta.", "order": [
        {"ref": loose["ref"], "at": "09:30", "note": "5 min"},
        {"ref": "zzzzzz", "at": "11:00"},                       # invented: dropped
        {"ref": late["ref"], "at": "25:99", "note": "x" * 300},  # bad time: dropped, note clipped
        {"ref": loose["ref"]},                                  # repeated: dropped
    ]}))
    r = client.post("/v1/tasks/plan", headers=A, json={"now": now.isoformat()})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["source"] == "llm" and d["text"] == "Prima il pacco, poi la bolletta."
    assert [i["ref"] for i in d["items"]] == [loose["ref"], late["ref"], at10["ref"]]   # the missing one appended
    assert d["items"][0]["at"] == "09:30" and d["items"][1]["at"] is None and len(d["items"][1]["note"]) <= 80
    assert d["items"][2]["at"] == "10:00" and d["items"][1]["overdue_days"] == 2
    assert d["overdue"] == 1 and d["today"] == 2 and d["events"] == 1 and seen["user"] == "alice"
    prompt = fake.llm_requests[-1]["messages"]
    user = prompt[1]["content"]
    # only today's open top-level tasks, as data; the meeting and the free slots
    assert "Ritirare il pacco" in user and "Domani: dentista" not in user and "Già fatta" not in user
    assert "Un passo" not in user and "Riunione" in user and "FREE SLOTS" in user
    assert "<dati_esterni" in user


def test_plan_falls_back_to_rules_when_the_model_fails(client, dav, fake):
    now, _, late, at10, loose = _alice_day(client)
    fake.llm_reply("non ho capito")
    d = client.post("/v1/tasks/plan", headers=A, json={"now": now.isoformat()}).json()
    assert d["source"] == "rules"
    assert [i["ref"] for i in d["items"]] == [late["ref"], at10["ref"], loose["ref"]]
    assert "Pagare la bolletta" in d["text"]


def test_plan_is_per_person(client, dav, fake):
    _alice_day(client)
    n = len(fake.llm_requests)
    d = client.post("/v1/tasks/plan", headers=B, json={}).json()
    assert d["items"] == [] and d["source"] == "rules" and len(fake.llm_requests) == n   # nothing to plan: no model call
    r = client.post("/v1/tasks/plan", headers=C, json={})
    assert r.status_code == 503 and r.json()["error"]["code"] == "tasks.not_configured"
    assert client.post("/v1/tasks/plan", json={}).status_code == 401
    assert client.post("/v1/tasks/plan", headers=A, json={"now": "ieri"}).status_code == 422


def test_plan_follows_the_adhd_skill(client, dav, fake):
    from assist import skills
    now, *_ = _alice_day(client)
    fake.llm_reply(json.dumps({"text": "ok", "order": []}))
    d = client.post("/v1/tasks/plan", headers=A, json={"now": now.isoformat()}).json()
    assert "ADHD" not in fake.llm_requests[-1]["messages"][0]["content"] and d["style"] == "default"   # opt-in (§831)
    skills.set_state("alice", "adhd-focus", enabled=True)
    try:
        fake.llm_reply(json.dumps({"text": "ok", "order": []}))
        d = client.post("/v1/tasks/plan", headers=A, json={"now": now.isoformat()}).json()
        assert "ADHD" in fake.llm_requests[-1]["messages"][0]["content"] and d["style"] == "adhd"
    finally:
        skills.set_state("alice", "adhd-focus", enabled=None)


def test_breakdown_creates_real_subtasks(client, dav, fake):
    casa = _lists(client)["Casa"]["id"]
    t = _add(client, casa, title="Rinnovare il passaporto", notes="scade a marzo")
    fake.llm_reply(json.dumps({"steps": ["1. Trovare il vecchio passaporto", "Trovare il vecchio passaporto",
                                         "- prenotare in questura", "", 7, "Pagare il bollettino"]}))
    r = client.post("/v1/tasks/breakdown", headers=A, json={"list_id": casa, "task_id": t["id"], "create": True})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["steps"] == ["Trovare il vecchio passaporto", "Prenotare in questura", "Pagare il bollettino"]
    assert [c["title"] for c in d["created"]] == d["steps"] and all(c["parent_uid"] == t["uid"] for c in d["created"])
    assert "scade a marzo" in fake.llm_requests[-1]["messages"][1]["content"]
    # stored as real sub-tasks: RELATED-TO;RELTYPE=PARENT in the VTODO
    text = "\n".join(ics for _, ics in dav.cal("alice", "casa").objects.values())
    assert text.count(f"RELATED-TO;RELTYPE=PARENT:{t['uid']}") == 3
    tasks = client.get(f"/v1/tasks/lists/{casa}/tasks", headers=A).json()["tasks"]
    assert sum(1 for x in tasks if x["parent_uid"] == t["uid"]) == 3
    # a second time: the existing steps are given to the model, a repeated one is dropped
    fake.llm_reply(json.dumps({"steps": ["Pagare il bollettino", "Andare in questura con le foto"]}))
    d = client.post("/v1/tasks/breakdown", headers=A, json={"ref": t["ref"]}).json()
    assert d["steps"] == ["Andare in questura con le foto"] and d["created"] == []
    assert "Prenotare in questura" in fake.llm_requests[-1]["messages"][1]["content"]


def test_breakdown_of_a_task_not_synced_yet_and_errors(client, dav, fake):
    fake.llm_reply('```json\n{"steps": ["Aprire il portale", "Scaricare il modulo"]}\n```')
    d = client.post("/v1/tasks/breakdown", headers=A, json={"title": "Fare l'iscrizione a scuola"}).json()
    assert d["steps"] == ["Aprire il portale", "Scaricare il modulo"] and d["parent"] is None
    r = client.post("/v1/tasks/breakdown", headers=A, json={"title": "x", "create": True})
    assert r.status_code == 422
    assert client.post("/v1/tasks/breakdown", headers=A, json={}).status_code == 422
    fake.llm_reply("boh")
    r = client.post("/v1/tasks/breakdown", headers=A, json={"title": "Qualcosa"})
    assert r.status_code == 502 and r.json()["error"]["code"] == "tasks.breakdown_failed"


def test_breakdown_never_reaches_another_persons_task(client, dav, fake):
    casa = _lists(client)["Casa"]["id"]
    t = _add(client, casa, title="Segreto di Alice")
    fake.llm_reply(json.dumps({"steps": ["Uno"]}))
    r = client.post("/v1/tasks/breakdown", headers=B, json={"list_id": casa, "task_id": t["id"], "create": True})
    assert r.status_code in (403, 404)
    r = client.post("/v1/tasks/breakdown", headers=B, json={"ref": t["ref"]})
    assert r.status_code == 404
    assert all("Segreto di Alice" not in json.dumps(q) for q in fake.llm_requests)
    tasks = client.get(f"/v1/tasks/lists/{casa}/tasks", headers=A).json()["tasks"]
    assert [x["title"] for x in tasks] == ["Segreto di Alice"]
