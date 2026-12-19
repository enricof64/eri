# SPDX-License-Identifier: MPL-2.0
"""The contract of `/v1/tasks/*` (SPEC §36), run against EVERY task store.

ERI Task (Android, iOS, the dashboard) only knows these routes. A store is
interchangeable only if each of them behaves the same, so this file drives the
public API and nothing else; differences are asserted through the store's own
`capabilities`, never through its name. What only one store can do (sync
tokens, VTODO round trips, shared lists) stays in `test_tasks_caldav.py`,
`test_tasks_vikunja.py` and `test_tasks_shared.py`.

`BACKENDS` lists the stores under test; each test runs once per store.
Fictional users and content only; no network.
"""
from __future__ import annotations

import httpx
import pytest

from conftest import bearer
from fake_caldav import FakeCalDav
from test_tasks_vikunja import FakeVikunja

BACKENDS = ("caldav", "caldav-generic", "internal", "vikunja")

H = {"caldav": bearer("sbmcp_alice"), "caldav-generic": bearer("sbmcp_erin"), "internal": bearer("sbmcp_inga"), "vikunja": bearer("sbmcp_dora")}


class WritableVikunja(FakeVikunja):
    """FakeVikunja plus what the contract needs: an update that sticks (and bumps
    `updated`, the etag) and a delete."""

    def __init__(self):
        super().__init__()
        self.tick = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        import json
        p, m = req.url.path.removeprefix("/api/v1"), req.method
        if m == "POST" and p.startswith("/tasks/") and p.count("/") == 2:
            t = self.tasks.get(int(p.split("/")[2]))
            if t is None:
                return httpx.Response(404, json={"message": "task does not exist"})
            t.update({k: v for k, v in json.loads(req.content).items() if k in t})
            self.tick += 1
            t["updated"] = f"2026-10-02T10:00:{self.tick:02d}Z"
            return httpx.Response(200, json=t)
        if m == "DELETE" and p.startswith("/tasks/") and p.count("/") == 2:
            self.tasks.pop(int(p.split("/")[2]), None)
            return httpx.Response(200, json={"message": "deleted"})
        if m == "PUT" and p == "/projects":
            self.seq += 1
            body = json.loads(req.content)
            proj = {"id": self.seq, "title": body["title"], "hex_color": body.get("hex_color", ""),
                    "is_archived": False}
            self.projects.append(proj)
            return httpx.Response(201, json=proj)
        if m == "PUT" and p.startswith("/projects/") and p.endswith("/tasks"):
            r = super().handler(req)
            self.tick += 1
            made = json.loads(r.content)
            self.tasks[made["id"]]["updated"] = f"2026-10-02T10:00:{self.tick:02d}Z"
            return httpx.Response(201, json=self.tasks[made["id"]])
        return super().handler(req)


class Harness:
    def __init__(self, name, client):
        self.name, self.client, self.h = name, client, H[name]
        self.status = client.get("/v1/tasks/status", headers=self.h).json()
        self.caps = self.status["capabilities"]
        lists = client.get("/v1/tasks/lists", headers=self.h).json()["lists"]
        self.list_id = lists[0]["id"]

    def create(self, **body) -> dict:
        r = self.client.post(f"/v1/tasks/lists/{self.list_id}/tasks", json=body, headers=self.h)
        assert r.status_code == 201, r.text
        return r.json()

    def url(self, t) -> str:
        return f"/v1/tasks/lists/{self.list_id}/tasks/{t['id']}"

    def get(self, t, **kw) -> httpx.Response:
        return self.client.get(self.url(t), headers=self.h, **kw)

    def patch(self, t, if_match=None, **changes) -> httpx.Response:
        h = {**self.h, **({"If-Match": if_match} if if_match else {})}
        return self.client.patch(self.url(t), json=changes, headers=h)

    def delete(self, t, if_match=None) -> httpx.Response:
        h = {**self.h, **({"If-Match": if_match} if if_match else {})}
        return self.client.delete(self.url(t), headers=h)

    def titles(self):
        r = self.client.get(f"/v1/tasks/lists/{self.list_id}/tasks", headers=self.h)
        assert r.status_code == 200, r.text
        return [t["title"] for t in r.json()["tasks"]]


@pytest.fixture(params=BACKENDS)
def store(request, client, fake, tmp_path, monkeypatch):
    name = request.param
    from assist.tasks import internal_store
    monkeypatch.setenv("TASKS_STORE", str(tmp_path / "tasks.sqlite"))
    internal_store.reset()
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"},
                  {"user_id": "dora", "display_name": "Dora", "kind": "human"},
                  {"user_id": "carol", "display_name": "Carol", "kind": "human"},
                  {"user_id": "erin", "display_name": "Erin", "kind": "human"},
                  {"user_id": "inga", "display_name": "Inga", "kind": "human"}]
    for u in ("alice", "dora", "carol", "erin", "inga"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "alice": {"url": "http://dav", "user": "alice", "password": "pa"}}})
    fake.routes["GET mem0/v1/internal/connections/tasks"] = lambda r: httpx.Response(200, json={
        "service": "tasks", "scope": "per_user", "users": {
            "dora": {"backend": "vikunja", "vikunja_url": "http://vk", "vikunja_token": "vk-dora"},
            # a plain CalDAV server that is not Nextcloud (Radicale, Baikal...): its own layout, no extensions
            "erin": {"backend": "caldav", "url": "http://plain/dav/calendars/erin/", "user": "erin", "password": "pe",
                     "flavor": "generic"},
            # no server at all: ERI's own store
            "inga": {"backend": "internal"}}})
    dav = FakeCalDav({"alice": "pa"})
    dav.add_calendar("alice", "inbox-tasks", "Inbox")
    plain = FakeCalDav({"erin": "pe"}, host="plain", plain=True)
    plain.add_calendar("erin", "inbox-tasks", "Inbox")
    vk = WritableVikunja()
    vk.tasks.clear()
    orig = fake.handler

    def handler(req):
        if req.url.host == "dav":
            return dav.httpx_handler(req)
        if req.url.host == "plain":
            return plain.httpx_handler(req)
        if req.url.host == "vk":
            return vk.handler(req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    return Harness(name, client)


def test_status_names_the_store_and_what_it_can_do(store):
    assert store.status["configured"] is True and store.status["backend"] == store.name.split("-")[0]
    assert set(store.caps) == {"sharing", "subtasks", "recurrence", "reminders", "labels", "positions",
                               "attribution"}
    assert store.status["reason"] is None


def test_an_unlinked_person_is_not_configured_on_every_route(store, client):
    c = bearer("sbmcp_carol")
    assert client.get("/v1/tasks/status", headers=c).json()["reason"] == "not_linked"
    r = client.get("/v1/tasks/lists", headers=c)
    assert r.status_code == 503 and r.json()["error"]["code"] == "tasks.not_configured"
    assert client.get("/v1/tasks/status").status_code == 401


def test_create_get_list_roundtrip(store):
    t = store.create(title="Pagare la bolletta", due="2026-10-16", priority=3, notes="entro venerdì")
    assert t["title"] == "Pagare la bolletta" and t["due"].startswith("2026-10-16")
    assert t["priority"] == 3 and t["done"] is False and t["etag"] and t["list_id"] == store.list_id
    g = store.get(t)
    assert g.status_code == 200 and g.json()["title"] == t["title"] and g.json()["notes"] == "entro venerdì"
    assert store.titles() == ["Pagare la bolletta"]


def test_update_changes_the_etag_and_keeps_other_fields(store):
    t = store.create(title="Comprare il pane", priority=2)
    r = store.patch(t, title="Comprare il pane integrale")
    assert r.status_code == 200
    u = r.json()
    assert u["title"] == "Comprare il pane integrale" and u["priority"] == 2
    assert u["etag"] and u["etag"] != t["etag"]
    assert store.get(t).json()["title"] == "Comprare il pane integrale"


def test_a_stale_if_match_is_a_412_with_the_servers_version_and_writes_nothing(store):
    t = store.create(title="Prima")
    ok = store.patch(t, if_match=t["etag"], title="Seconda")
    assert ok.status_code == 200
    stale = store.patch(t, if_match=t["etag"], title="Terza")
    assert stale.status_code == 412
    j = stale.json()
    assert j["error"]["code"] == "tasks.conflict" and j["task"]["title"] == "Seconda"
    assert store.get(t).json()["title"] == "Seconda"
    assert store.delete(t, if_match=t["etag"]).status_code == 412
    assert store.titles() == ["Seconda"]
    assert store.delete(t, if_match=ok.json()["etag"]).status_code == 204


def test_done_and_undone(store):
    t = store.create(title="Chiamare l'idraulico")
    d = store.patch(t, done=True).json()
    assert d["done"] is True
    assert store.patch(t, done=False).json()["done"] is False


def test_completing_a_recurring_task_moves_it_forward_when_the_store_recurs(store):
    if not store.caps["recurrence"]:
        pytest.skip("this store has no recurrence")
    t = store.create(title="Innaffiare", due="2026-10-13", rrule="FREQ=DAILY;COUNT=3")
    r = store.patch(t, done=True).json()
    assert r["done"] is False and r["due"] > "2026-10-13"


def test_delete_then_get_is_a_404_not_found(store):
    t = store.create(title="Da togliere")
    assert store.delete(t).status_code == 204
    r = store.get(t)
    assert r.status_code == 404 and r.json()["error"]["code"] == "tasks.not_found"
    assert store.titles() == []


def test_a_task_that_never_existed_is_a_404_not_found(store):
    r = store.client.get(f"/v1/tasks/lists/{store.list_id}/tasks/9999999", headers=store.h)
    assert r.status_code == 404 and r.json()["error"]["code"] == "tasks.not_found"
    r = store.client.patch(f"/v1/tasks/lists/{store.list_id}/tasks/9999999", json={"title": "x"}, headers=store.h)
    assert r.status_code == 404 and r.json()["error"]["code"] == "tasks.not_found"


def test_a_body_that_is_not_a_json_object_is_422_invalid(store):
    r = store.client.post(f"/v1/tasks/lists/{store.list_id}/tasks", content=b"[1]",
                          headers={**store.h, "content-type": "application/json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "tasks.invalid"
    r = store.client.post("/v1/tasks", content=b"nope", headers={**store.h, "content-type": "application/json"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "tasks.invalid"


def test_create_in_the_default_list(store):
    r = store.client.post("/v1/tasks", json={"title": "Senza lista"}, headers=store.h)
    assert r.status_code == 201, r.text
    assert r.json()["list_id"] == store.client.get("/v1/tasks/lists", headers=store.h).json()["default_list_id"]


def test_sharing_is_501_exactly_when_the_store_says_it_cannot_share(store):
    r = store.client.put(f"/v1/tasks/lists/{store.list_id}/shares/dora", json={"write": True}, headers=store.h)
    if store.caps["sharing"]:
        assert r.status_code != 501
    else:
        assert r.status_code == 501 and r.json()["error"]["code"] == "tasks.unsupported"


def test_move_to_another_list_creates_there_and_deletes_here(store):
    other = store.client.post("/v1/tasks/lists", json={"name": "Altra"}, headers=store.h)
    assert other.status_code in (200, 201), other.text
    target = other.json().get("id") or other.json()["list"]["id"]
    t = store.create(title="Da spostare")
    r = store.client.post(f"{store.url(t)}/move", json={"list_id": target}, headers=store.h)
    assert r.status_code == 201, r.text
    assert r.json()["list_id"] == target
    assert store.get(t).status_code == 404
