# SPDX-License-Identifier: MPL-2.0
"""SPEC §36.9.1: changes made OUTSIDE ERI on shared lists (Nextcloud web,
Tasks.org/DAVx5, Apple Reminders) — detected with WebDAV sync, told apart
from ERI's own writes, attributed through Nextcloud's Activity app (or «da
un'altra app»), notified like ERI's own changes — and ERI Task's own push
registration (`app="tasks"`); with none, nothing is sent (no Second Brain fallback).

Same fictional household as test_tasks_shared.py (`home` in conftest.py:
fake Nextcloud, no network).
"""
import json
import time

import httpx

from test_tasks_shared import A, B, _household, _lists, run

from assist import push
from assist.tasks import external, shared


def vtodo(uid, title, done=False, extra=""):
    st = "STATUS:COMPLETED\r\nCOMPLETED:20261013T090000Z\r\n" if done else "STATUS:NEEDS-ACTION\r\n"
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:+//IDN tasks.org//android-140000//EN\r\n"
            f"BEGIN:VTODO\r\nUID:{uid}\r\nDTSTAMP:20261013T080000Z\r\nSUMMARY:{title}\r\n{st}{extra}"
            "END:VTODO\r\nEND:VCALENDAR\r\n")


def _casa(client, home, notify_for=("alice", "bob")):
    out = _household(client)                      # Alice owns «Casa», shared with Bob
    key = out["list"]["key"]
    for u in notify_for:
        shared.set_notify(u, key, True)
    cal = next(c for c in home.server.cals if c.name == "Casa")
    assert run(external.poll()) == {"lists": 1, "changes": 0}        # baseline
    return out["list"], cal


def _poll():
    return run(external.poll())


# ── detection: sync-token diffing ───────────────────────────────────────────

def test_sync_token_diffing_added_completed_changed_deleted(client, home):
    casa, cal = _casa(client, home)
    reqs = len(home.server.requests)
    assert _poll()["changes"] == 0                         # ctag unchanged: no REPORT at all
    assert not [r for r in home.server.requests[reqs:] if r[0] == "REPORT"]

    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte"))
    found = run(external.poll_list(*_owner_view(cal)))
    assert [(c.kind, c.title, c.actor) for c in found] == [("added", "Latte", "bob")]
    # incremental: the REPORT carried the token of the previous pass
    st = shared._rows("SELECT token FROM task_ext_state")[0]
    assert st["token"] == f"http://sabre.io/ns/sync/{cal.ctag}"

    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte", done=True))
    home.server.client_write("bob", cal, "pane.ics", vtodo("u-pane", "Pane"))
    kinds = sorted((c.kind, c.title) for c in run(external.poll_list(*_owner_view(cal))))
    assert kinds == [("added", "Pane"), ("completed", "Latte")]

    home.server.client_write("bob", cal, "pane.ics", vtodo("u-pane", "Pane integrale"))
    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte"))     # reopened
    got = {c.title: c for c in run(external.poll_list(*_owner_view(cal)))}
    assert got["Pane integrale"].kind == "changed" and got["Latte"].kind == "changed" and got["Latte"].reopened

    home.server.client_delete("bob", cal, "pane.ics")
    assert [(c.kind, c.title) for c in run(external.poll_list(*_owner_view(cal)))] == [("deleted", "Pane integrale")]


def test_forgotten_sync_token_falls_back_to_a_full_listing(client, home):
    casa, cal = _casa(client, home)
    home.server.client_write("bob", cal, "a.ics", vtodo("u-a", "A"))
    home.server.client_write("bob", cal, "b.ics", vtodo("u-b", "B"))
    _poll()
    home.server.client_delete("bob", cal, "a.ics")
    cal.forgot_before = cal.ctag + 1                       # the server forgot every token
    found = run(external.poll_list(*_owner_view(cal)))
    assert [(c.kind, c.title) for c in found] == [("deleted", "A")]


def test_first_pass_is_a_baseline(client, home):
    out = _household(client)
    cal = next(c for c in home.server.cals if c.name == "Casa")
    home.server.client_write("bob", cal, "old.ics", vtodo("u-old", "Vecchio"))
    shared.set_notify("alice", out["list"]["key"], True)
    assert _poll()["changes"] == 0                          # existed before the watcher: not news
    run(shared.sweep(time.time() + 1000))
    assert home.pushes["alice"] == []


# ── ERI's own writes are not «external» ─────────────────────────────────────

def test_eri_writes_are_not_notified_twice(client, home):
    casa, cal = _casa(client, home)
    t = client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Latte"}).json()
    assert len(home.pushes["bob"]) == 1                    # ERI's own notification (after_write)
    bid = _lists(client, B)["Casa"]["id"]
    client.patch(f"/v1/tasks/lists/{bid}/tasks/{t['id']}", headers=B, json={"title": "Latte intero"})
    client.patch(f"/v1/tasks/lists/{bid}/tasks/{t['id']}", headers=B, json={"done": True})
    assert _poll()["changes"] == 0                          # all ERI's: absorbed, not news
    # ERI's delete: «Bob ha eliminato …» once, from the route
    assert client.delete(f"/v1/tasks/lists/{bid}/tasks/{t['id']}", headers=B).status_code == 204
    assert _poll()["changes"] == 0
    run(shared.sweep(time.time() + 1000))
    bodies = "\n".join(p["body"] for p in home.pushes["alice"])
    assert "Bob ha completato «Latte intero»" in bodies and "Bob ha eliminato «Latte intero»" in bodies
    assert "altra app" not in bodies
    assert len(home.pushes["bob"]) == 1

    # the same task changed afterwards by another client IS external
    t2 = client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Uova"}).json()
    ics = cal.objects[t2["id"]][1]
    home.server.client_write("bob", cal, t2["id"], ics.replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED"),
                             verb="solved")
    found = run(external.poll_list(*_owner_view(cal)))
    assert [(c.kind, c.actor) for c in found] == [("completed", "bob")]


def test_note_eri_write_dedupe_is_by_name_and_etag():
    external.note_eri_write("x.ics", '"abc"')
    assert external.is_eri_write("x.ics", "abc") and external.is_eri_write("x.ics", 'W/"abc"')
    assert not external.is_eri_write("x.ics", '"def"') and not external.is_eri_write("y.ics", '"abc"')
    assert not external.is_eri_write("x.ics", None)
    external.note_eri_write("x.ics", None)
    assert external.is_eri_write("x.ics", None)


# ── attribution ─────────────────────────────────────────────────────────────

def test_attribution_reaches_the_apps_through_the_ctag(client, home):
    casa, cal = _casa(client, home)
    s0 = client.get("/v1/tasks/sync", headers=A).json()
    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte"))
    # Alice's phone pulls BEFORE the watcher ran: the task, nobody known yet
    known = ",".join(f"{x['id']}:{x['ctag']}" for x in s0["lists"])
    s1 = client.get("/v1/tasks/sync", headers=A, params={"known": known}).json()
    t = s1["changed"][casa["id"]][0]
    assert t["created_by"] is None and t["created_ext"] is False
    _poll()
    # the attribution version moved the ctag: the phone pulls the list again
    known = ",".join(f"{x['id']}:{x['ctag']}" for x in s1["lists"])
    s2 = client.get("/v1/tasks/sync", headers=A, params={"known": known}).json()
    assert casa["id"] in s2["changed"]
    t = s2["changed"][casa["id"]][0]
    assert t["created_by"] == "bob" and not t["created_ext"]
    assert next(x for x in s2["lists"] if x["id"] == casa["id"])["ctag"].endswith("~eri1")
    # and the VTODO was NOT rewritten by ERI (no etag churn)
    assert "X-ERI" not in cal.objects["latte.ics"][1]
    # Bob's view, completed in Apple Reminders by Bob
    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte", done=True))
    _poll()
    bid = _lists(client, B)["Casa"]["id"]
    got = client.get(f"/v1/tasks/lists/{bid}/tasks", headers=B).json()["tasks"][0]
    assert got["completed_by"] == "bob" and got["created_by"] == "bob"
    # an X-ERI-CREATED-BY written by ERI wins over the sidecar
    t2 = client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Pane"}).json()
    assert t2["created_by"] == "alice"


def test_activity_mapping_fixture():
    """The OCS shape of Nextcloud's dav activity provider (filter `calendar_todo`)."""
    seen_by_owner = {
        "activity_id": 42701, "app": "dav", "type": "calendar_todo", "user": "nc-bob",
        "affecteduser": "nc-alice", "subject": "Bob solved to-do Latte in list Casa",
        "subject_rich": ["{actor} solved to-do {todo} in list {calendar}", {
            "actor": {"type": "user", "id": "nc-bob", "name": "Bob"},
            "calendar": {"type": "calendar", "id": "11", "name": "Casa"},
            "todo": {"type": "calendar-todo", "id": "6A9E0C2D-0B5A", "name": "Latte"}}],
        "object_type": "calendar", "object_id": 11, "datetime": "2026-10-13T09:13:23+00:00"}
    assert external.todo_uid(seen_by_owner) == "6A9E0C2D-0B5A"
    assert external.actor_of(seen_by_owner) == "nc-bob"
    mine = {"activity_id": 42702, "type": "calendar_todo", "user": "nc-alice",
            "subject_rich": ["You created to-do {todo} in list {calendar}", {
                "calendar": {"type": "calendar", "id": "11", "name": "Casa"},
                "todo": {"type": "calendar-todo", "id": "u2", "name": "Pane"}}]}
    assert external.actor_of(mine) == "nc-alice" and external.todo_uid(mine) == "u2"
    assert external.todo_uid({"subject_rich": ["x", {}]}) is None


def test_fallback_another_app_when_activity_is_off(client, home):
    casa, cal = _casa(client, home)
    home.server.activity_enabled = False
    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte"))
    found = run(external.poll_list(*_owner_view(cal)))
    assert [(c.kind, c.actor) for c in found] == [("added", None)]       # never a guessed person
    t = client.get(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A).json()["tasks"][0]
    assert t["created_by"] is None and t["created_ext"] is True
    # unknown actor: every member who opted in hears it, actor or not
    run(shared.sweep(time.time() + 1000))
    assert home.pushes["alice"][-1]["body"] == "«Latte» aggiunto da un'altra app"
    assert home.pushes["bob"][-1]["body"] == "«Latte» aggiunto da un'altra app"
    # the assistant's tools say it the same way
    from assist.tasks import tools
    from assist.tasks.model import Task
    tt = Task(id="x", list_id="l", title="Latte", created_ext=True)
    assert "(aggiunto da un'altra app)" in tools.line(tt, names={}, me="alice")


def test_fallback_another_app_for_an_account_that_is_nobody_here(client, home):
    casa, cal = _casa(client, home)
    # Carol has a Nextcloud account but did not link it here: not a person of this install's map
    cal.shares["carol"] = True
    home.server.client_write("carol", cal, "latte.ics", vtodo("u-latte", "Latte"))
    found = run(external.poll_list(*_owner_view(cal)))
    assert [(c.kind, c.actor) for c in found] == [("added", None)]


# ── notifications ───────────────────────────────────────────────────────────

def test_external_changes_notify_the_others_never_the_actor(client, home):
    casa, cal = _casa(client, home, notify_for=("alice", "bob"))
    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte"))
    _poll()
    assert home.pushes["bob"] == []                        # Bob did it (Tasks.org): never told
    p = home.pushes["alice"][0]
    assert p["body"] == "Bob ha aggiunto «Latte»" and p["title"] == "Lista «Casa»"
    assert p["deep_link"] == f"brain://tasks/list/{casa['key']}/task/u-latte"
    # batched: a title edit is not news; completion + deletion go together after the window
    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte intero"))
    home.server.client_write("bob", cal, "pane.ics", vtodo("u-pane", "Pane"))
    _poll()
    home.server.client_write("bob", cal, "pane.ics", vtodo("u-pane", "Pane", done=True))
    _poll()
    home.server.client_delete("bob", cal, "latte.ics")
    _poll()
    assert len(home.pushes["alice"]) == 1
    run(shared.sweep(time.time() + 301))
    assert len(home.pushes["alice"]) == 2
    assert home.pushes["alice"][1]["body"] == ("Bob ha aggiunto «Pane»\nBob ha completato «Pane»\n"
                                               "Bob ha eliminato «Latte intero»")
    assert home.pushes["alice"][1]["deep_link"] == f"brain://tasks/list/{casa['key']}"
    # opt-in: Dave is not a member; nobody but the members ever hears anything
    assert home.pushes["dave"] == [] and home.pushes["carol"] == []


def test_opt_in_per_list_for_external_changes(client, home):
    casa, cal = _casa(client, home, notify_for=())
    home.server.client_write("bob", cal, "latte.ics", vtodo("u-latte", "Latte"))
    _poll()
    run(shared.sweep(time.time() + 1000))
    assert home.pushes["alice"] == []


# ── ERI Task's own push channel ─────────────────────────────────────────────

def _regs(tmp_path, *regs):
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": list(regs)}))
    push.reset()


def _reg(user, app, ep):
    return {"user_id": user, "device_id": f"d-{user}", "instance": "", "endpoint": f"https://ntfy.example.com/{ep}?up=1",
            "updated": 1, "created": 1, **({"app": app} if app else {})}


def test_shared_list_push_goes_to_eri_task_and_never_to_second_brain(client, home, fake, tmp_path):
    seen = []
    fake.routes["POST ntfy.example.com/upalicetasks"] = lambda r: (seen.append(json.loads(r.content)), httpx.Response(200))[1]
    _regs(tmp_path, _reg("alice", None, "upalice"), _reg("alice", "tasks", "upalicetasks"),
          _reg("bob", None, "upbob"), _reg("dave", "tasks", "updavetasks"))
    casa, cal = _casa(client, home, notify_for=("alice", "bob"))
    client.post(f"/v1/tasks/lists/{_lists(client, B)['Casa']['id']}/tasks", headers=B, json={"title": "Latte"})
    # Alice has ERI Task registered: it goes there, not to Second Brain
    assert len(seen) == 1 and seen[0]["app"] == "tasks" and home.pushes["alice"] == []
    assert seen[0]["deep_link"].startswith(f"brain://tasks/list/{casa['key']}/task/")
    sent = shared._rows("SELECT * FROM task_notify_sent WHERE recipient='alice'")[0]
    assert sent["ok"] == 1
    # Bob has only Second Brain: ERI Task owns these alerts, so nothing is shown in ERI Brain instead
    client.post(f"/v1/tasks/lists/{casa['id']}/tasks", headers=A, json={"title": "Pane"})
    assert home.pushes["bob"] == []
    # own route only: Dave's ERI Task registration never receives Casa's news
    assert not [c for c in fake.calls if c.url.path == "/updavetasks"]


def test_push_registration_for_eri_task(client, fake, tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    push.reset()
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    h = {"Authorization": "Bearer sbmcp_alice"}
    r = client.post("/v1/app/push/register", headers=h, json={
        "endpoint": "https://ntfy.example.com/upBrainT?up=1", "device_id": "phone-1"})
    assert r.status_code == 200
    r = client.post("/v1/app/push/register", headers=h, json={
        "endpoint": "https://ntfy.example.com/upTasksT?up=1", "device_id": "phone-1", "app": "eri-task"})
    assert r.status_code == 200 and r.json()["registration"]["app"] == "tasks" and r.json()["replaced"] == 0
    apps = sorted(x["app"] for x in client.get("/v1/app/push/register", headers=h).json()["registrations"])
    assert apps == ["brain", "tasks"]
    assert client.get("/v1/app/push/status", headers=h,
                      params={"device_id": "phone-1", "app": "tasks"}).json()["registered"]
    r = client.request("DELETE", "/v1/app/push/register", headers=h, json={"device_id": "phone-1", "app": "tasks"})
    assert r.json()["removed"] == 1
    push.reset()


def test_target_app_for_task_links():
    from assist import notify
    assert notify.target_app({"deep_link": "brain://tasks/list/abc"}, "tasks:shared") == "tasks"
    assert push.norm_app("eri-task") == push.norm_app("ERI_TASK") == "tasks"


def test_deep_link_shapes():
    rows = [{"uid": "u1", "kind": "added"}, {"uid": "u1", "kind": "completed"}]
    assert shared.deep_link("k1", rows) == "brain://tasks/list/k1/task/u1"
    assert shared.deep_link("k1", rows + [{"uid": "u2", "kind": "added"}]) == "brain://tasks/list/k1"
    assert shared.deep_link("k1", [{"uid": "u1", "kind": "deleted"}]) == "brain://tasks/list/k1"
    assert shared.deep_link("k1", [{"uid": "a/b c", "kind": "added"}]) == "brain://tasks/list/k1/task/a%2Fb%20c"


# ── helpers ─────────────────────────────────────────────────────────────────

def _owner_view(cal):
    """(ctx, list) of the calendar as its owner sees it, fresh."""
    from assist.tasks import service

    async def go():
        ctx = await service.for_user(cal.owner)
        tl = next(t for t in await ctx.backend.lists() if t.base_uri == cal.uri)
        return ctx, tl
    return run(go())
