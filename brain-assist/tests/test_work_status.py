# SPDX-License-Identifier: AGPL-3.0-only
"""Project status (SPEC §105): ERI-written summary and activity timeline.

* GET status: starts background refresh if stale, answers refreshing: true
* POST refresh: force generation, keeping previous row on LLM failure
* GET activity: merged timeline (tickets, forge, sessions) with pagination
"""
import asyncio
import json
import time

import httpx
import pytest

import spaces_golden as g
from assist import spaces

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "w-7k2m9q4z"
AG = "w-7k2m9q4z-agents"
PID = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
TID = "tk_01JBBBBBBBBBBBBBBBBBBBBBBB"
BASE = f"mem0/v1/internal/spaces/{WS}"
H = {"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}


def _ctx(user):
    if user != "alice":
        return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner", "project_scope": "all", "projects": [],
        "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                  "instructions": "", "status": "active"},
        "readable": [SC, AG], "writable": [SC, AG], "code": True, "code_project_ids": [PID]})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    g.setup_world(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("WORK_STATUS_STORE", str(tmp_path / "work_status.sqlite"))
    monkeypatch.setenv("WORK_STATUS_TTL_S", "60")
    monkeypatch.setenv("WORK_STATUS_TIMEOUT_S", "5")
    spaces.reset_cache()
    box = {"calls": []}

    def rec(req):
        box["calls"].append((req.method, req.url.path))
        return None

    def ok(payload):
        def h(req):
            rec(req)
            return httpx.Response(200, json=payload(req) if callable(payload) else payload)
        return h

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    fake.routes[f"GET {BASE}/projects"] = ok({"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "links": [], "has_repo": True}]})
    fake.routes[f"GET {BASE}/tickets"] = ok({"tickets": [
        {"id": TID, "key": "ACME-1", "title": "Login lento", "status": "todo",
         "status_category": "unstarted", "priority": "high", "assignee": "alice", "trust": "member"},
        {"id": "tk_2", "key": "ACME-2", "title": "PDF rendering", "status": "in_progress",
         "status_category": "started", "priority": "none", "assignee": "bob", "trust": "member"}],
        "next_cursor": None})
    fake.routes[f"GET {BASE}/tickets/feed"] = ok({"events": [
        {"seq": 1, "at": "2025-01-01T12:00:00Z", "kind": "created", "actor": "alice", "via": "app",
         "title": "Initial ticket", "key": "ACME-1"},
        {"seq": 2, "at": "2025-01-01T13:00:00Z", "kind": "comment", "actor": "bob", "via": "api",
         "title": "Added comment", "key": "ACME-1"}]})

    return box, fake


def test_get_status_empty(client, world, monkeypatch):
    """GET status with no previous row: starts background refresh, answers refreshing: true."""
    box, fake = world
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx(r.url.params.get("as_user"))

    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/status", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["available"] is False
    assert d["text"] is None
    assert d["stale"] is True
    assert d["refreshing"] is True


def test_get_status_cached(client, world, monkeypatch):
    """GET status with a recent row: returns it, no refresh."""
    box, fake = world
    from assist.work_status import _store
    monkeypatch.setenv("WORK_STATUS_MODEL", "test-model")
    
    _store(WS, PID, "Status: OK", "test-model", "alice")

    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/status", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["available"] is True
    assert d["text"] == "Status: OK"
    assert d["stale"] is False
    assert d["refreshing"] is False


def test_post_refresh_within_min_refresh(client, world, monkeypatch):
    """POST refresh within MIN_REFRESH_S: returns cached row, no LLM call."""
    box, fake = world
    from assist.work_status import _store
    monkeypatch.setenv("WORK_STATUS_MODEL", "test-model")
    monkeypatch.setenv("WORK_STATUS_MIN_REFRESH_S", "300")
    
    _store(WS, PID, "Status: cached", "test-model", "alice")

    call_count = [0]
    async def fake_chat(messages, tools, model, **kw):
        call_count[0] += 1
        return {"message": {"content": "new status"}, "usage": {}}
    monkeypatch.setattr("assist.llm.chat", fake_chat)

    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/status/refresh", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["available"] is True
    assert d["text"] == "Status: cached"
    assert call_count[0] == 0


def test_post_refresh_stale(client, world, monkeypatch):
    """POST refresh of a stale row: calls LLM and stores result."""
    box, fake = world
    from assist.work_status import _store, _db
    monkeypatch.setenv("WORK_STATUS_MODEL", "test-model")
    monkeypatch.setenv("WORK_STATUS_MIN_REFRESH_S", "1")
    
    _db()  # Initialize schema
    old_time = time.time() - 100
    import sqlite3
    from assist.work_status import _store_path
    c = sqlite3.connect(_store_path())
    c.execute(
        "INSERT INTO project_status (space_id, project_id, text, generated_at, model, by) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (WS, PID, "Old status", old_time, "test-model", "alice")
    )
    c.commit()
    c.close()

    async def fake_chat(messages, tools, model, **kw):
        return {"message": {"content": "New status from ERI"}, "usage": {}}
    monkeypatch.setattr("assist.llm.chat", fake_chat)

    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/status/refresh", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["available"] is True
    assert "New status from ERI" in d["text"]
    assert d["stale"] is False


def test_post_refresh_llm_failure(client, world, monkeypatch):
    """POST refresh on LLM failure: keeps previous row, adds error."""
    box, fake = world
    from assist.work_status import _db
    monkeypatch.setenv("WORK_STATUS_MODEL", "test-model")
    monkeypatch.setenv("WORK_STATUS_MIN_REFRESH_S", "1")
    
    _db()  # Initialize schema
    old_time = time.time() - 100
    import sqlite3
    from assist.work_status import _store_path
    c = sqlite3.connect(_store_path())
    c.execute(
        "INSERT INTO project_status (space_id, project_id, text, generated_at, model, by) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (WS, PID, "Previous status", old_time, "test-model", "alice")
    )
    c.commit()
    c.close()

    async def fake_chat(messages, tools, model, **kw):
        raise Exception("LLM unavailable")
    monkeypatch.setattr("assist.llm.chat", fake_chat)

    r = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/status/refresh", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["available"] is True
    assert d["text"] == "Previous status"
    assert d["error"] == "llm_unavailable"


def test_get_activity_merges_sources(client, world, monkeypatch):
    """GET activity merges tickets, forge, and sessions."""
    box, fake = world
    
    async def fake_summary(space_id, primary):
        return {
            "available": True,
            "commits": [
                {"short": "abc1234", "message": "Fix login", "author": "alice", "date": "2025-01-02T10:00:00Z", "url": "http://repo/c/1"},
            ],
            "pulls": [
                {"number": 1, "title": "Feature X", "author": "alice", "updated_at": "2025-01-02T14:00:00Z", "url": "http://repo/pr/1"},
            ],
            "ci": [
                {"name": "test", "status": "completed", "conclusion": "success", "branch": "main", "created_at": "2025-01-02T12:00:00Z", "url": "http://repo/actions/1"},
            ]
        }
    
    monkeypatch.setattr("assist.code.forge_view.summary", fake_summary)
    
    sessions = [
        {
            "id": "code_1",
            "title": "Implement feature",
            "path": "/path/to/file",
            "author": "alice",
            "updated": 1735819200.0,
            "project_id": PID,
            "pr_url": None
        }
    ]
    def fake_list_visible(p, status, limit):
        return sessions
    monkeypatch.setattr("assist.code.service.list_visible", fake_list_visible)

    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/activity?limit=10", headers=H)
    assert r.status_code == 200
    d = r.json()
    
    items = d["items"]
    assert len(items) >= 3
    
    kinds = {it["kind"] for it in items}
    assert any(k in kinds for k in ("ticket_created", "ticket_comment", "commit"))
    
    ats = [it["at"] for it in items]
    assert ats == sorted(ats, reverse=True)


def test_get_activity_pagination(client, world, monkeypatch):
    """GET activity supports limit and before."""
    box, fake = world
    
    async def fake_summary(space_id, primary):
        return {"available": False}
    monkeypatch.setattr("assist.code.forge_view.summary", fake_summary)
    
    def fake_list_visible(p, status, limit):
        return []
    monkeypatch.setattr("assist.code.service.list_visible", fake_list_visible)

    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/activity?limit=1", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert len(d["items"]) <= 1


def test_outside_space_401(client, world):
    """Outside the space without auth: 401."""
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/status")
    assert r.status_code == 401


def test_invalid_project_id_404(client, world):
    """Invalid project ID format: 404."""
    r = client.get(f"/v1/app/spaces/{WS}/projects/invalid/status", headers=H)
    assert r.status_code == 404


def _forge_and_sessions(monkeypatch, fail_forge=False):
    from assist.code import forge_view
    from assist.code import service as csvc

    async def summary(space_id, primary):
        if fail_forge:
            raise RuntimeError("forge down")
        return {"available": True, "errors": {},
                "commits": [{"sha": "b" * 40, "short": "bbbbbbb", "message": "Speed up login",
                             "author": "bob", "date": "2025-01-02T09:00:00+00:00", "url": "https://x/c"}],
                "pulls": [{"number": 4, "title": "Faster PDF", "author": "alice",
                           "updated_at": "2025-01-03T08:00:00.123Z", "url": "https://x/p/4",
                           "ci": {"conclusion": "failure"}}],
                "ci": [{"name": "CI", "branch": "main", "conclusion": "failure",
                        "created_at": "2025-01-03T07:00:00Z", "url": "https://x/r"}]}
    monkeypatch.setattr(forge_view, "summary", summary)
    monkeypatch.setattr(csvc, "list_visible", lambda p, status=None, limit=50: [
        {"id": "cs_1", "project_id": PID, "title": "Secret refactor plan", "author": "alice",
         "updated": 1735900000.0, "visibility": "private"}])


def _project_with_repo(fake):
    fake.routes[f"GET {BASE}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "has_repo": True, "links": [
             {"kind": "repo", "ref": "https://github.com/acme/care", "role": "primary", "meta": {}}]}]})


def test_status_digest_has_tickets_and_forge_but_never_code_sessions(client, world, monkeypatch):
    from assist import llm
    _box, fake = world
    _project_with_repo(fake)
    _forge_and_sessions(monkeypatch)
    seen = []

    async def chat(messages, tools, model, max_tokens=None, timeout=None, template_kwargs=None):
        seen.append(messages[-1]["content"])
        return {"message": {"content": "<think>x</think>Login più veloce; CI rossa su main."}}
    monkeypatch.setattr(llm, "chat", chat)
    d = client.post(f"/v1/app/spaces/{WS}/projects/{PID}/status/refresh", headers=H).json()
    assert d["text"] == "Login più veloce; CI rossa su main." and d["available"] is True
    assert "Login lento" in seen[0] and "Speed up login" in seen[0] and "failure" in seen[0]
    assert "Secret refactor plan" not in seen[0]


def test_activity_normalises_pages_and_hides_sessions_without_code(client, world, monkeypatch):
    _box, fake = world
    _project_with_repo(fake)
    _forge_and_sessions(monkeypatch)
    url = f"/v1/app/spaces/{WS}/projects/{PID}/activity"
    d = client.get(url, headers=H, params={"limit": 3}).json()
    ats = [i["at"] for i in d["items"]]
    assert ats == sorted(ats, reverse=True) and all(a.endswith("Z") and len(a) == 20 for a in ats)
    assert d["items"][0]["kind"] == "code_session" and d["items"][0]["for"] == "alice"
    assert d["next"] == ats[-1]
    rest = client.get(url, headers=H, params={"limit": 30, "before": d["next"]}).json()
    kinds = [i["kind"] for i in d["items"] + rest["items"]]
    assert sorted(kinds) == sorted(["pr_open", "ci", "code_session", "commit", "ticket_comment", "ticket_created"])
    assert rest["next"] is None
    agent = next(i for i in d["items"] + rest["items"] if i["kind"] == "ticket_comment")
    assert agent["actor_kind"] == "agent" and agent["for"] == "bob"
    # without ERI Code on the project: no session titles
    no_code = lambda u: httpx.Response(200, json={**_ctx(u).json(), "code": False, "code_project_ids": []}) \
        if u == "alice" else _ctx(u)
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: no_code(r.url.params.get("as_user"))
    spaces.reset_cache()
    d = client.get(url, headers=H).json()
    assert "code_session" not in {i["kind"] for i in d["items"]}


def test_activity_forge_failure_fails_alone(client, world, monkeypatch):
    _box, fake = world
    _project_with_repo(fake)
    _forge_and_sessions(monkeypatch, fail_forge=True)
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/activity", headers=H).json()
    assert {i["kind"] for i in d["items"]} >= {"ticket_created", "ticket_comment"}
    assert "commit" not in {i["kind"] for i in d["items"]} and "forge" in d["errors"] and d["partial"]
