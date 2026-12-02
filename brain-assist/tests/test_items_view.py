# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""`GET /v1/items`: the person's tasks and tickets in one read-only list, and
`project_id` on a task (`X-ERI-PROJECT`). Fictional people, a fake mem0-api and
an in-memory task store: nothing touches a real Nextcloud or ticket table."""
from datetime import date

import httpx
import pytest

from assist.items import build
from assist.tasks import ical, shared, vtodo
from assist.tasks.model import Task, TaskList, apply_changes, clean_changes
from assist.errors import ApiError
from zoneinfo import ZoneInfo

from test_work_brief import WS, WS2, _env, _tok  # noqa: F401

ROME = ZoneInfo("Europe/Rome")
IH = {"Authorization": "Bearer int-tok"}
PERS = "ws_01JPERSONAL000000000000000"
CODE = {"tasks": True, "tickets": True}


def _spaces(req):
    return httpx.Response(200, json={"spaces": [
        {"id": PERS, "kind": "personal", "name": "Personale"},
        {"id": WS, "kind": "work", "name": "Lavoro"},
        {"id": WS2, "kind": "work", "name": "Cliente"}]})


def _tk(n, title, **kw):
    return {"id": f"tk_{n}", "key": f"ACME-{n}", "title": title, "body": kw.pop("body", ""),
            "status": kw.pop("status", "todo"), "status_category": kw.pop("cat", "unstarted"),
            "priority": kw.pop("priority", "none"), "due": kw.pop("due", None),
            "assignee": kw.pop("assignee", None), "labels": [], "type": "task", "trust": "member",
            "updated_at": kw.pop("updated_at", "2026-11-20T10:00:00Z"),
            "project": {"id": "pr_acme", "key": "ACME", "slug": "acme"}}


@pytest.fixture
def world(client, fake, mem_tasks, monkeypatch):
    """erin: 3 tasks (one in the work project, one in a base project, one loose,
    plus a sub-task and a done one); work space WS answers, WS2 is down."""
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")
    store = mem_tasks([{"id": 1, "title": "Bozza contratto", "due": "2026-11-01", "priority": 3},
                       {"id": 2, "title": "Comprare il pane"},
                       {"id": 3, "title": "Ordine del giorno", "due": "2026-12-09"},
                       {"id": 4, "title": "Passo uno"},
                       {"id": 5, "title": "Gia fatto", "done": True}])
    store.task("Bozza contratto").project_id = "pr_acme"
    store.task("Ordine del giorno").project_id = "pr_home"
    store.task("Passo uno").parent_uid = "uid-parent-0001"
    store.task("Passo uno").project_id = "pr_acme"
    seen = {"tickets": []}
    fake.routes["GET mem0/v1/internal/spaces"] = _spaces
    fake.routes[f"GET mem0/v1/internal/spaces/{PERS}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": "pr_home", "key": "HOME", "name": "Casa", "status": "active",
         "capabilities": {"code": False, "tickets": False}}]})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": "pr_acme", "key": "ACME", "name": "Acme Care", "status": "active",
         "capabilities": {"code": True, "tickets": True}},
        {"id": "pr_old", "key": "OLD", "name": "Vecchio", "status": "archived", "capabilities": {}}]})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/projects"] = lambda r: httpx.Response(500, json={})

    def tickets(req):
        seen["tickets"].append(dict(req.url.params))
        return httpx.Response(200, json={"space_id": WS, "tickets": [
            _tk(1, "Login lento", priority="urgent", due="2026-12-02", assignee="erin"),
            _tk(2, "Report mensile", due="2026-12-20"),
            _tk(3, "Nuovo logo", cat="review", status="review", assignee="finn")]})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/tickets"] = tickets
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/tickets"] = lambda r: httpx.Response(500, json={})
    return type("W", (), {"h": _tok(fake), "store": store, "seen": seen})


class _FrozenDT(__import__("datetime").datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 2, 9, 0, tzinfo=tz)


def _up(fake):
    """every space answers (the default world has WS2 down)"""
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/projects"] = lambda r: httpx.Response(200, json={"projects": []})


def _get(client, w, **q):
    r = client.get("/v1/items", headers=w.h, params=q)
    assert r.status_code == 200, r.text
    return r.json()


# ── pure filters ─────────────────────────────────────────────────────────────

def test_due_filters_follow_the_overdue_rule():
    today = date(2026, 12, 2)
    sp = build.parse_due
    assert build.due_matches(date(2026, 12, 1), False, sp("overdue"), today)
    assert not build.due_matches(date(2026, 12, 2), False, sp("overdue"), today)      # a due DAY is late from tomorrow
    assert not build.due_matches(date(2026, 12, 1), True, sp("overdue"), today)       # done is never overdue
    assert build.due_matches(date(2026, 12, 2), False, sp("today"), today)
    assert build.due_matches(date(2026, 12, 9), False, sp("week"), today)
    assert not build.due_matches(date(2026, 12, 10), False, sp("week"), today)
    assert build.due_matches(None, False, sp("none"), today) and not build.due_matches(today, False, sp("none"), today)
    assert build.due_matches(date(2026, 12, 5), False, sp("2026-12-03..2026-12-06"), today)
    assert build.due_matches(date(2026, 12, 3), False, sp("2026-12-03"), today)
    assert build.due_matches(None, False, None, today)
    for bad in ("tomorrow", "2026-12-06..2026-12-03", "2026-13-01x"):
        with pytest.raises(ApiError):
            build.parse_due(bad)


def test_due_day_reads_a_time_in_the_home_zone():
    assert build.due_day("2026-12-02T23:30:00+00:00", ROME) == date(2026, 12, 3)
    assert build.due_day("2026-12-02", ROME) == date(2026, 12, 2) and build.due_day(None, ROME) is None


def test_assignee_rule_tasks_vs_tickets():
    m = build.assignee_matches
    assert m(None, "me", "erin", task=True) and not m(None, "me", "erin", task=False)   # own task, unassigned ticket
    assert m("erin", "me", "erin", task=False) and not m("finn", "me", "erin", task=True)
    assert m(None, "none", "erin", task=False) and not m("erin", "none", "erin", task=True)
    assert m("finn", "finn", "erin", task=False) and m("x", "", "erin", task=True)


# ── the union ────────────────────────────────────────────────────────────────

def test_union_has_both_types_prefixed_ids_and_a_stable_order(client, world):
    d = _get(client, world)
    ids = [i["id"] for i in d["items"]]
    ref = world.store.task("Bozza contratto").ref
    assert f"task:{ref}" in ids and "ticket:tk_1" in ids
    by = {i["id"]: i for i in d["items"]}
    # open only, sub-task folded into its parent, done one hidden
    assert not any(i["title"] in ("Gia fatto", "Passo uno") for i in d["items"])
    # due ascending, no-due last; the overdue contract first, then the ticket due 12-02
    assert [i["title"] for i in d["items"]][:3] == ["Bozza contratto", "Login lento", "Ordine del giorno"]
    assert d["items"][-1]["due"] is None
    t = by[f"task:{ref}"]
    assert t["task_id"] and t["list_id"] and "etag" in t   # what a client needs to PATCH it natively
    assert t["type"] == "task" and t["priority"] == "high" and t["status"] == {"category": "open", "name": "open"}
    assert t["project"] == {"id": "pr_acme", "key": "ACME", "name": "Acme Care", "space_id": WS, "capabilities": CODE}
    k = by["ticket:tk_1"]
    assert k["type"] == "ticket" and k["key"] == "ACME-1" and k["priority"] == "urgent"
    assert k["deep_link"] == f"brain://work/{WS}/tickets/tk_1" and k["project"]["name"] == "Acme Care"
    assert by["ticket:tk_3"]["status"] == {"category": "review", "name": "review"}


def test_a_space_that_does_not_answer_is_named_not_fatal(client, world):
    d = _get(client, world)
    assert d["partial"] == [{"space_id": WS2, "error": "upstream.error"}]
    assert d["tasks_available"] is True and d["total"] == len(d["items"]) and not d["truncated"]


def test_filter_by_type(client, world):
    assert {i["type"] for i in _get(client, world, type="task")["items"]} == {"task"}
    assert {i["type"] for i in _get(client, world, type="ticket")["items"]} == {"ticket"}
    assert client.get("/v1/items?type=bug", headers=world.h).status_code == 422
    assert client.get("/v1/items?status=zzz", headers=world.h).status_code == 422
    assert client.get("/v1/items?due=soon", headers=world.h).json()["error"]["code"] == "items.bad_due"


def test_filter_by_project_by_id_or_key_and_only_asks_its_space(client, world):
    for p in ("pr_acme", "acme"):
        d = _get(client, world, project=p)
        assert {i["title"] for i in d["items"]} == {"Bozza contratto", "Login lento", "Report mensile", "Nuovo logo"}
    assert world.seen["tickets"][-1]["project"] == "pr_acme"
    # a base project (no code base): tasks only, tickets are not even asked
    n = len(world.seen["tickets"])
    d = _get(client, world, project="pr_home")
    assert [i["title"] for i in d["items"]] == ["Ordine del giorno"] and d["partial"] == []
    assert len(world.seen["tickets"]) == n
    assert _get(client, world, project="pr_home", type="ticket")["items"] == []
    assert client.get("/v1/items?project=pr_nope", headers=world.h).status_code == 503   # WS2 down: cannot prove it is absent


def test_filter_by_due_and_assignee_and_status(client, world, monkeypatch):
    monkeypatch.setattr(build, "datetime", _FrozenDT)
    assert [i["title"] for i in _get(client, world, due="overdue")["items"]] == ["Bozza contratto"]
    assert {i["title"] for i in _get(client, world, due="none")["items"]} == {"Comprare il pane", "Nuovo logo"}
    assert {i["title"] for i in _get(client, world, due="2026-12-01..2026-12-05")["items"]} == {"Login lento"}
    me = {i["title"] for i in _get(client, world, assignee="me")["items"]}
    assert "Login lento" in me and "Nuovo logo" not in me and "Comprare il pane" in me
    assert {i["title"] for i in _get(client, world, assignee="finn")["items"]} == {"Nuovo logo"}
    assert {i["title"] for i in _get(client, world, status="done", type="task")["items"]} == {"Gia fatto"}
    assert "Gia fatto" in {i["title"] for i in _get(client, world, status="all")["items"]}
    assert {i["title"] for i in _get(client, world, q="pane")["items"]} == {"Comprare il pane"}


def test_a_project_the_person_lost_is_flagged_not_dropped(client, world, fake):
    world.store.task("Comprare il pane").project_id = "pr_gone"
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/projects"] = lambda r: httpx.Response(200, json={"projects": []})
    row = next(i for i in _get(client, world, type="task")["items"] if i["title"] == "Comprare il pane")
    assert row["project"] is None and row["project_missing"] is True
    # while a space is down we cannot say it is gone
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/projects"] = lambda r: httpx.Response(500, json={})
    row = next(i for i in _get(client, world, type="task")["items"] if i["title"] == "Comprare il pane")
    assert row["project"] is None and "project_missing" not in row


def test_no_task_store_is_an_answer_not_an_error(client, fake, monkeypatch):
    from assist.tasks import resolve
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")

    async def none(uid):
        return resolve.Resolved(None, "", "not_linked")
    monkeypatch.setattr(resolve, "resolve", none)
    fake.routes["GET mem0/v1/internal/spaces"] = _spaces
    for s in (PERS, WS, WS2):
        fake.routes[f"GET mem0/v1/internal/spaces/{s}/projects"] = lambda r: httpx.Response(200, json={"projects": []})
        fake.routes[f"GET mem0/v1/internal/spaces/{s}/tickets"] = lambda r: httpx.Response(200, json={"tickets": [_tk(1, "Solo ticket")]})
    d = client.get("/v1/items", headers=_tok(fake)).json()
    assert d["tasks_available"] is False and [i["title"] for i in d["items"]] == ["Solo ticket"] * 2


def test_needs_a_token_and_internal_route_needs_the_service_token(client, world):
    assert client.get("/v1/items").status_code == 401
    assert client.get("/v1/internal/items?user_id=erin").status_code == 401
    d = client.get("/v1/internal/items?user_id=erin&type=task&project=pr_acme", headers=IH).json()
    assert [i["title"] for i in d["items"]] == ["Bozza contratto"]
    assert client.get("/v1/internal/items?user_id=Bad%20User", headers=IH).status_code == 422


def test_projects_for_the_picker(client, world):
    d = client.get("/v1/items/projects", headers=world.h).json()
    assert [(p["key"], p["capabilities"]["tickets"]) for p in d["projects"]] == [("ACME", True), ("HOME", False)]
    assert d["partial"] == [WS2]                      # archived ones are not offered


# ── project on a task ────────────────────────────────────────────────────────

def _patch(client, w, task, **body):
    return client.patch(f"/v1/tasks/lists/inbox/tasks/{task.id}", headers=w.h, json=body)


def test_assign_and_clear_a_project(client, world):
    t = world.store.task("Comprare il pane")
    r = _patch(client, world, t, project_id="pr_acme")
    assert r.status_code == 200 and r.json()["project_id"] == "pr_acme"
    assert world.store.task("Comprare il pane").project_id == "pr_acme"
    r = _patch(client, world, t, project_id=None)
    assert r.status_code == 200 and r.json()["project_id"] is None


def test_a_project_the_person_cannot_see_is_refused_like_an_unknown_one(client, world, fake):
    _up(fake)
    t = world.store.task("Comprare il pane")
    for pid in ("pr_other_company", "pr_old"):                   # unknown, archived
        r = _patch(client, world, t, project_id=pid)
        assert r.status_code == 422 and r.json()["error"]["code"] == "tasks.project_not_found"
    assert _patch(client, world, t, project_id="bad id!").status_code == 422
    assert world.store.task("Comprare il pane").project_id is None


def test_create_with_a_project_and_via_mem0_internal_route(client, world, fake):
    _up(fake)
    r = client.post("/v1/tasks", headers=world.h, json={"title": "Nuova", "project_id": "pr_home"})
    assert r.status_code == 201 and r.json()["project_id"] == "pr_home"
    assert client.post("/v1/tasks", headers=world.h, json={"title": "X", "project_id": "pr_zzz"}).status_code == 422
    r = client.post("/v1/internal/tasks?user_id=erin", headers=IH, json={"title": "Da mem0", "project_id": "pr_acme"})
    assert r.status_code == 201 and r.json()["project_id"] == "pr_acme"
    ref = r.json()["id"]
    assert client.patch(f"/v1/internal/tasks/{ref}?user_id=erin", headers=IH, json={"project_id": None}).json()["project_id"] is None


def test_a_task_of_a_shared_list_stays_personal(client, world, monkeypatch):
    async def info(ctx, list_id):
        return TaskList(id="inbox", name="Inbox", shared_out=True, key="k1")
    monkeypatch.setattr(shared, "list_info", info)
    r = _patch(client, world, world.store.task("Comprare il pane"), project_id="pr_acme")
    assert r.status_code == 422 and r.json()["error"]["code"] == "tasks.project_shared_list"


def test_mem0_unreachable_is_503_not_a_wrong_answer(client, world, fake):
    fake.routes["GET mem0/v1/internal/spaces"] = lambda r: httpx.Response(500, json={})
    r = _patch(client, world, world.store.task("Comprare il pane"), project_id="pr_acme")
    assert r.status_code == 503 and r.json()["error"]["code"] == "tasks.project_unavailable"


# ── X-ERI-PROJECT on the VTODO ───────────────────────────────────────────────

def _cal(task):
    cal, _ = vtodo.new_calendar("uid-0001-abcdef")
    return vtodo.apply(cal, task, ROME)


def test_vtodo_round_trip_of_the_project():
    t = Task(id="a.ics", list_id="L", title="Bozza", uid="uid-0001-abcdef", project_id="pr_acme")
    cal = _cal(t)
    text = ical.serialize(cal)
    assert "X-ERI-PROJECT:pr_acme" in text
    back = vtodo.to_task(ical.parse(text), list_id="L", task_id="a.ics", etag=None, tz=ROME)
    assert back.project_id == "pr_acme"
    # clearing removes the property; other clients' X- properties survive both ways
    cal.sub("VTODO").set_text("X-OTHER-APP", "keep me")
    cleared = apply_changes(back, clean_changes({"project_id": None}, ROME, create=False))
    cal = vtodo.apply(ical.parse(ical.serialize(cal)), cleared, ROME, fields={"project_id"})
    out = ical.serialize(cal)
    assert "X-ERI-PROJECT" not in out and "X-OTHER-APP:keep me" in out
    assert vtodo.to_task(ical.parse(out), list_id="L", task_id="a.ics", etag=None, tz=ROME).project_id is None


def test_a_vtodo_without_the_property_reads_as_no_project():
    t = vtodo.to_task(ical.parse(__import__("fake_caldav").APPLE_REMINDER), list_id="L", task_id="a", etag=None, tz=ROME)
    assert t.project_id is None


def test_updating_other_fields_does_not_touch_the_project():
    t = Task(id="a", list_id="L", title="Bozza", uid="uid-0001-abcdef", project_id="pr_acme")
    cal = _cal(t)
    new = apply_changes(t, {"title": "Bozza 2"})
    out = ical.serialize(vtodo.apply(cal, new, ROME, fields={"title"}))
    assert "X-ERI-PROJECT:pr_acme" in out and "SUMMARY:Bozza 2" in out


def test_clean_changes_validates_the_project_id():
    assert clean_changes({"project_id": " pr_a "}, ROME, create=False) == {"project_id": "pr_a"}
    assert clean_changes({"project_id": ""}, ROME, create=False) == {"project_id": None}
    for bad in (12, "a b", "x" * 65, ["a"]):
        with pytest.raises(ApiError):
            clean_changes({"project_id": bad}, ROME, create=False)


def test_internal_projects_route_for_mem0(client, world):
    d = client.get("/v1/internal/items/projects?user_id=erin", headers=IH).json()
    assert [p["key"] for p in d["projects"]] == ["ACME", "HOME"]
    assert client.get("/v1/internal/items/projects?user_id=erin").status_code == 401
