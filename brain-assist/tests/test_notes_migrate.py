# SPDX-License-Identifier: MPL-2.0
"""Moving a person's notes between stores (SPEC §243): no loss, idempotent, resumable, dry run first.
Fictional users and content only."""
from __future__ import annotations

import asyncio
import re

import pytest

from conftest import bearer
from test_notes_backend import World, status  # noqa: F401  (World is the shared test world)

from assist import docstores, notes, notes_backend, notes_migrate

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
# one fake Nextcloud serves the test: Bob's connector names its account
NC_BOB = {"bob": {"url": "http://nc", "user": "alice-nc", "password": "pw"}}
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
INK = (b'{"format":"eri-ink","version":1,"strokes":[{"tool":"pen","points":[1,2,0.5]}]}')


@pytest.fixture
def w(fake, client, monkeypatch):
    world = World(fake, monkeypatch)
    yield world
    docstores.reset_cache()
    notes_backend.reset_cache()


def go(user, to, *, apply):
    return asyncio.run(notes_migrate.run(user, to, apply=apply, log=lambda *_: None, settle_s=0))


def seed_bob(client):
    """Bob, on the internal store, with an image, a drawing, a folder and a trashed note."""
    n = client.post("/v1/notes", json={"content": "Trip\nplan", "category": "Travel", "favorite": True,
                                       "modified": 1_700_000_000}, headers=B).json()
    img = client.post(f"/v1/notes/{n['id']}/attachments", files={"file": ("p.png", PNG, "image/png")}, headers=B).json()
    dr = client.post(f"/v1/notes/{n['id']}/drawings", headers=B, files={
        "png": ("d.png", PNG, "image/png"), "ink": ("d.json", INK, "application/json")}).json()
    body = f"Trip\nplan\n\n{img['markdown']}\n{dr['markdown']}\n"
    client.put(f"/v1/notes/{n['id']}", json={"content": body}, headers=B)
    plain = client.post("/v1/notes", json={"content": "Plain\nnote"}, headers=B).json()
    gone = client.post("/v1/notes", json={"content": "Gone\nnote"}, headers=B).json()
    client.delete(f"/v1/notes/{gone['id']}", headers=B)
    return n, img, dr, plain


def test_internal_to_nextcloud_dry_run_writes_nothing(client, w):
    seed_bob(client)
    assert status(client, B).json()["backend"] == "internal"
    w.users.update(NC_BOB)
    w.refresh()
    assert status(client, B).json()["migration_available"] is True
    rep = go("bob", "nextcloud", apply=False)
    assert rep["notes"] == 2 and rep["files"] == 3 and rep["errors"] == [] and rep["switched"] is False
    assert w.nc.notes == {} and w.nc.files == {}
    assert w.record("bob")["backend"] == "internal"
    assert all(r["archived_at"] is None for r in w.mem0.store.rows.values())


def test_internal_to_nextcloud_copies_everything_and_archives(client, w):
    n, img, dr, plain = seed_bob(client)
    status(client, B)
    w.users.update(NC_BOB)
    w.refresh()
    rep = go("bob", "nextcloud", apply=True)
    assert rep["errors"] == [] and rep["switched"] is True and rep["notes"] == 2 and rep["files"] == 3
    assert w.record("bob")["backend"] == "nextcloud"
    # Nextcloud has both notes, text with the NEW id in the image paths, every file under the new id
    assert len(w.nc.notes) == 2
    trip = next(x for x in w.nc.notes.values() if x["title"] == "Trip")
    nid = trip["id"]
    assert trip["category"] == "Travel" and trip["favorite"] is True
    assert trip["modified"] == w.mem0.store.rows[n["id"]]["modified"]
    refs = re.findall(r"\]\((\.attachments\.\d+/[^)]+)\)", trip["content"])
    assert len(refs) == 2 and all(r.startswith(f".attachments.{nid}/") for r in refs)
    assert all(f"Notes/Travel/{r}" in w.nc.files for r in refs)       # every reference lands on a file
    names = sorted(k.rsplit("/", 1)[1] for k in w.nc.files if f".attachments.{nid}/" in k)
    assert len(names) == 3 and any(x.endswith(".ink.json") for x in names)
    # internal copies are kept, archived: out of every list and the trash
    assert all(r["archived_at"] for k, r in w.mem0.store.rows.items() if not r["deleted_at"])
    assert w.mem0.store.rows[n["id"]]["migrated_to"] == str(nid) and w.mem0.store.rows[n["id"]]["content"]
    w.refresh()
    s = status(client, B).json()
    assert s["backend"] == "nextcloud" and s["migration_available"] is False
    listing = client.get("/v1/notes", headers=B).json()["notes"]
    assert sorted(x["title"] for x in listing) == ["Plain", "Trip"]
    # the image is served from Nextcloud under its new path
    path = [x for x in w.nc.files if x.endswith(".png") and "drawing" not in x][0].split("/", 2)[2]
    g = client.get(f"/v1/notes/{nid}/attachment", params={"path": path}, headers=B)
    assert g.status_code == 200 and g.content == PNG
    # nothing left to do, and a second run says so
    with pytest.raises(SystemExit):
        go("bob", "nextcloud", apply=True)


def test_an_interrupted_migration_resumes_without_twins(client, w, monkeypatch):
    n, *_ = seed_bob(client)
    status(client, B)
    w.users.update(NC_BOB)
    w.refresh()
    real = notes._put_exclusive
    calls = {"n": 0}

    async def flaky(conf, path, data, mime):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("connection reset")
        return await real(conf, path, data, mime)
    monkeypatch.setattr(notes, "_put_exclusive", flaky)
    rep = go("bob", "nextcloud", apply=True)
    assert rep["errors"] and rep["switched"] is False
    assert w.record("bob")["backend"] == "internal"                    # a failed run never switches
    pending = [r for r in w.mem0.store.rows.values() if r["migrated_to"] and not r["archived_at"]
               and not r["deleted_at"]]
    assert len(pending) == 2 and w.mem0.store.count("bob") == 3        # target ids written first; nothing archived
    monkeypatch.setattr(notes, "_put_exclusive", real)
    rep = go("bob", "nextcloud", apply=True)
    assert rep["errors"] == [] and rep["switched"] is True and rep["already_done"] == 2
    assert len(w.nc.notes) == 2                                        # no duplicate of the resumed note
    nid = [x for x in w.nc.notes.values() if x["title"] == "Trip"][0]["id"]
    assert len([k for k in w.nc.files if f".attachments.{nid}/" in k]) == 3


def test_nextcloud_to_internal_copies_notes_files_and_rewrites_paths(client, w):
    note = w.nc.add("Garden", "Garden\nplants", category="Home", favorite=True, modified=1_700_000_000)
    plain = w.nc.add("Plain", "Plain\ntext")
    client.get("/v1/notes", headers=A)                                 # records alice on nextcloud
    folder = f"Notes/Home/.attachments.{note['id']}"
    w.nc.dirs.update({"Notes", "Notes/Home", folder})
    w.nc.files[f"{folder}/pic1.png"] = PNG
    w.nc.files[f"{folder}/drawing-0123456789abcdef.png"] = PNG
    w.nc.files[f"{folder}/drawing-0123456789abcdef.ink.json"] = INK
    w.nc.edit(note["id"], content=f"Garden\nplants\n![](.attachments.{note['id']}/pic1.png)", modified=1_700_000_000)
    dry = go("alice", "internal", apply=False)
    assert dry["notes"] == 2 and dry["files"] == 3 and w.mem0.store.rows == {}
    rep = go("alice", "internal", apply=True)
    assert rep["errors"] == [] and rep["switched"] is True and rep["files_skipped"] == []
    assert w.record("alice")["backend"] == "internal"
    assert len(w.nc.notes) == 2                                         # Nextcloud is only read
    w.refresh()
    s = status(client, A).json()
    assert s["backend"] == "internal" and s["migration_available"] is True
    listing = client.get("/v1/notes", headers=A).json()["notes"]
    assert sorted(x["title"] for x in listing) == ["Garden", "Plain"]
    g = next(x for x in listing if x["title"] == "Garden")
    assert g["category"] == "Home" and g["favorite"] is True and g["modified"] == 1_700_000_000
    assert f".attachments.{g['id']}/pic1.png" in g["content"]
    img = client.get(f"/v1/notes/{g['id']}/attachment", params={"path": f".attachments.{g['id']}/pic1.png"}, headers=A)
    assert img.status_code == 200 and img.content == PNG
    ink = client.get(f"/v1/notes/{g['id']}/drawing",
                     params={"path": f".attachments.{g['id']}/drawing-0123456789abcdef.png"}, headers=A)
    assert ink.status_code == 200 and ink.json()["strokes"]
    assert {r["source_ref"] for r in w.mem0.store.rows.values()} == {f"nextcloud:{note['id']}", f"nextcloud:{plain['id']}"}
    with pytest.raises(SystemExit):
        go("alice", "internal", apply=True)


def test_nextcloud_to_internal_is_idempotent(client, w):
    w.nc.add("One", "One\nbody")
    client.get("/v1/notes", headers=A)
    go("alice", "internal", apply=True)
    # back on nextcloud on purpose, then migrate again: the same notes, no twins
    asyncio.run(notes_backend.record("alice", "nextcloud", force=True))
    w.nc.add("Two", "Two\nbody")
    rep = go("alice", "internal", apply=True)
    assert rep["already_done"] == 1 and rep["errors"] == [] and len(w.mem0.store.rows) == 2


def test_nextcloud_to_internal_failure_does_not_switch(client, w, monkeypatch):
    w.nc.add("One", "One\nbody")
    client.get("/v1/notes", headers=A)
    w.mem0_notes_down = None
    real = notes_migrate.ni.call

    async def broken(method, path, user, **kw):
        if path == "/import":
            import httpx
            return httpx.Response(500, json={"detail": "x"})
        return await real(method, path, user, **kw)
    monkeypatch.setattr(notes_migrate.ni, "call", broken)
    rep = go("alice", "internal", apply=True)
    assert rep["errors"] and rep["switched"] is False and w.record("alice")["backend"] == "nextcloud"


def test_a_person_without_a_connector_cannot_be_migrated(client, w):
    status(client, B)
    with pytest.raises(SystemExit):
        go("bob", "nextcloud", apply=True)


def _watch_record(w, monkeypatch, on_switch=None):
    """Remember how many notes bob's internal list had at the moment the record switched."""
    seen = {}
    real = notes_backend.record

    async def record(user, backend, *, force=False):
        seen["live_at_switch"] = len(w.mem0.store.live(user))
        if on_switch:
            on_switch()
        return await real(user, backend, force=force)
    monkeypatch.setattr(notes_backend, "record", record)
    return seen


def test_the_internal_list_never_shrinks_before_the_switch(client, w, monkeypatch):
    seed_bob(client)
    status(client, B)
    w.users.update(NC_BOB)
    w.refresh()
    seen = _watch_record(w, monkeypatch)
    sizes = []
    real_call = notes_migrate.ni.call

    async def spy(method, path, user, **kw):
        sizes.append(len(w.mem0.store.live("bob")))
        return await real_call(method, path, user, **kw)
    monkeypatch.setattr(notes_migrate.ni, "call", spy)
    rep = go("bob", "nextcloud", apply=True)
    assert rep["switched"] and rep["errors"] == []
    assert seen["live_at_switch"] == 2                                  # every note still listed at the switch
    first_archive = next(i for i, n in enumerate(sizes) if n < 2)
    assert min(sizes[:first_archive]) == 2 and w.mem0.store.live("bob") == []   # archived only afterwards


def test_a_note_edited_or_created_meanwhile_still_arrives(client, w, monkeypatch):
    n, *_ = seed_bob(client)
    status(client, B)
    w.users.update(NC_BOB)
    w.refresh()

    def phone_activity():
        # between the copy and the archive: an edit of a copied note and a brand new note
        w.mem0.service.update("bob", str(n["id"]), {"content": "Trip\nplan\nEDITED LATE"})
        w.mem0.service.create("bob", {"content": "Late\nnote made during the run"})
    _watch_record(w, monkeypatch, on_switch=phone_activity)
    rep = go("bob", "nextcloud", apply=True)
    assert rep["errors"] == [] and rep["recopied"] == [n["id"]]
    titles = {x["title"]: x["content"] for x in w.nc.notes.values()}
    assert "EDITED LATE" in titles["Trip"] and "Late" in titles
    assert w.mem0.store.live("bob") == []                               # all archived, none left behind


def test_a_run_that_stopped_after_the_switch_is_finished_by_the_next_one(client, w, monkeypatch):
    seed_bob(client)
    status(client, B)
    w.users.update(NC_BOB)
    w.refresh()
    real = notes_migrate._finish_to_nextcloud

    async def crash(*a, **k):
        raise KeyboardInterrupt("killed")
    monkeypatch.setattr(notes_migrate, "_finish_to_nextcloud", crash)
    with pytest.raises(KeyboardInterrupt):
        go("bob", "nextcloud", apply=True)
    assert w.record("bob")["backend"] == "nextcloud"
    assert len(w.mem0.store.live("bob")) == 2                           # pending, not archived: still in the feed
    monkeypatch.setattr(notes_migrate, "_finish_to_nextcloud", real)
    with pytest.raises(SystemExit):
        go("bob", "nextcloud", apply=False)                             # a dry run says what waits
    rep = go("bob", "nextcloud", apply=True)
    assert rep["errors"] == [] and w.mem0.store.live("bob") == [] and len(w.nc.notes) == 2


def test_nextcloud_edits_during_the_run_reach_the_internal_copy(client, w, monkeypatch):
    a = w.nc.add("Alpha", "Alpha\nfirst version")
    b = w.nc.add("Beta", "Beta\nuntouched")
    client.get("/v1/notes", headers=A)
    state = {}

    def on_switch():
        w.nc.edit(a["id"], content="Alpha\nsecond version, written on Nextcloud meanwhile")
        w.nc.add("Gamma", "Gamma\ncreated on Nextcloud during the run")
        state["done"] = True
    _watch_record(w, monkeypatch, on_switch=on_switch)
    rep = go("alice", "internal", apply=True)
    assert state["done"] and rep["errors"] == [] and rep["conflicts"] == []
    assert rep["recopied"] == [a["id"]]
    got = {r["title"]: r["content"] for r in w.mem0.store.live("alice")}
    assert got["Alpha"].endswith("written on Nextcloud meanwhile") and got["Beta"] == "Beta\nuntouched"
    assert "Gamma" in got and len(got) == 3
    # the copy it caught up is marked finished: an edit from now on is the person's own
    assert all(x["edited"] is False for x in w.mem0.service.migration_state("alice")["notes"])


def test_an_internal_edit_made_during_the_run_wins_and_is_reported(client, w, monkeypatch):
    a = w.nc.add("Alpha", "Alpha\nfirst version")
    client.get("/v1/notes", headers=A)

    def on_switch():
        w.nc.edit(a["id"], content="Alpha\nNextcloud's later version")
        row = w.mem0.store.live("alice")[0]
        w.mem0.service.update("alice", str(row["id"]), {"content": "Alpha\nthe person's own edit"})
    _watch_record(w, monkeypatch, on_switch=on_switch)
    rep = go("alice", "internal", apply=True)
    assert rep["conflicts"] == [{"note": a["id"], "kept": "the internal version"}] and rep["recopied"] == []
    assert w.mem0.store.live("alice")[0]["content"] == "Alpha\nthe person's own edit"


def test_there_and_back_again_keeps_every_note_once(client, w):
    """SPEC §988: the two directions are symmetric where it matters: out and back, the notes are all there, once."""
    seed_bob(client)
    status(client, B)
    w.users.update(NC_BOB)
    w.refresh()
    assert go("bob", "nextcloud-notes", apply=True)["errors"] == []              # the display name is the same slug
    w.refresh()
    assert sorted(x["title"] for x in client.get("/v1/notes", headers=B).json()["notes"]) == ["Plain", "Trip"]
    back = go("bob", "internal", apply=True)
    assert back["errors"] == [] and back["switched"] is True
    w.refresh()
    assert w.record("bob")["backend"] == "internal"
    listing = client.get("/v1/notes", headers=B).json()["notes"]
    assert sorted(x["title"] for x in listing) == ["Plain", "Trip"]               # once each, no twins
    trip = next(x for x in listing if x["title"] == "Trip")
    refs = re.findall(r"\]\((\.attachments\.\d+/[^)]+)\)", client.get(f"/v1/notes/{trip['id']}", headers=B).json()["content"])
    assert len(refs) == 2 and all(r.startswith(f".attachments.{trip['id']}/") for r in refs)
    assert len(w.nc.notes) == 2                                                   # Nextcloud was only read on the way back


def test_a_provider_that_is_not_available_is_refused_with_the_reason(client, w):
    with pytest.raises(SystemExit) as e:
        go("bob", "webdav-markdown", apply=False)
    assert "re-sync" in str(e.value) and "webdav-markdown" in str(e.value)
    with pytest.raises(SystemExit):
        go("bob", "evernote", apply=False)
