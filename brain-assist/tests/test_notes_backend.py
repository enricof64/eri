# SPDX-License-Identifier: MPL-2.0
"""Which store a person's notes are in (SPEC §243): the selector never loses a person's notes.

The contract says a note missing from the list was deleted, so a selector that
put a person on an empty store would make every phone drop its notes. These
tests pin the cases that could: a connector that goes away or arrives later, a
lookup that fails, a eri-brain-api that does not have the routes yet.
Fictional users only.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from conftest import bearer
from fake_notes import FakeNotes
from notes_mem0 import Mem0Notes

from assist import docstores, http, notes_backend

A, B, T = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_team")
NC_ALICE = {"alice": {"url": "http://nc", "user": "alice-nc", "password": "pw"}}
NC_BOB = {"bob": {"url": "http://nc", "user": "bob-nc", "password": "pw"}}


class World:
    def __init__(self, fake, monkeypatch):
        self.fake = fake
        self.users = dict(NC_ALICE)
        self.registry_status = 200
        self.mem0_notes_down = None          # None | an HTTP status the notes routes answer
        self.choice_put_down = False         # the first-use record cannot be written
        self.nc = FakeNotes()
        self.mem0 = Mem0Notes(personal={"alice", "bob"})
        fake.users = [
            {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["team"]},
            {"user_id": "bob", "display_name": "Bob", "kind": "human"},
            {"user_id": "team", "display_name": "Team", "kind": "shared"},
        ]
        for tok, who, allowed in (("sbmcp_alice", "alice", ["alice", "team"]), ("sbmcp_bob", "bob", ["bob"]),
                                  ("sbmcp_team", "team", ["team"])):
            fake.add_token(tok, who, allowed, name=f"app-{who}")
        monkeypatch.setenv("NEXTCLOUD_FALLBACK_ROOTS", "team=Shared Team")
        self.notes_cfg = {}                  # the `notes` connector (SPEC §989): {user: {"backend": ...}}
        fake.routes["GET mem0/v1/internal/connections/nextcloud"] = self._connections
        fake.routes["GET mem0/v1/internal/connections/notes"] = lambda r: httpx.Response(
            200, json={"service": "notes", "scope": "per_user", "users": self.notes_cfg})
        orig = fake.handler

        def handler(req):
            if req.url.host == "nc":
                return self.nc.httpx_handler(req)
            if self.mem0.owns(req):
                if self.choice_put_down and req.method == "PUT" and req.url.path.endswith("/choice"):
                    return httpx.Response(500, json={"detail": "x"})
                if self.mem0_notes_down is not None:
                    return httpx.Response(self.mem0_notes_down, json={"detail": "x"})
                return self.mem0.handle(req)
            return orig(req)
        http.reset(httpx.MockTransport(handler))
        docstores.reset_cache()
        notes_backend.reset_cache()

    def _connections(self, req):
        if self.registry_status != 200:
            return httpx.Response(self.registry_status, json={"detail": "down"})
        return httpx.Response(200, json={"service": "nextcloud", "scope": "per_user", "users": self.users})

    def refresh(self):
        docstores.reset_cache()
        notes_backend.reset_cache()

    def record(self, user):
        return self.mem0.store.choice_get(user)


@pytest.fixture
def w(fake, client, monkeypatch):
    world = World(fake, monkeypatch)
    yield world
    docstores.reset_cache()
    notes_backend.reset_cache()


def status(client, headers):
    return client.get("/v1/notes/status", headers=headers)


def test_first_use_records_the_store_of_each_person(client, w):
    assert w.record("alice") is None and w.record("bob") is None
    assert status(client, A).json()["backend"] == "nextcloud"
    assert status(client, B).json()["backend"] == "internal"
    assert w.record("alice")["backend"] == "nextcloud" and w.record("bob")["backend"] == "internal"
    assert w.record("team") is None                                  # a shared account is never recorded


def test_a_person_who_links_nextcloud_later_stays_on_their_own_store_until_migrated(client, w):
    n = client.post("/v1/notes", json={"content": "Mine\nbefore Nextcloud"}, headers=B).json()
    w.users.update(NC_BOB)
    w.refresh()
    s = status(client, B).json()
    assert s["backend"] == "internal" and s["migration_available"] is True and s["configured"] is True
    got = client.get("/v1/notes", headers=B).json()["notes"]
    assert [x["id"] for x in got] == [n["id"]]                      # the same notes, not Nextcloud's
    assert w.nc.requests == []                                       # Nextcloud was never asked
    assert w.record("bob")["backend"] == "internal"


def test_a_vanished_connector_never_becomes_an_empty_internal_store(client, w):
    w.nc.add("Old", "Old\nnote")
    assert len(client.get("/v1/notes", headers=A).json()["notes"]) == 1
    del w.users["alice"]
    w.refresh()
    s = status(client, A).json()
    assert s["configured"] is False and s["reason"] == "nextcloud_unlinked" and s["backend"] is None
    for call in (lambda: client.get("/v1/notes", headers=A),
                 lambda: client.post("/v1/notes", json={"content": "x"}, headers=A),
                 lambda: client.get("/v1/notes/trash", headers=A)):
        r = call()
        assert r.status_code == 503 and r.json()["error"]["code"] == "notes.not_configured"
    assert w.record("alice")["backend"] == "nextcloud"               # the record is not rewritten
    assert w.mem0.store.rows == {}                                   # nothing was created on the other side
    w.users.update(NC_ALICE)                                         # …and linking again just works
    w.refresh()
    assert len(client.get("/v1/notes", headers=A).json()["notes"]) == 1


def test_an_unreadable_connector_registry_is_an_error_not_not_linked(client, w):
    w.registry_status = 500
    for h in (A, B):
        r = client.get("/v1/notes", headers=h)
        assert r.status_code == 503 and r.json()["error"]["code"] == "notes.unavailable"
        assert status(client, h).status_code == 503
    assert w.record("alice") is None and w.record("bob") is None     # nothing was recorded on a guess
    assert w.mem0.store.rows == {}
    w.registry_status = 200                                          # the failure was not cached as «nobody linked»
    assert client.get("/v1/notes", headers=A).status_code == 200
    assert w.record("alice")["backend"] == "nextcloud"


def test_a_person_recorded_on_nextcloud_is_safe_when_the_registry_blinks(client, w):
    client.get("/v1/notes", headers=A)
    w.registry_status = 502
    w.refresh()
    assert client.get("/v1/notes", headers=A).status_code == 503
    assert w.record("alice")["backend"] == "nextcloud"


def test_an_unreachable_notes_store_is_a_503(client, w):
    w.mem0_notes_down = 500
    for h in (A, B):
        r = client.get("/v1/notes", headers=h)
        assert r.status_code == 503 and r.json()["error"]["code"] == "notes.unavailable"
    w.mem0_notes_down = None
    assert client.get("/v1/notes", headers=B).status_code == 200


def test_a_mem0_without_the_notes_routes_keeps_nextcloud_people_on_nextcloud(client, w):
    """Deploy order: brain-assist may be updated before eri-brain-api. 404 = no record to contradict."""
    w.mem0_notes_down = 404
    w.nc.add("Kept", "Kept\nnote")
    assert [n["title"] for n in client.get("/v1/notes", headers=A).json()["notes"]] == ["Kept"]
    assert status(client, A).json()["backend"] == "nextcloud"
    r = client.get("/v1/notes", headers=B)                           # no connector, nowhere to put them yet
    assert r.status_code == 503 and r.json()["error"]["code"] == "notes.unavailable"


def test_a_shared_account_has_no_notes(client, w):
    s = status(client, T).json()
    assert s["configured"] is False and s["reason"] == "shared_account"
    assert client.get("/v1/notes", headers=T).status_code == 503


def test_the_choice_is_cached_briefly_not_asked_per_request(client, w):
    client.get("/v1/notes", headers=B)
    client.get("/v1/notes", headers=B)
    n = sum(1 for m, path, _ in w.mem0.requests if path.endswith("/choice") and m == "GET")
    assert n == 1


SP = {"X-Brain-Notes-Scope": "space"}          # a client that ASKS for the space's notes


def _space(scope="w-abcdefgh", writable=(), selected=False):
    from types import SimpleNamespace
    from assist.auth import Principal
    return Principal(user_id=scope, scopes=(scope,), token_name="t", declared_scope=scope, writable=tuple(writable),
                     space=SimpleNamespace(id="ws_01", scope_id=scope, selected=selected))


def test_a_work_space_with_its_own_nextcloud_keeps_its_notes_there_and_creates_nothing(w):
    w.users = {"w-abcdefgh": {"url": "http://nc", "user": "space-nc", "password": "pw"}}
    docstores.reset_cache()
    b = _ask(_space())
    assert b.kind is None and b.reason == "work_space"
    assert w.mem0.store.rows == {} and w.mem0.store.choices["w-abcdefgh"]["backend"] == "nextcloud"
    assert notes_backend.unavailable(b).status_code == 503


def _ask(p):
    notes_backend.SPACE_NOTES.set(True)
    return asyncio.run(notes_backend.resolve(p))


def test_a_work_space_without_nextcloud_gets_the_internal_store_under_its_scope(w):
    b = _ask(_space(writable=("w-abcdefgh",)))
    assert (b.kind, b.space, b.read_only, b.reason) == ("internal", True, False, None)
    ro = _ask(_space())                                                  # may read the space, not write it
    assert (ro.kind, ro.read_only) == ("internal", True)
    assert w.mem0.store.choices["w-abcdefgh"]["backend"] == "internal"   # written once, like a person's
    # a member limited to some projects has none: the store is space-wide, not filtered by project
    none = _ask(_space(selected=True))
    assert none.kind is None and none.reason == "space_project_scope"


def test_the_connector_lookup_is_cached_briefly_and_a_failure_is_not(client, w):
    def n():
        return sum(1 for c in w.fake.calls if c.url.path == "/v1/internal/connections/nextcloud")
    client.get("/v1/notes", headers=A)
    client.get("/v1/notes", headers=A)
    client.get("/v1/notes/status", headers=A)
    assert n() == 1
    docstores.reset_cache()
    notes_backend.reset_cache()
    w.registry_status = 500
    assert client.get("/v1/notes", headers=A).status_code == 503
    assert client.get("/v1/notes", headers=A).status_code == 503
    w.registry_status = 200
    assert client.get("/v1/notes", headers=A).status_code == 200


def test_a_connector_holder_is_served_even_when_the_first_record_cannot_be_written(client, w):
    w.choice_put_down = True
    w.nc.add("Kept", "Kept\nnote")
    assert [n["title"] for n in client.get("/v1/notes", headers=A).json()["notes"]] == ["Kept"]
    assert w.record("alice") is None                                   # not recorded: retried on the next request
    r = client.get("/v1/notes", headers=B)                             # without a connector the record IS the store
    assert r.status_code == 503 and r.json()["error"]["code"] == "notes.unavailable"
    w.choice_put_down = False
    notes_backend.reset_cache()
    assert client.get("/v1/notes", headers=A).status_code == 200 and w.record("alice")["backend"] == "nextcloud"


def test_a_good_answer_stands_in_for_a_few_minutes_while_mem0_restarts(client, w, monkeypatch):
    import time as _t
    from types import SimpleNamespace
    clock = {"t": _t.time()}
    fake_time = SimpleNamespace(time=lambda: clock["t"])
    monkeypatch.setattr(docstores, "time", fake_time)
    monkeypatch.setattr(notes_backend, "time", fake_time)
    w.nc.add("Kept", "Kept\nnote")
    assert client.get("/v1/notes", headers=A).status_code == 200
    w.registry_status = 500
    w.mem0_notes_down = 500
    clock["t"] += 120                          # the 30 s caches expired, eri-brain-api is still restarting
    assert [n["title"] for n in client.get("/v1/notes", headers=A).json()["notes"]] == ["Kept"]
    clock["t"] += 600                          # …but not forever
    r = client.get("/v1/notes", headers=A)
    assert r.status_code == 503 and r.json()["error"]["code"] == "notes.unavailable"


def test_opening_the_app_before_linking_nextcloud_does_not_trap_the_person(client, w):
    assert status(client, B).json()["backend"] == "internal"            # recorded on first use, nothing written
    w.nc.add("From Nextcloud", "From Nextcloud\nold note")
    w.users.update({"bob": {"url": "http://nc", "user": "alice-nc", "password": "pw"}})
    w.refresh()
    s = status(client, B).json()
    assert s["backend"] == "nextcloud" and s["migration_available"] is False
    assert [n["title"] for n in client.get("/v1/notes", headers=B).json()["notes"]] == ["From Nextcloud"]
    assert w.record("bob")["backend"] == "nextcloud"


def test_a_person_with_anything_internal_stays_internal_even_if_it_is_only_in_the_trash(client, w):
    n = client.post("/v1/notes", json={"content": "Mine\nbefore"}, headers=B).json()
    client.delete(f"/v1/notes/{n['id']}", headers=B)
    w.users.update({"bob": {"url": "http://nc", "user": "alice-nc", "password": "pw"}})
    w.refresh()
    s = status(client, B).json()
    assert s["backend"] == "internal" and s["migration_available"] is True
    assert len(client.get("/v1/notes/trash", headers=B).json()["items"]) == 1


@pytest.fixture
def as_space(client):
    """Run requests as a work-space principal (the space's scope as the user), built directly."""
    from assist.auth import require_principal
    from assist.main import app

    def use(p):
        app.dependency_overrides[require_principal] = lambda: p
    yield use
    app.dependency_overrides.pop(require_principal, None)


def test_a_work_spaces_notes_are_its_own_and_only_a_writer_changes_them(client, w, as_space):
    """SPEC §989: the space's scope owns the notes of its projects (no Nextcloud needed); personal notes never leak in."""
    mine = client.post("/v1/notes", json={"content": "Personal\nmine"}, headers=B).json()
    as_space(_space(writable=("w-abcdefgh",)))
    made = client.post("/v1/notes", json={"content": "Kickoff\nnotes", "category": "Acme/Meetings"}, headers=SP)
    assert made.status_code == 201, made.text
    assert [(r["owner"], r["title"]) for r in w.mem0.store.rows.values() if r["owner"] == "w-abcdefgh"] == [
        ("w-abcdefgh", "Kickoff")]
    assert [n["title"] for n in client.get("/v1/notes", headers=SP).json()["notes"]] == ["Kickoff"]       # not Bob's
    assert client.get(f"/v1/notes/{mine['id']}", headers=SP).status_code == 404                # nor by id
    assert client.get("/v1/notes/categories", headers=SP).json()["categories"] == [{"name": "Acme/Meetings", "count": 1}]
    s = client.get("/v1/notes/status", headers=SP).json()
    assert s["backend"] == "internal" and s["space"] is True and s["read_only"] is False
    # a member who may read the space but not write it
    as_space(_space())
    assert client.get("/v1/notes", headers=SP).status_code == 200
    for r in (client.post("/v1/notes", json={"content": "x"}, headers=SP),
              client.put(f"/v1/notes/{made.json()['id']}", json={"content": "x"}, headers=SP),
              client.delete(f"/v1/notes/{made.json()['id']}", headers=SP),
              client.delete("/v1/notes/trash", headers=SP)):
        assert r.status_code == 403 and r.json()["error"]["code"] == "notes.read_only", r.text
    assert client.get("/v1/notes/status", headers=SP).json()["read_only"] is True


def test_a_client_in_a_work_space_that_did_not_ask_for_its_notes_gets_the_old_503(client, w, as_space):
    """The apps send `X-Brain-Space` on almost every request while a work space is open. A notes client answered
    with the space's (empty) list would drop its personal notes: a note missing from the list is a deleted note."""
    as_space(_space(writable=("w-abcdefgh",)))
    for r in (client.get("/v1/notes"), client.post("/v1/notes", json={"content": "x"}),
              client.get("/v1/notes/categories"), client.get("/v1/notes/export")):
        assert r.status_code in (503, 409), (r.request.url, r.text)
    st = client.get("/v1/notes/status").json()
    assert st["configured"] is False and st["reason"] == "work_space"
    assert w.mem0.store.rows == {} and w.mem0.store.choices == {}            # nothing written, nothing recorded


def test_a_space_s_store_is_recorded_and_unlinking_nextcloud_never_flips_it(client, w, as_space):
    w.users = {"w-abcdefgh": {"url": "http://nc", "user": "space-nc", "password": "pw"}}
    docstores.reset_cache()
    as_space(_space(writable=("w-abcdefgh",)))
    assert client.get("/v1/notes/status", headers=SP).json()["reason"] == "work_space"      # Nextcloud Notes, recorded
    assert w.mem0.store.choices["w-abcdefgh"]["backend"] == "nextcloud"
    w.users = {}
    w.refresh()
    st = client.get("/v1/notes/status", headers=SP).json()
    assert st["configured"] is False and st["backend"] is None                              # not an empty internal store
    assert client.get("/v1/notes", headers=SP).status_code == 503


def test_the_store_refuses_an_owner_that_is_neither_a_person_nor_a_space(w):
    r = w.mem0.client.get("/v1/internal/notes", params={"user_id": "team"}, headers={"Authorization": "Bearer svc"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "notes.personal_only"
    ok = w.mem0.client.get("/v1/internal/notes", params={"user_id": "w-abcdefgh"}, headers={"Authorization": "Bearer svc"})
    assert ok.status_code == 200


def test_the_notes_connector_decides_only_the_first_record(client, w):
    w.notes_cfg = {"alice": {"backend": "internal"}, "bob": {"backend": "nextcloud-notes"}}
    w.users.update(NC_BOB)
    w.refresh()
    a, b = status(client, A).json(), status(client, B).json()
    assert (a["backend"], b["backend"]) == ("internal", "nextcloud")            # asked for, though the default was the other
    assert a["desired"] == "internal" and b["desired"] == "nextcloud"           # `nextcloud-notes` is the same slug
    assert w.record("alice")["backend"] == "internal" and w.record("bob")["backend"] == "nextcloud"
    # changing their mind later moves NOTHING: it points at the migration (once there are notes to lose)
    assert client.post("/v1/notes", json={"content": "Kept\nnote"}, headers=A).status_code == 201
    w.notes_cfg = {"alice": {"backend": "nextcloud"}, "bob": {"backend": "internal"}}
    w.refresh()
    a, b = status(client, A).json(), status(client, B).json()
    assert (a["backend"], b["backend"]) == ("internal", "nextcloud")
    assert (a["migration_to"], b["migration_to"]) == ("nextcloud", "internal")
    assert w.record("alice")["backend"] == "internal" and w.record("bob")["backend"] == "nextcloud"


def test_asking_for_nextcloud_notes_without_a_nextcloud_records_nothing(client, w):
    w.notes_cfg = {"bob": {"backend": "nextcloud"}}
    w.refresh()
    s = status(client, B).json()
    assert s["configured"] is False and s["reason"] == "nextcloud_unlinked" and s["desired"] == "nextcloud"
    assert w.record("bob") is None                                                # nothing recorded: linking later just works
    assert client.get("/v1/notes", headers=B).status_code == 503


def test_an_explicit_internal_choice_is_not_followed_onto_a_connector_that_appears(client, w):
    w.notes_cfg = {"bob": {"backend": "internal"}}
    assert status(client, B).json()["backend"] == "internal"                      # opened ERI Note, wrote nothing
    w.users.update(NC_BOB)
    w.refresh()
    s = status(client, B).json()
    assert s["backend"] == "internal" and w.record("bob")["backend"] == "internal"   # the auto rule would have followed
    assert s["migration_available"] is True


def test_an_unknown_or_unavailable_choice_reads_as_auto(client, w):
    w.notes_cfg = {"alice": {"backend": "webdav-markdown"}, "bob": {"backend": "evernote"}}
    w.refresh()
    assert status(client, A).json()["backend"] == "nextcloud" and status(client, B).json()["backend"] == "internal"
