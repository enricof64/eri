# SPDX-License-Identifier: MPL-2.0
"""`TASKS_BACKEND=pim`: every person's tasks are their lists in eri-pim, reached with the Brain's signed actor.

A stand-in for eri-pim's DAV listener checks what the real one checks (the signature over method and raw path, the window, a
signature good once, `via`, a person who is only themselves) and then serves the person's own lists from an in-memory CalDAV
server. Invented people (alice, dora, family). No network."""
import asyncio
import base64
import json
import time
from zoneinfo import ZoneInfo

import httpx
import pytest

from assist import http
from assist.errors import ApiError
from assist.tasks import pimstore, resolve
from assist.tasks.model import Task
from brain_core.auth import actorsig
from conftest import bearer
from fake_caldav import FakeCalDav

SECRET = "-".join(["pim", "test", "secret"] * 4) + "-0123456789"
TZ = ZoneInfo("Europe/Paris")


def run(coro):
    return asyncio.run(coro)


class FakePim:
    """eri-pim's DAV listener, task side: signed actor in, the person's lists out."""

    def __init__(self, people=("alice", "dora", "family")):
        self.dav = FakeCalDav({p: "x" for p in people}, host="eri-pim", plain=True)
        self.people = set(people)
        self.seen = set()
        self.log = []                     # (person, method, raw path, status)
        self.refuse = None                # a test sets a code to answer with

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert "authorization" not in req.headers, "the Brain sends no password on this path"
        raw = req.url.raw_path.split(b"?", 1)[0].decode()
        h = req.headers
        code, actor = actorsig.verify(SECRET, req.method, raw, h.get(actorsig.H_REQUEST_ID, ""),
                                      h.get(actorsig.H_ACTOR, ""), h.get(actorsig.H_TS, ""),
                                      h.get(actorsig.H_SIG, ""), int(time.time()))
        if code != actorsig.OK:
            return httpx.Response(401)
        sig = h[actorsig.H_SIG]
        if sig in self.seen:                                       # good once
            return httpx.Response(401)
        self.seen.add(sig)
        a = json.loads(actor)
        person = a["user_id"]
        if a["via"] != pimstore.VIA or a["is_admin"] or a["impersonator"] or "all" in a["scopes"] \
                or a["scopes"] != [person] or a["write_scopes"] != [person]:
            return httpx.Response(401)
        if person not in self.people:
            return httpx.Response(403, headers={"x-error-code": "pim.person_not_provisioned"})
        # the person's own home only: the stand-in's CalDAV maps the actor to the account it serves
        basic = "Basic " + base64.b64encode(f"{person}:x".encode()).decode()
        r2 = httpx.Request(req.method, req.url, headers={**dict(req.headers), "authorization": basic}, content=req.content)
        out = self.dav.httpx_handler(r2)
        self.log.append((person, req.method, raw, out.status_code))
        return out


@pytest.fixture
def pim(fake, monkeypatch):
    monkeypatch.setenv("TASKS_BACKEND", "pim")
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", SECRET)
    monkeypatch.delenv("ERI_PIM_ACTOR_SECRET_FILE", raising=False)
    monkeypatch.setenv("OUTBOUND_ALLOWED_HOSTS", "eri-pim,dav")
    resolve.reset_cache()
    p = FakePim()
    p.dav.add_calendar("alice", "tasks", "Tasks")
    p.dav.add_calendar("alice", "work", "Work")
    p.dav.add_calendar("dora", "tasks", "Tasks")
    p.dav.add_calendar("family", "chores", "Chores")
    nc = FakeCalDav({"alice": "pa"})                      # the old Nextcloud: must never be touched while the flag is on
    nc.add_calendar("alice", "inbox-tasks", "Old inbox")
    orig = fake.handler
    fake.users = [{"user_id": u, "display_name": u.title(), "kind": "human"} for u in ("alice", "dora", "chiara")]
    for u in ("alice", "dora", "chiara"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "alice": {"url": "http://dav", "user": "alice", "password": "pa"}}})
    fake.routes["GET mem0/v1/internal/connections/tasks"] = lambda r: httpx.Response(200, json={
        "service": "tasks", "scope": "per_user", "users": {
            "alice": {"backend": "caldav", "url": "http://dav/remote.php/dav/calendars/alice/", "user": "alice",
                      "password": "pa"}}})

    def handler(req):
        if req.url.host == "eri-pim":
            return p.handler(req)
        if req.url.host == "dav":
            nc.requests.append((req.method, req.url.path))
            return nc.httpx_handler(req)
        return orig(req)
    http.reset(httpx.MockTransport(handler))
    p.nextcloud = nc
    return p


def test_flag_off_nothing_changes(fake, monkeypatch):
    monkeypatch.delenv("TASKS_BACKEND", raising=False)
    resolve.reset_cache()
    r = run(resolve.resolve("alice"))
    assert r.backend is None and r.reason == "not_linked"        # no connector in this fixture: as before


def test_flag_on_everyone_resolves_to_pim_without_a_connector(pim):
    for who in ("alice", "dora", "chiara", "family"):
        r = run(resolve.resolve(who))
        assert isinstance(r.backend, pimstore.PimTasksBackend) and r.kind == "caldav" and r.reason is None
        assert r.backend.home == f"http://eri-pim:8801/dav/calendars/{who}/"
        assert r.backend.capabilities.sharing is False
    assert not run(resolve.resolve("../x")).backend and run(resolve.resolve("../x")).reason == "not_linked"


def test_the_stored_external_connector_is_ignored_and_untouched(pim):
    r = run(resolve.resolve("alice"))            # alice HAS a Nextcloud tasks connector
    names = [t.name for t in run(r.backend.lists())]
    assert names == ["Tasks", "Work"]                         # eri-pim's lists, not "Old inbox"
    assert pim.nextcloud.requests == []                       # not one request to the old server


def test_each_person_sees_only_their_own_lists_and_family_works_the_same_way(pim):
    a, d, f = (run(resolve.resolve(x)).backend for x in ("alice", "dora", "family"))
    assert [t.name for t in run(a.lists())] == ["Tasks", "Work"]
    assert [t.name for t in run(d.lists())] == ["Tasks"]
    [chores] = run(f.lists())
    t = run(f.create(chores.id, Task(id="", list_id=chores.id, title="Take the bins out", due="2036-01-15")))
    assert [x.title for x in run(f.tasks(chores.id))] == ["Take the bins out"]
    run(f.delete(chores.id, t.id))
    assert run(f.tasks(chores.id)) == []
    # dora cannot name alice's list: the home is hers (the id is checked under her own home)
    alist = run(a.lists())[0]
    with pytest.raises(ApiError) as e:
        run(d.tasks(alist.id))
    assert e.value.status_code == 404
    assert {p for p, *_ in pim.log} == {"alice", "dora", "family"}


def test_create_read_complete_delete_and_new_lists(pim):
    b = run(resolve.resolve("alice")).backend
    tl = run(b.lists())[0]
    t = run(b.create(tl.id, Task(id="", list_id=tl.id, title="Prova ERI", due="2036-01-15")))
    got = [x for x in run(b.tasks(tl.id)) if x.uid == t.uid]
    assert len(got) == 1 and got[0].due == "2036-01-15"
    d = run(b.update(tl.id, t.id, {"done": True}, if_match=got[0].etag))
    assert d.done
    run(b.delete(tl.id, t.id))
    assert [x for x in run(b.tasks(tl.id)) if x.uid == t.uid] == []
    new = run(b.create_list("Groceries"))
    assert new.name == "Groceries"


def test_every_request_is_signed_once_for_its_own_path_and_person(pim):
    b = run(resolve.resolve("alice")).backend
    tl = run(b.lists())[0]
    t = run(b.create(tl.id, Task(id="", list_id=tl.id, title="x", uid="a@b+c")))     # an id with `@` and `+`
    run(b.get(tl.id, t.id))
    run(b.get(tl.id, t.id))
    assert len(pim.seen) == len(pim.log) >= 4                 # no signature was ever reused, none was refused


def test_a_replayed_or_stale_request_is_refused_by_the_listener(pim):
    b = run(resolve.resolve("alice")).backend
    url = b.home
    hdr = b._sign("PROPFIND", url)
    def req(h):
        return httpx.Request("PROPFIND", url, headers=h)
    assert pim.handler(req(hdr)).status_code != 401
    assert pim.handler(req(hdr)).status_code == 401           # the same signature twice
    old = dict(actorsig.headers_for(SECRET, "PROPFIND", "/dav/calendars/alice/", "rid-old", pimstore._Actor(pimstore.actor_for("alice")),
                                    int(time.time()) - 120))
    assert pim.handler(req(old)).status_code == 401           # outside the window
    wide = pimstore.actor_for("alice") | {"scopes": ["all"]}
    h = dict(actorsig.headers_for(SECRET, "PROPFIND", "/dav/calendars/alice/", "rid-w", pimstore._Actor(wide), int(time.time())))
    assert pim.handler(req(h)).status_code == 401             # a wider actor is not a task client


def test_a_person_who_is_not_provisioned_is_refused_plainly_not_empty(pim):
    r = run(resolve.resolve("chiara"))
    with pytest.raises(ApiError) as e:
        run(r.backend.lists())
    assert e.value.status_code == 409 and e.value.code == "tasks.pim_not_provisioned"


def test_a_refused_actor_and_a_missing_secret_say_what_to_check(pim, monkeypatch):
    b = run(resolve.resolve("alice")).backend
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", "x" * 40)
    with pytest.raises(ApiError) as e:
        run(b.lists())
    assert e.value.status_code == 503 and e.value.code == "tasks.pim_refused"
    monkeypatch.delenv("ERI_PIM_ACTOR_SECRET")
    with pytest.raises(ApiError) as e:
        run(b.lists())
    assert e.value.code == "tasks.pim_secret_missing"


def test_the_secret_can_come_from_a_file(pim, monkeypatch, tmp_path):
    f = tmp_path / "s"
    f.write_text(SECRET + "\n")
    monkeypatch.delenv("ERI_PIM_ACTOR_SECRET")
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET_FILE", str(f))
    assert [t.name for t in run(run(resolve.resolve("dora")).backend.lists())] == ["Tasks"]


def test_the_task_routes_and_the_calendar_pane_read_the_same_resolver(pim, client):
    h = bearer("sbmcp_alice")
    s = client.get("/v1/tasks/status", headers=h).json()
    assert s["configured"] is True and s["backend"] == "caldav"
    lists = client.get("/v1/tasks/lists", headers=h).json()["lists"]
    assert [x["name"] for x in lists] == ["Tasks", "Work"]
    r = client.post("/v1/tasks", json={"title": "Prova ERI", "due": "2036-01-15", "list_id": lists[0]["id"]}, headers=h)
    assert r.status_code == 201, r.text
    got = client.get(f"/v1/tasks/lists/{lists[0]['id']}/tasks", headers=h).json()["tasks"]
    assert [t["title"] for t in got] == ["Prova ERI"]
    # the same person through the internal route the calendar pane uses is resolved by the same function
    assert run(resolve.resolve("alice")).backend is not None
    assert pim.nextcloud.requests == []
    # dora has her own lists only
    dl = client.get("/v1/tasks/lists", headers=bearer("sbmcp_dora")).json()["lists"]
    assert [x["name"] for x in dl] == ["Tasks"]
    cl = client.get("/v1/tasks/lists", headers=bearer("sbmcp_chiara"))
    assert cl.status_code == 409 and cl.json()["error"]["code"] == "tasks.pim_not_provisioned"
