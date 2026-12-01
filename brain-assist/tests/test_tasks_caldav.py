# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §36: `/v1/tasks/*` on the CalDAV adapter, against a fake Nextcloud.

Fictional users: `owner` (the install's primary user, still on the legacy
Vikunja account), `alice` and `bob` (each with their own Nextcloud account),
`carol` (nothing linked), `team` (a shared account). No network.
"""
import json

import httpx
import pytest

from conftest import bearer
from fake_caldav import APPLE_REMINDER, TASKS_ORG_SUBTASK, FakeCalDav

A, B, C, T, O = (bearer(f"sbmcp_{u}") for u in ("alice", "bob", "carol", "team", "owner"))


@pytest.fixture
def dav(fake):
    fake.users = [
        {"user_id": "owner", "display_name": "Owner", "kind": "human"},
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["team"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["team"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human"},
        {"user_id": "team", "display_name": "Team", "kind": "shared"},
    ]
    for u in ("alice", "bob", "carol", "team", "owner"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "alice": {"url": "http://dav", "user": "alice", "password": "pa"},
            "bob": {"url": "http://dav", "user": "bob", "password": "pb"}}})
    server = FakeCalDav({"alice": "pa", "bob": "pb"})
    inbox = server.add_calendar("alice", "inbox-tasks", "Inbox", color="#0082C9FF")
    server.add_calendar("alice", "personal", "Personal", comps=("VEVENT",))      # not a task list
    server.add_calendar("alice", "casa", "Casa", comps=("VEVENT", "VTODO", "VJOURNAL"))
    server.put_object(inbox, "apple.ics", APPLE_REMINDER)
    server.add_calendar("bob", "tasks", "Tasks")
    orig = fake.handler

    def handler(req):
        if req.url.host == "dav":
            return server.httpx_handler(req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    return server


def _lists(client, h=A):
    r = client.get("/v1/tasks/lists", headers=h)
    assert r.status_code == 200, r.text
    return {x["name"]: x for x in r.json()["lists"]}, r.json()["default_list_id"]


def test_status(client, dav):
    s = client.get("/v1/tasks/status", headers=A).json()
    assert s["configured"] and s["backend"] == "caldav" and s["capabilities"]["sharing"]
    assert client.get("/v1/tasks/status", headers=C).json()["reason"] == "not_linked"
    assert client.get("/v1/tasks/status", headers=T).json()["configured"] is False
    # the primary user too: no legacy Vikunja account any more (2026-10-13)
    assert client.get("/v1/tasks/status", headers=O).json()["reason"] == "not_linked"
    r = client.get("/v1/tasks/lists", headers=C)
    assert r.status_code == 503 and r.json()["error"]["code"] == "tasks.not_configured"
    assert client.get("/v1/tasks/status").status_code == 401


def test_lists_only_vtodo_calendars(client, dav):
    lists, default = _lists(client)
    assert set(lists) == {"Inbox", "Casa"}
    assert lists["Inbox"]["color"] == "#0082C9" and lists["Inbox"]["ctag"]
    assert default == lists["Inbox"]["id"]


def test_crud_and_conflict(client, dav):
    lists, _ = _lists(client)
    lid = lists["Casa"]["id"]
    r = client.post(f"/v1/tasks/lists/{lid}/tasks", headers=A, json={
        "title": "Pagare bolletta", "due": "2026-10-16T18:00", "priority": 3, "labels": ["casa"],
        "rrule": "FREQ=MONTHLY", "reminders": [{"before_min": 60}]})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["title"] == "Pagare bolletta" and t["due"] == "2026-10-16T18:00:00+02:00"
    assert t["ref"] and len(t["ref"]) == 6 and r.headers["etag"] == t["etag"]
    stored = dav.cal("alice", "casa").objects[t["id"]][1]
    assert "RRULE:FREQ=MONTHLY" in stored and "TRIGGER;RELATED=END:-PT1H" in stored

    g = client.get(f"/v1/tasks/lists/{lid}/tasks/{t['id']}", headers=A).json()
    assert g["labels"] == ["casa"] and g["reminders"] == [{"before_min": 60}]

    u = client.patch(f"/v1/tasks/lists/{lid}/tasks/{t['id']}", headers={**A, "If-Match": t["etag"]},
                     json={"title": "Pagare la bolletta"})
    assert u.status_code == 200 and u.json()["etag"] != t["etag"]
    # stale etag → 412 with the server's version, nothing written
    stale = client.patch(f"/v1/tasks/lists/{lid}/tasks/{t['id']}", headers={**A, "If-Match": t["etag"]},
                         json={"title": "vecchio"})
    assert stale.status_code == 412
    assert stale.json()["error"]["code"] == "tasks.conflict"
    assert stale.json()["task"]["title"] == "Pagare la bolletta"

    d = client.delete(f"/v1/tasks/lists/{lid}/tasks/{t['id']}", headers={**A, "If-Match": t["etag"]})
    assert d.status_code == 412
    d = client.delete(f"/v1/tasks/lists/{lid}/tasks/{t['id']}", headers={**A, "If-Match": u.json()["etag"]})
    assert d.status_code == 204
    assert client.get(f"/v1/tasks/lists/{lid}/tasks/{t['id']}", headers=A).status_code == 404


def test_update_preserves_other_clients_fields(client, dav):
    lists, _ = _lists(client)
    lid = lists["Inbox"]["id"]
    r = client.patch(f"/v1/tasks/lists/{lid}/tasks/apple.ics", headers=A, json={"done": True})
    assert r.status_code == 200 and r.json()["done"] and r.json()["completed_at"]
    stored = dav.cal("alice", "inbox-tasks").objects["apple.ics"][1]
    assert "X-APPLE-PROXIMITY=ARRIVE" in stored and "X-APPLE-SORT-ORDER:731112345" in stored
    assert "STATUS:COMPLETED" in stored


def test_complete_recurring_moves_due(client, dav):
    lists, _ = _lists(client)
    lid = lists["Casa"]["id"]
    t = client.post(f"/v1/tasks/lists/{lid}/tasks", headers=A, json={
        "title": "Innaffiare", "due": "2026-10-13", "rrule": "FREQ=DAILY;COUNT=3"}).json()
    r = client.patch(f"/v1/tasks/lists/{lid}/tasks/{t['id']}", headers=A, json={"done": True}).json()
    assert r["done"] is False and r["due"] > "2026-10-13" and r["rrule"] == "FREQ=DAILY;COUNT=2"


def test_create_in_default_list_and_subtask(client, dav):
    r = client.post("/v1/tasks", headers=A, json={"title": "Imbiancare"})
    assert r.status_code == 201
    parent = r.json()
    lists, default = _lists(client)
    assert parent["list_id"] == default
    child = client.post("/v1/tasks", headers=A, json={
        "title": "Scegliere il colore", "parent_uid": parent["uid"], "list_id": parent["list_id"]}).json()
    assert child["parent_uid"] == parent["uid"]


def test_sync_by_ctag(client, dav):
    first = client.get("/v1/tasks/sync", headers=A).json()
    assert set(first["changed"]) == {x["id"] for x in first["lists"]}
    known = ",".join(f"{x['id']}:{x['ctag']}" for x in first["lists"])
    again = client.get("/v1/tasks/sync", headers=A, params={"known": known}).json()
    assert again["changed"] == {}
    # someone else (Apple, Tasks.org, an agent) writes into Casa
    dav.put_object(dav.cal("alice", "casa"), "x.ics", TASKS_ORG_SUBTASK)
    third = client.get("/v1/tasks/sync", headers=A, params={"known": known}).json()
    casa = next(x["id"] for x in third["lists"] if x["name"] == "Casa")
    assert list(third["changed"]) == [casa]
    assert third["changed"][casa][0]["title"] == "Scegliere il colore"


def test_list_ids_cannot_escape_the_home(client, dav):
    import base64
    evil = base64.urlsafe_b64encode(b"/remote.php/dav/calendars/bob/tasks/").decode().rstrip("=")
    r = client.get(f"/v1/tasks/lists/{evil}/tasks", headers=A)
    assert r.status_code == 404
    up = base64.urlsafe_b64encode(b"/remote.php/dav/calendars/alice/../bob/tasks/").decode().rstrip("=")
    assert client.get(f"/v1/tasks/lists/{up}/tasks", headers=A).status_code == 404
    assert not any(p.startswith("/remote.php/dav/calendars/bob") for _, p in dav.requests)


def test_create_and_rename_list(client, dav):
    r = client.post("/v1/tasks/lists", headers=A, json={"name": "Spesa", "color": "#FF0000"})
    assert r.status_code == 201 and r.json()["name"] == "Spesa" and r.json()["color"] == "#FF0000"
    u = client.patch(f"/v1/tasks/lists/{r.json()['id']}", headers=A, json={"name": "Spesa casa"})
    assert u.json()["name"] == "Spesa casa"


def test_share_with_another_person(client, dav):
    lists, _ = _lists(client)
    lid = lists["Casa"]["id"]
    s = client.get(f"/v1/tasks/lists/{lid}/shares", headers=A).json()
    people = {p["user_id"]: p["shareable"] for p in s["people"]}
    assert people == {"owner": False, "bob": True, "carol": False}     # no shared accounts offered
    assert client.put(f"/v1/tasks/lists/{lid}/shares/carol", headers=A, json={}).status_code == 409
    assert client.put(f"/v1/tasks/lists/{lid}/shares/nobody", headers=A, json={}).status_code == 404
    r = client.put(f"/v1/tasks/lists/{lid}/shares/bob", headers=A, json={"write": True})
    assert r.status_code == 200, r.text
    s = client.get(f"/v1/tasks/lists/{lid}/shares", headers=A).json()
    assert s["shares"] == [{"principal": "bob", "display": "Bob", "write": True, "user_id": "bob"}]
    # Bob sees it as a shared list and can add to it
    blists, _ = _lists(client, B)
    assert set(blists) == {"Tasks", "Casa"} and blists["Casa"]["shared"] and blists["Casa"]["owner"] == "Alice"
    made = client.post(f"/v1/tasks/lists/{blists['Casa']['id']}/tasks", headers=B, json={"title": "Comprare vernice"})
    assert made.status_code == 201
    assert any("Comprare vernice" in ics for _, ics in dav.cal("alice", "casa").objects.values())
    # Bob's default list is his own, never Alice's
    assert _lists(client, B)[1] == blists["Tasks"]["id"]
    # read-only share: writes refused with tasks.read_only
    client.put(f"/v1/tasks/lists/{lid}/shares/bob", headers=A, json={"write": False})
    ro = client.post(f"/v1/tasks/lists/{blists['Casa']['id']}/tasks", headers=B, json={"title": "x"})
    assert ro.status_code == 403 and ro.json()["error"]["code"] == "tasks.read_only"
    assert client.delete(f"/v1/tasks/lists/{lid}/shares/bob", headers=A).status_code == 200
    assert set(_lists(client, B)[0]) == {"Tasks"}


def test_move_between_lists(client, dav):
    lists, _ = _lists(client)
    t = client.post(f"/v1/tasks/lists/{lists['Inbox']['id']}/tasks", headers=A, json={"title": "Spostami"}).json()
    r = client.post(f"/v1/tasks/lists/{lists['Inbox']['id']}/tasks/{t['id']}/move", headers=A,
                    json={"list_id": lists["Casa"]["id"]})
    assert r.status_code == 201 and r.json()["list_id"] == lists["Casa"]["id"] and r.json()["uid"] == t["uid"]
    assert t["id"] not in dav.cal("alice", "inbox-tasks").objects


def test_parse_fallback(client, dav, fake):
    fake.llm_reply(json.dumps({"title": "Pagare bolletta", "due": "2026-10-16T18:00", "list": "casa",
                               "labels": ["bollette"], "priority": 3, "rrule": "FREQ=MONTHLY",
                               "reminder_min_before": 30}))
    r = client.post("/v1/tasks/parse", headers=A, json={
        "text": "pagare bolletta venerdì alle 18 #casa !alta ogni mese", "lists": ["Casa", "Inbox"],
        "now": "2026-10-13T10:00:00+02:00"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["title"] == "Pagare bolletta" and d["list"] == "Casa" and d["priority"] == 3
    assert d["due"] == "2026-10-16T18:00:00+02:00" and d["rrule"] == "FREQ=MONTHLY"
    assert d["reminders"] == [{"before_min": 30}] and d["source"] == "llm"
    # a bad RRULE from the model does not lose the rest
    fake.llm_reply('```json\n{"title": "x", "due": "2026-10-16", "rrule": "every day", "list": "Nope"}\n```')
    d = client.post("/v1/tasks/parse", headers=A, json={"text": "x", "lists": ["Casa"]}).json()
    assert d["title"] == "x" and d["rrule"] is None and d["list"] is None


def test_client_uid_makes_create_idempotent(client, dav):
    lists, _ = _lists(client)
    lid = lists["Casa"]["id"]
    body = {"title": "Offline", "uid": "phone-1234-abcd"}
    a = client.post(f"/v1/tasks/lists/{lid}/tasks", headers=A, json=body)
    b = client.post(f"/v1/tasks/lists/{lid}/tasks", headers=A, json=body)       # retried
    assert a.status_code == b.status_code == 201 and a.json()["id"] == b.json()["id"] == "phone-1234-abcd.ics"
    assert len(dav.cal("alice", "casa").objects) == 1
    assert client.post(f"/v1/tasks/lists/{lid}/tasks", headers=A, json={"title": "x", "uid": "a/b"}).status_code == 422
