# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §36: the Vikunja adapter — a person's own token (direct API, mocked
Vikunja) and the legacy single account through mem0-api (primary user only).
Fictional users and data; no network."""
import json

import httpx
import pytest

from conftest import bearer

from assist.tasks import vikunja

D, O = bearer("sbmcp_dora"), bearer("sbmcp_owner")


class FakeVikunja:
    """Just the Vikunja v2 API the adapter uses (shapes from a real 2.5 server)."""

    def __init__(self):
        self.projects = [{"id": 1, "title": "Inbox", "hex_color": "", "is_archived": False},
                         {"id": 2, "title": "Old", "hex_color": "", "is_archived": True}]
        self.tasks = {10: self._t(10, 1, "Rinnovare assicurazione", due="2026-11-02T08:00:00Z", priority=4,
                                  labels=[{"id": 5, "title": "auto"}], repeat_after=0, repeat_mode=1,
                                  reminders=[{"reminder": "2026-11-01T08:00:00Z", "relative_period": -86400,
                                              "relative_to": "due_date"}],
                                  description="<p>chiamare <b>agente</b></p>")}
        self.labels = [{"id": 5, "title": "auto"}]
        self.relations = []
        self.seq = 100

    @staticmethod
    def _t(i, pid, title, due="0001-01-01T00:00:00Z", **kw):
        base = {"id": i, "project_id": pid, "title": title, "description": "", "done": False,
                "done_at": "0001-01-01T00:00:00Z", "due_date": due, "start_date": "0001-01-01T00:00:00Z",
                "priority": 0, "labels": [], "reminders": [], "repeat_after": 0, "repeat_mode": 0,
                "related_tasks": {}, "position": 65536, "created": "2026-10-01T10:00:00Z",
                "updated": f"2026-10-01T10:00:0{i % 10}Z"}
        base.update(kw)
        return base

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer vk-dora"
        p, m = req.url.path.removeprefix("/api/v1"), req.method
        body = json.loads(req.content) if req.content else {}
        if m == "GET" and p == "/projects":
            return httpx.Response(200, json=self.projects)
        if m == "GET" and p == "/tasks":
            page = int(req.url.params.get("page", "1"))
            return httpx.Response(200, json=list(self.tasks.values()) if page == 1 else [])
        if m == "GET" and p.startswith("/tasks/"):
            t = self.tasks.get(int(p.split("/")[2]))
            return httpx.Response(200, json=t) if t else httpx.Response(404, json={})
        if m == "PUT" and p.startswith("/projects/") and p.endswith("/tasks"):
            self.seq += 1
            t = self._t(self.seq, int(p.split("/")[2]), body["title"])
            t.update({k: v for k, v in body.items() if k in t})
            self.tasks[self.seq] = t
            return httpx.Response(201, json=t)
        if m == "POST" and p.startswith("/tasks/"):
            tid = int(p.split("/")[2])
            t = self.tasks[tid]
            t.update({k: v for k, v in body.items() if k in t and k not in ("labels", "related_tasks")})
            t["updated"] = "2026-10-13T12:00:00Z"
            return httpx.Response(200, json=t)
        if m == "DELETE" and p.startswith("/tasks/") and p.count("/") == 2:
            self.tasks.pop(int(p.split("/")[2]), None)
            return httpx.Response(200, json={})
        if m == "GET" and p == "/labels":
            return httpx.Response(200, json=self.labels)
        if m == "PUT" and p == "/labels":
            lb = {"id": 50 + len(self.labels), "title": body["title"]}
            self.labels.append(lb)
            return httpx.Response(201, json=lb)
        if m == "PUT" and p.endswith("/labels"):
            tid = int(p.split("/")[2])
            lb = next(x for x in self.labels if x["id"] == body["label_id"])
            self.tasks[tid]["labels"].append(lb)
            return httpx.Response(201, json={})
        if m == "PUT" and p.endswith("/relations"):
            parent = int(p.split("/")[2])
            child = body["other_task_id"]
            self.relations.append((parent, child, body["relation_kind"]))
            self.tasks[child]["related_tasks"] = {"parenttask": [{"id": parent}]}
            return httpx.Response(201, json={})
        return httpx.Response(404, json={"message": f"not mocked {m} {p}"})


@pytest.fixture
def vk(fake):
    fake.users = [{"user_id": "owner", "display_name": "Owner", "kind": "human"},
                  {"user_id": "dora", "display_name": "Dora", "kind": "human"}]
    fake.add_token("sbmcp_dora", "dora", ["dora"], name="app-dora")
    fake.add_token("sbmcp_owner", "owner", ["owner"], name="app-owner")
    fake.routes["GET mem0/v1/internal/connections/tasks"] = lambda r: httpx.Response(200, json={
        "service": "tasks", "scope": "per_user", "users": {
            "dora": {"backend": "vikunja", "vikunja_url": "http://vk", "vikunja_token": "vk-dora"}}})
    server = FakeVikunja()
    orig = fake.handler

    def handler(req):
        return server.handler(req) if req.url.host == "vk" else orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    return server


def test_mapping_reads():
    t = vikunja.to_task(FakeVikunja().tasks[10], vikunja.ZoneInfo("Europe/Rome"))
    assert t.title == "Rinnovare assicurazione" and t.notes == "chiamare agente"
    assert t.priority == 3 and t.labels == ["auto"] and t.rrule == "FREQ=MONTHLY"
    assert t.due == "2026-11-02T09:00:00+01:00" and t.reminders[0].before_min == 1440


def test_repeat_mapping_both_ways():
    assert vikunja.rrule_from(86400 * 2, 0) == "FREQ=DAILY;INTERVAL=2"
    assert vikunja.rrule_from(86400 * 14, 0) == "FREQ=WEEKLY;INTERVAL=2"
    assert vikunja.rrule_from(0, 0) is None
    assert vikunja.repeat_from("FREQ=WEEKLY;INTERVAL=2") == {"repeat_after": 14 * 86400, "repeat_mode": 0}
    assert vikunja.repeat_from("FREQ=MONTHLY") == {"repeat_after": 0, "repeat_mode": 1}


def test_direct_vikunja_through_the_api(client, vk):
    s = client.get("/v1/tasks/status", headers=D).json()
    assert s["backend"] == "vikunja" and not s["capabilities"]["sharing"] and s["capabilities"]["labels"]
    lists = client.get("/v1/tasks/lists", headers=D).json()["lists"]
    assert [x["name"] for x in lists] == ["Inbox"] and lists[0]["ctag"]
    t = client.post("/v1/tasks/lists/1/tasks", headers=D, json={
        "title": "Cambiare gomme", "due": "2026-11-05", "labels": ["auto", "stagionale"]}).json()
    assert t["labels"] == ["auto", "stagionale"] and t["due"] == "2026-11-05"
    assert {lb["title"] for lb in vk.labels} == {"auto", "stagionale"}
    child = client.post("/v1/tasks", headers=D, json={"title": "Prenotare gommista", "list_id": "1",
                                                      "parent_uid": t["uid"]}).json()
    assert child["parent_uid"] == t["uid"] and vk.relations == [(int(t["id"]), int(child["id"]), "subtask")]
    stale = client.patch(f"/v1/tasks/lists/1/tasks/{t['id']}", headers={**D, "If-Match": "old"},
                         json={"done": True})
    assert stale.status_code == 412
    ok = client.patch(f"/v1/tasks/lists/1/tasks/{t['id']}", headers={**D, "If-Match": t["etag"]},
                      json={"done": True})
    assert ok.status_code == 200 and ok.json()["done"]
    assert client.put("/v1/tasks/lists/1/shares/owner", headers=D, json={}).status_code == 501
    assert client.delete(f"/v1/tasks/lists/1/tasks/{t['id']}", headers=D).status_code == 204
    assert int(t["id"]) not in vk.tasks
