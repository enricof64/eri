# SPDX-License-Identifier: MPL-2.0
"""Sharing one note on the `files` provider (SPEC 1001, N3). The Files server is a fake that keeps file-level grants. Fictional people."""
from __future__ import annotations

import httpx
import pytest

from conftest import bearer
from fake_files_api import BASE, FakeFiles
from notes_mem0 import Mem0Notes

from assist import docstores, http, notes_backend, notes_files, share_eri
from assist import notes as notes_mod

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
NOW = 1_800_000_000


@pytest.fixture
def env(fake, client, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}, {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {}})
    mem0 = Mem0Notes(clock=lambda: NOW)
    mem0.store.choice_set("alice", "files", NOW, only_if_absent=False)
    ff = FakeFiles({"notes": "alice", "bob-notes": "bob"}, tokens={"session-of-alice": "alice", "session-of-bob": "bob"})
    orig = fake.handler
    monkeypatch.setenv("NOTES_FILES_URL", BASE)
    monkeypatch.setattr(share_eri, "session_token", lambda principal: f"session-of-{principal.user_id}")
    monkeypatch.setattr(notes_files, "clock", lambda: NOW)
    monkeypatch.setattr(notes_mod, "notes_push", type("P", (), {"changed": staticmethod(lambda *a: None)}))
    docstores.reset_cache()
    notes_backend.reset_cache()
    notes_files.reset()
    http.reset(httpx.MockTransport(lambda req: ff.handle(req) if req.url.host == "files.example"
                                   else mem0.handle(req) if mem0.owns(req) else orig(req)))

    class E:
        pass
    e = E()
    e.client, e.ff, e.mem0 = client, ff, mem0
    yield e
    docstores.reset_cache()
    notes_backend.reset_cache()
    notes_files.reset()


def make(env, content="Kitchen plan\n- tiles", **kw):
    r = env.client.post("/v1/notes", json={"content": content, **kw}, headers=A)
    assert r.status_code == 201, r.text
    return r.json()


def test_the_owner_shares_a_note_and_the_recipient_reads_it_alone(env):
    n = make(env, category="Home")
    other = make(env, content="Private\nsecret")
    r = env.client.post(f"/v1/notes/{n['id']}/shares", json={"member": "bob", "role": "read"}, headers=A)
    assert r.status_code == 200 and r.json() == {"note": n["id"], "member": "bob", "role": "read"}
    got = env.client.get("/v1/notes/shared", headers=B).json()["notes"]
    assert len(got) == 1                                    # only that note: nothing else of the owner's space
    s = got[0]
    assert s["title"] == "Kitchen plan" and s["content"] == "Kitchen plan\n- tiles" and s["owner"] == "alice"
    assert s["role"] == "read" and s["readonly"] is True and s["category"] == "Home"
    assert "Private" not in str(got) and other["id"] != n["id"]
    one = env.client.get(f"/v1/notes/shared/{s['uid']}", headers=B)
    assert one.status_code == 200 and one.json()["content"] == "Kitchen plan\n- tiles"


def test_the_attachments_folder_gets_the_same_role_so_a_later_picture_is_shared_too(env):
    n = make(env)
    env.client.post(f"/v1/notes/{n['id']}/shares", json={"member": "bob", "role": "write"}, headers=A)
    att = env.ff.node("notes", f"_attachments/{n['id']}")
    md = env.ff.node("notes", "Inbox/Kitchen plan.md")
    assert env.ff.members[att.uid] == {"bob": "write"} and env.ff.members[md.uid] == {"bob": "write"}
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
    env.client.post(f"/v1/notes/{n['id']}/attachments", files={"file": ("a.png", png, "image/png")}, headers=A)
    pic = next(iter(att.kids.values()))
    assert env.ff._granted(pic, "bob")                      # inherited from the folder


def test_who_has_it_and_stop_sharing_is_idempotent(env):
    n = make(env)
    env.client.post(f"/v1/notes/{n['id']}/shares", json={"member": "bob", "role": "read"}, headers=A)
    assert env.client.get(f"/v1/notes/{n['id']}/shares", headers=A).json()["members"] == [{"member": "bob", "role": "read"}]
    assert env.client.delete(f"/v1/notes/{n['id']}/shares/bob", headers=A).status_code == 204
    assert env.client.delete(f"/v1/notes/{n['id']}/shares/bob", headers=A).status_code == 204
    assert env.client.get("/v1/notes/shared", headers=B).json()["notes"] == []
    assert env.client.get(f"/v1/notes/{n['id']}/shares", headers=A).json()["members"] == []


def test_a_note_that_is_not_shared_is_a_404_for_everybody_else(env):
    n = make(env)
    uid = env.ff.node("notes", "Inbox/Kitchen plan.md").uid
    assert env.client.get(f"/v1/notes/shared/{uid}", headers=B).status_code == 404
    assert env.client.get(f"/v1/notes/shared/{'0' * 32}", headers=B).status_code == 404


def test_a_person_not_on_files_cannot_share(env):
    env.mem0.store.choices["alice"] = {"backend": "internal", "since": NOW}
    notes_backend.reset_cache()
    r = env.client.post("/v1/notes", json={"content": "x"}, headers=A)
    assert r.status_code == 201
    r = env.client.post(f"/v1/notes/{r.json()['id']}/shares", json={"member": "bob", "role": "read"}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "notes.files_only"


def test_a_note_is_not_shared_with_yourself_and_the_role_is_checked(env):
    n = make(env)
    assert env.client.post(f"/v1/notes/{n['id']}/shares", json={"member": "alice", "role": "read"}, headers=A).status_code == 422
    assert env.client.post(f"/v1/notes/{n['id']}/shares", json={"member": "bob", "role": "admin"}, headers=A).status_code == 422
    assert env.client.post("/v1/notes/999/shares", json={"member": "bob", "role": "read"}, headers=A).status_code == 404


def test_the_recipient_can_still_use_their_own_notes_route(env):
    n = make(env)
    env.client.post(f"/v1/notes/{n['id']}/shares", json={"member": "bob", "role": "read"}, headers=A)
    # `shared` must not shadow the numeric id route
    assert env.client.get(f"/v1/notes/{n['id']}", headers=A).status_code == 200


def test_unshare_refuses_a_member_that_is_not_a_scope_name(env):
    n = make(env)
    for bad in ("%2e%2e", "-x", "a" * 65, "a%2Fb"):
        r = env.client.delete(f"/v1/notes/{n['id']}/shares/{bad}", headers=A)
        assert r.status_code in (404, 422), (bad, r.status_code)
        assert not [x for x in env.ff.log if x[0] == "DELETE"], bad          # nothing was sent to Files
    assert env.client.delete(f"/v1/notes/{n['id']}/shares/bob", headers=A).status_code == 204


def test_member_pattern_rejects_dot_names():
    from assist.notes_share import MEMBER_RE
    assert not any(MEMBER_RE.match(x) for x in ("..", ".", "", "-x", "a/b", "a" * 65))
    assert MEMBER_RE.match("family") and MEMBER_RE.match("bob.smith-2")
