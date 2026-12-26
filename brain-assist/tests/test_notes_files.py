# SPDX-License-Identifier: MPL-2.0
"""The `files` notes provider and the move to it (SPEC 1001, N1 and N2). Fictional people and notes only.

`test_notes_contract.py` runs the whole public contract against this provider; this file pins what is specific to it: the layout of the
space, who may write, what an outside change does, the record that is never written on first use, and the migration (dry run, idempotence,
a space that already holds a copy)."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from conftest import bearer
from fake_files_api import BASE, FakeFiles
from notes_mem0 import Mem0Notes

from assist import docstores, http, notes_backend, notes_files, notes_migrate, notes_to_files, share_eri
from assist import notes as notes_mod

A = bearer("sbmcp_alice")
NOW = 1_800_000_000


def run(c):
    return asyncio.run(c)


@pytest.fixture
def env(fake, client, monkeypatch):
    clock = {"t": NOW}
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {}})
    mem0 = Mem0Notes(clock=lambda: clock["t"])
    ff = FakeFiles({"notes": "alice"})
    orig = fake.handler
    monkeypatch.setenv("NOTES_FILES_URL", BASE)
    monkeypatch.setattr(share_eri, "session_token", lambda principal: "session-of-alice")
    monkeypatch.setattr(notes_files, "clock", lambda: clock["t"])
    monkeypatch.setattr(notes_mod, "notes_push", type("P", (), {"changed": staticmethod(lambda *a: None)}))
    docstores.reset_cache()
    notes_backend.reset_cache()
    notes_files.reset()
    http.reset(httpx.MockTransport(lambda req: ff.handle(req) if req.url.host == "files.example"
                                   else mem0.handle(req) if mem0.owns(req) else orig(req)))

    class E:
        pass
    e = E()
    e.clock, e.mem0, e.ff, e.client = clock, mem0, ff, client

    def on_files():
        mem0.store.choice_set("alice", "files", NOW, only_if_absent=False)
        notes_backend.reset_cache()
    e.on_files = on_files
    e.post = lambda **kw: client.post("/v1/notes", json=kw, headers=A)
    yield e
    docstores.reset_cache()
    notes_backend.reset_cache()
    notes_files.reset()


def listed(e):
    return {n["id"]: n for n in e.client.get("/v1/notes", headers=A).json()["notes"]}


# ── the record is never written on first use ────────────────────────────────────────────────

def test_a_first_use_never_records_files_even_when_the_connector_asks_for_it(env, monkeypatch):
    async def want_files(user):
        return "files"
    monkeypatch.setattr(notes_backend, "desired", want_files)
    d = env.client.get("/v1/notes/status", headers=A).json()
    assert d["backend"] == "internal" and d["migration_to"] == "files"
    assert env.mem0.store.choice_get("alice")["backend"] == "internal"


def test_the_provider_is_listed_and_flags_what_it_cannot_do(env):
    p = {x["slug"]: x for x in env.client.get("/v1/notes/status", headers=A).json()["providers"]}
    assert p["files"]["available"] is True and p["files"]["capabilities"]["rag"] is False


# ── the layout of the space ─────────────────────────────────────────────────────────────────

def test_a_note_is_a_markdown_file_with_its_id_in_the_front_matter(env):
    env.on_files()
    n = env.post(content="Groceries\n- milk", category="Home/Kitchen", favorite=True).json()
    env.post(content="Loose thought").json()
    files = env.ff.tree_files("notes")
    body = files["Home/Kitchen/Groceries.md"].decode()
    assert body.startswith("---\n") and f"eri_id: {n['id']}" in body and "favorite: true" in body and 'category: "Home/Kitchen"' in body
    assert body.endswith("Groceries\n- milk")
    assert "Inbox/Loose thought.md" in files
    assert json.loads(files[".eri-notes.json"])["next_id"] == n["id"] + 2


def test_a_title_that_is_taken_gets_a_suffix_and_keeps_its_own_id(env):
    env.on_files()
    a = env.post(content="Same", title="Plan").json()
    b = env.post(content="Other", title="Plan").json()
    files = env.ff.tree_files("notes")
    assert "Inbox/Plan.md" in files and "Inbox/Plan-2.md" in files and a["id"] != b["id"]


def test_attachments_live_in_a_visible_folder_and_links_are_relative_in_the_file(env):
    env.on_files()
    n = env.post(content="Photo", category="Trips").json()
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
    r = env.client.post(f"/v1/notes/{n['id']}/attachments", files={"file": ("a.png", png, "image/png")}, headers=A)
    assert r.status_code == 201, r.text
    path = r.json()["path"]
    assert path.startswith(f".attachments.{n['id']}/")
    env.client.put(f"/v1/notes/{n['id']}", json={"content": f"Photo\n![]({path})"}, headers=A)
    files = env.ff.tree_files("notes")
    name = path.split("/")[1]
    assert files[f"_attachments/{n['id']}/{name}"] == png
    assert f"![](../_attachments/{n['id']}/{name})".encode() in files["Trips/Photo.md"]
    assert env.client.get(f"/v1/notes/{n['id']}", headers=A).json()["content"] == f"Photo\n![]({path})"


def test_a_rename_moves_the_file_and_keeps_its_uid(env):
    env.on_files()
    n = env.post(content="Draft\nx", category="Work").json()
    uid = env.ff.node("notes", "Work/Draft.md").uid
    r = env.client.put(f"/v1/notes/{n['id']}", json={"title": "Final", "category": "Archive/2026"}, headers=A)
    assert r.status_code == 200
    assert env.ff.node("notes", "Work/Draft.md") is None
    assert env.ff.node("notes", "Archive/2026/Final.md").uid == uid


def test_delete_goes_to_the_trash_folder_and_restore_brings_it_back_under_the_same_id(env):
    env.on_files()
    n = env.post(content="Keep me", category="Misc").json()
    assert env.client.delete(f"/v1/notes/{n['id']}", headers=A).status_code == 204
    assert f".eri-trash/{n['id']}.md" in env.ff.tree_files("notes") and n["id"] not in listed(env)
    item = env.client.get("/v1/notes/trash", headers=A).json()["items"][0]["id"]
    assert env.client.post(f"/v1/notes/trash/{item}/restore", headers=A).status_code == 200
    assert "Misc/Keep me.md" in env.ff.tree_files("notes") and n["id"] in listed(env)


def test_an_id_is_never_handed_out_twice_even_after_a_purge(env):
    env.on_files()
    a = env.post(content="One").json()
    env.client.delete(f"/v1/notes/{a['id']}", headers=A)
    item = env.client.get("/v1/notes/trash", headers=A).json()["items"][0]["id"]
    assert env.client.delete(f"/v1/notes/trash/{item}", headers=A).status_code == 200
    notes_files.reset()
    b = env.post(content="Two").json()
    assert b["id"] > a["id"]


# ── what happens outside ────────────────────────────────────────────────────────────────────

def test_an_edit_made_elsewhere_shows_up_through_the_changes_feed(env):
    env.on_files()
    n = env.post(content="Title\nold").json()
    assert listed(env)[n["id"]]["content"] == "Title\nold"
    node = env.ff.node("notes", "Inbox/Title.md")
    env.ff.write("notes", "Inbox/Title.md", node.data.replace(b"old", b"new"))
    assert env.client.get(f"/v1/notes/{n['id']}", headers=A).json()["content"] == "Title\nnew"


def test_a_save_over_a_file_changed_meanwhile_is_a_412_with_the_current_note(env):
    env.on_files()
    n = env.post(content="Title\nold").json()
    etag = env.client.get(f"/v1/notes/{n['id']}", headers=A).json()["etag"]
    node = env.ff.node("notes", "Inbox/Title.md")
    env.ff.write("notes", "Inbox/Title.md", node.data.replace(b"old", b"theirs"))
    r = env.client.put(f"/v1/notes/{n['id']}", json={"content": "Title\nmine"}, headers={**A, "If-Match": f'"{etag}"'})
    assert r.status_code == 412 and r.json()["note"]["content"] == "Title\ntheirs"


def test_the_breaker_refuses_a_rescan_that_drops_most_notes(env, monkeypatch):
    env.on_files()
    for i in range(10):
        env.post(content=f"Note {i}", category="Bulk")
    assert len(listed(env)) == 10
    ix = notes_files._INDEX["alice"]
    for node in list(env.ff.node("notes", "Bulk").kids.values()):
        env.ff.remove("notes", f"Bulk/{node.name}")
    ix.at = 0
    r = env.client.get("/v1/notes", headers=A)
    assert r.status_code == 502 and r.json()["error"]["code"] == "notes.provider_error"      # a failure, never an empty list
    assert len(ix.live()) == 10                                      # the index was not changed


# ── N2: the move ────────────────────────────────────────────────────────────────────────────

def seed(env, notes):
    """Notes in the internal store, through the real routes (the person is on `internal`)."""
    out = []
    for kw in notes:
        r = env.post(**kw)
        assert r.status_code == 201, r.text
        out.append(r.json())
    return out


def test_dry_run_writes_nothing_and_says_what_it_would_do(env):
    a, b = seed(env, [dict(content="Alpha\nbody", category="Home"), dict(content="Beta\nbody")])
    before = dict(env.ff.tree_files("notes"))
    rep = run(notes_migrate.run("alice", "files", apply=False, log=lambda *_: None))
    assert rep["apply"] is False and rep["notes"] == 2 and rep["created"] == 2 and rep["switched"] is False
    assert env.ff.tree_files("notes") == before
    assert env.mem0.store.choice_get("alice")["backend"] == "internal"


def test_apply_keeps_the_ids_switches_the_record_and_is_idempotent(env):
    a, b = seed(env, [dict(content="Alpha\nbody", category="Home"), dict(content="Beta\nbody")])
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
    env.client.post(f"/v1/notes/{a['id']}/attachments", files={"file": ("a.png", png, "image/png")}, headers=A)
    rep = run(notes_migrate.run("alice", "files", apply=True, log=lambda *_: None))
    assert rep["created"] == 2 and rep["files"] == 1 and rep["switched"] is True and not rep["errors"]
    assert env.mem0.store.choice_get("alice")["backend"] == "files"
    notes_backend.reset_cache()
    got = listed(env)
    assert set(got) == {a["id"], b["id"]} and got[a["id"]]["category"] == "Home" and got[a["id"]]["content"] == "Alpha\nbody"
    assert any(k.startswith(f"_attachments/{a['id']}/") for k in env.ff.tree_files("notes"))
    # a new note after the move gets a fresh id
    n = env.post(content="Gamma").json()
    assert n["id"] > max(a["id"], b["id"])
    # the second run refuses: they are on files now
    with pytest.raises(SystemExit):
        run(notes_migrate.run("alice", "files", apply=True, log=lambda *_: None))


def test_a_rerun_after_a_partial_run_adds_only_what_is_missing(env):
    a, b = seed(env, [dict(content="Alpha\nbody"), dict(content="Beta\nbody")])
    env.ff.write("notes", "Inbox/Alpha.md", notes_files.render({**a, "updated": NOW, "id": a["id"]}))     # a first, interrupted run left this
    rep = run(notes_migrate.run("alice", "files", apply=True, log=lambda *_: None))
    assert rep["already"] == 1 and rep["created"] == 1 and not rep["errors"]
    assert len([k for k in env.ff.tree_files("notes") if k.startswith("Inbox/")]) == 2


def test_a_space_that_already_holds_a_copy_is_adopted_not_duplicated(env):
    a, b, c = seed(env, [dict(content="Alpha\nbody", category="Home"), dict(content="Beta\nsame text"), dict(content="Gamma\nmine")])
    # the space already holds a copy of the old folder: no `eri_id` anywhere
    env.ff.write("notes", "Home/Alpha.md", b"Alpha\nbody")                              # same path, same text -> adopted
    env.ff.write("notes", "Misc/renamed beta.md", b"Beta\nsame text")                   # another name, same text -> adopted
    env.ff.write("notes", "Inbox/Gamma.md", b"Gamma\nsomebody else's version")          # same path, different text -> never touched
    env.ff.write("notes", "Stray/orphan.md", b"nobody asked for me")                    # claimed by nobody
    uid = env.ff.node("notes", "Home/Alpha.md").uid
    rep = run(notes_migrate.run("alice", "files", apply=True, log=lambda *_: None))
    assert rep["adopted"] == 2 and rep["created"] == 1 and rep["path_taken"] == [c["id"]] and rep["unclaimed"] == ["Inbox/Gamma.md", "Stray/orphan.md"] and not rep["errors"]
    files = env.ff.tree_files("notes")
    assert env.ff.node("notes", "Home/Alpha.md").uid == uid and f"eri_id: {a['id']}".encode() in files["Home/Alpha.md"]
    assert files["Inbox/Gamma.md"] == b"Gamma\nsomebody else's version" and "Inbox/Gamma-2.md" in files
    assert files["Stray/orphan.md"] == b"nobody asked for me"
    notes_backend.reset_cache()
    assert set(listed(env)) == {a["id"], b["id"], c["id"]}


def test_a_failure_leaves_the_record_where_it_was(env):
    seed(env, [dict(content="Alpha\nbody")])
    orig = notes_files.Service._write

    async def boom(self, row, **kw):
        raise notes_files.NoteError(502, "notes.provider_error", "down")
    notes_files.Service._write = boom
    try:
        rep = run(notes_migrate.run("alice", "files", apply=True, log=lambda *_: None))
    finally:
        notes_files.Service._write = orig
    assert rep["errors"] and rep["switched"] is False
    assert env.mem0.store.choice_get("alice")["backend"] == "internal"


def test_archive_old_is_opt_in(env):
    seed(env, [dict(content="Alpha\nbody")])
    rep = run(notes_migrate.run("alice", "files", apply=True, log=lambda *_: None))
    assert rep["archived"] == 0 and len(env.mem0.store.live("alice")) == 1


def test_files_with_no_id_are_taken_in_only_when_asked(env, monkeypatch):
    env.on_files()
    env.post(content="Mine\nx")
    env.ff.write("notes", "Ideas/from an editor.md", b"---\ntitle: \"From an editor\"\n---\nhello")
    assert [n["title"] for n in listed(env).values()] == ["Mine"]                      # off by default: an editor's file is not a note yet
    monkeypatch.setenv("ERI_NOTES_ADOPT_FILES", "1")
    notes_files._INDEX["alice"].at = 0
    got = listed(env)
    assert sorted(n["title"] for n in got.values()) == ["From an editor", "Mine"]
    new = next(n for n in got.values() if n["title"] == "From an editor")
    assert new["category"] == "Ideas" and new["content"] == "hello"
    assert f"eri_id: {new['id']}".encode() in env.ff.tree_files("notes")["Ideas/from an editor.md"]
