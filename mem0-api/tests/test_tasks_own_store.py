# SPDX-License-Identifier: AGPL-3.0-only
"""Tasks in mem0-api come from each person's OWN store via brain-assist
(SPEC §36.11): the wire to `/v1/internal/tasks`, error codes passed through,
and the shapes `/v1/today` and `/v1/stats` keep. Fictional data."""
from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
import pytest

from conftest import CALLERS, patch_server, srv

def _iso(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def _tasks() -> list:
    """Built per call: dates are relative to the day the test RUNS, not the day the module was imported
    (a suite crossing midnight used to see yesterday's TODAY)."""
    return [
        {"id": "aaa111", "title": "Bollo auto", "notes": "", "done": False, "due": _iso(-2),
         "priority": 2, "list_id": "L1", "list": "Casa", "mine": True},
        {"id": "bbb222", "title": "Dentista", "notes": "", "done": False, "due": _iso(3),
         "priority": 0, "list_id": "L1", "list": "Casa", "mine": True},
        {"id": "ccc333", "title": "Comprare latte", "notes": "", "done": False, "due": None,
         "priority": 3, "list_id": "L2", "list": "Spesa", "mine": True},
        {"id": "ddd444", "title": "Compito di un altro", "notes": "", "done": False, "due": _iso(-1),
         "priority": 0, "list_id": "L2", "list": "Spesa", "mine": False},
    ]


@pytest.fixture
def assist(monkeypatch):
    """A fake brain-assist; `assist.status` forces an error answer."""
    seen = []

    class State:
        status = 200
        code = ""
    st = State()

    def handler(request: httpx.Request):
        seen.append(request)
        if st.status != 200:
            return httpx.Response(st.status, json={"error": {"code": st.code, "message": "nope"}})
        if request.method == "GET" and request.url.path.endswith("/lists"):
            return httpx.Response(200, json={"configured": True, "lists": [], "default_list_id": None})
        if request.method == "GET":
            return httpx.Response(200, json={"configured": True, "backend": "caldav", "tasks": _tasks()})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "aaa111", "title": "x"})

    real = httpx.AsyncClient
    monkeypatch.setattr(srv.httpx, "AsyncClient",
                        lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    patch_server(monkeypatch, "_assist_internal_token", lambda: "int-tok")
    st.seen = seen
    return st


def test_proxy_sends_the_internal_token_and_the_user(client, assist):
    r = client.get("/v1/tasks/?done=all", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200 and len(r.json()["tasks"]) == 4
    req = assist.seen[-1]
    assert req.headers["authorization"] == "Bearer int-tok"
    assert req.url.path == "/v1/internal/tasks"
    assert req.url.params["user_id"] == "bob" and req.url.params["done"] == "all"


def test_patch_forwards_only_what_was_sent(client, assist):
    r = client.patch("/v1/tasks/aaa111", headers=CALLERS["oidc-bob"], json={"due": None})
    assert r.status_code == 200
    req = assist.seen[-1]
    assert req.method == "PATCH" and req.url.path == "/v1/internal/tasks/aaa111"
    assert json.loads(req.content) == {"due": None}


def test_errors_keep_their_code(client, assist):
    assist.status, assist.code = 503, "tasks.not_configured"
    r = client.post("/v1/tasks/", headers=CALLERS["oidc-bob"], json={"title": "x"})
    assert r.status_code == 503 and r.headers["x-error-code"] == "tasks.not_configured"
    assist.status, assist.code = 500, "boom"
    r = client.get("/v1/tasks/", headers=CALLERS["oidc-bob"])
    assert r.status_code == 502


def test_without_token_tasks_are_unavailable_not_someone_elses(client, assist, monkeypatch):
    patch_server(monkeypatch, "_assist_internal_token", lambda: "")
    r = client.get("/v1/tasks/", headers=CALLERS["oidc-bob"])
    assert r.status_code == 503 and not assist.seen
    d = client.get("/v1/today?user_id=bob", headers=CALLERS["oidc-bob"]).json()
    assert d["tasks"]["configured"] is False and d["tasks"]["open_count"] == 0


def test_today_keeps_its_shape(client, assist):
    tk = client.get("/v1/today?user_id=bob", headers=CALLERS["oidc-bob"]).json()["tasks"]
    assert tk["configured"] is True
    assert tk["open_count"] == 3                       # somebody else's job is not counted
    assert [t["id"] for t in tk["overdue"]] == ["aaa111"]
    assert [t["id"] for t in tk["due_soon"]] == ["bbb222"]
    assert [t["id"] for t in tk["top"]] == ["ccc333"]
    row = tk["overdue"][0]
    assert row == {"id": "aaa111", "title": "Bollo auto", "project_id": "L1", "list": "Casa",
                   "due_date": _iso(-2), "priority": 2}


def test_overdue_rule_matches_brain_assist():
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    assert srv._task_overdue({"due": _iso(-1)}, now)
    assert not srv._task_overdue({"due": _iso(0)}, now)          # a due DAY is due all day
    assert not srv._task_overdue({"due": _iso(-1), "done": True}, now)
    assert srv._task_overdue({"due": "2020-01-01T10:00:00+02:00"}, now)
    assert not srv._task_overdue({"due": "2999-01-01T10:00:00Z"}, now)
    assert not srv._task_overdue({"due": None}, now)


def test_items_proxy_forwards_the_filters_as_the_person(client, assist):
    r = client.get("/v1/items?type=ticket&project=pr_1&due=overdue&assignee=me&q=login",
                   headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    req = assist.seen[-1]
    assert req.url.path == "/v1/internal/items" and req.headers["authorization"] == "Bearer int-tok"
    p = req.url.params
    assert p["user_id"] == "bob" and (p["type"], p["project"], p["due"], p["assignee"], p["q"]) == \
        ("ticket", "pr_1", "overdue", "me", "login")
    assert p["status"] == "open" and p["limit"] == "200"


def test_items_proxy_passes_errors_and_scopes_the_person(client, assist):
    assist.status, assist.code = 422, "items.bad_due"
    r = client.get("/v1/items?due=soon", headers=CALLERS["oidc-bob"])
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "items.bad_due"
    assist.status = 200
    # somebody else's list is not readable with a mere reader grant (same rule as /v1/tasks)
    assert client.get("/v1/items?user_id=alice", headers=CALLERS["oidc-bob"]).status_code in (403, 404)


def test_task_project_id_travels_through_the_proxy(client, assist):
    client.post("/v1/tasks/", headers=CALLERS["oidc-bob"], json={"title": "x", "project_id": "pr_1"})
    assert json.loads(assist.seen[-1].content)["project_id"] == "pr_1"
    client.patch("/v1/tasks/aaa111", headers=CALLERS["oidc-bob"], json={"project_id": None})
    assert json.loads(assist.seen[-1].content) == {"project_id": None}


def test_items_projects_proxy(client, assist):
    r = client.get("/v1/items/projects", headers=CALLERS["oidc-bob"])
    assert r.status_code == 200
    req = assist.seen[-1]
    assert req.url.path == "/v1/internal/items/projects" and req.url.params["user_id"] == "bob"
