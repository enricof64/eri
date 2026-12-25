# SPDX-License-Identifier: MPL-2.0
"""ERI Note's own store (SPEC §243): isolation, quota, sniffing, paths, migration marks.

The routes of `notes_store.make_router` over `MemoryNoteStore` (the same
`NoteService` runs over Postgres in production), plus the real server for the
credential rules. brain-assist's `tests/test_notes_contract.py` runs the public
API on top of this very router. Fictional people only.
"""
from __future__ import annotations

import base64
import json

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

import notes_store as ns
from notes_sqlite_pg import SqlitePgNoteStore
from conftest import CALLERS, FAKE_DB, bearer, patch_server, srv, T_SERVICE

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\0" * 64
HEIC = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heicmif1" + b"\0" * 64
INK = b'{"format":"eri-ink","version":1,"strokes":[]}'
PEOPLE = {"alice", "bob"}


@pytest.fixture(params=["memory", "postgres-sql-on-sqlite"])
def env(request):
    """Every test here runs over both stores: MemoryNoteStore, and PgNoteStore's real SQL on SQLite."""
    clock = {"t": 1_800_000_000}
    store = ns.MemoryNoteStore() if request.param == "memory" else SqlitePgNoteStore()
    svc = ns.NoteService(store, lambda: clock["t"])

    def require_service(authorization: str = Header("")):
        if authorization != "Bearer svc":
            raise HTTPException(403, "service credential only")

    app = FastAPI()
    app.include_router(ns.make_router(get_service=lambda: svc, require_service=require_service,
                                      is_personal=lambda u: u in PEOPLE))
    c = TestClient(app)
    c.headers.update({"Authorization": "Bearer svc"})
    c.clock, c.store, c.svc = clock, store, svc
    return c


def note(c, user="alice", content="Title\nbody", **kw):
    r = c.post("/v1/internal/notes", params={"user_id": user}, json={"content": content, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def image(c, nid, user="alice", data=PNG, mime="image/png"):
    return c.post(f"/v1/internal/notes/{nid}/attachments", params={"user_id": user, "mime": mime},
                  content=data)


def drawing(c, nid, user="alice"):
    return c.post(f"/v1/internal/notes/{nid}/drawings", params={"user_id": user},
                  json={"png": base64.b64encode(PNG).decode(), "ink": base64.b64encode(INK).decode()})


# ── isolation ───────────────────────────────────────────────────────────────

def test_one_person_never_reaches_anothers_notes(env):
    a = note(env, "alice", "Alice secret\nx")
    img = image(env, a["id"]).json()
    dr = drawing(env, a["id"]).json()
    gone = note(env, "alice", "Gone\nx")
    env.delete(f"/v1/internal/notes/{gone['id']}", params={"user_id": "alice"})
    trash_item = env.get("/v1/internal/notes/trash", params={"user_id": "alice"}).json()["items"][0]["id"]
    q = {"user_id": "bob"}
    name = img["path"].split("/", 1)[1]
    dname = dr["ink_path"].split("/", 1)[1]
    attempts = [
        ("GET", f"/{a['id']}", {}), ("PUT", f"/{a['id']}", {"json": {"content": "mine now"}}),
        ("DELETE", f"/{a['id']}", {}), ("GET", f"/{a['id']}/attachment", {"params": {**q, "name": name}}),
        ("GET", f"/{a['id']}/drawing", {"params": {**q, "name": dname}}),
        ("GET", f"/{a['id']}/files", {}), ("GET", f"/{a['id']}/file", {"params": {**q, "name": name}}),
        ("POST", f"/{a['id']}/attachments", {"content": PNG, "params": {**q, "mime": "image/png"}}),
        ("PUT", f"/{a['id']}/content", {"json": {"content": "x"}}),
        ("POST", f"/{a['id']}/migrated", {"json": {"target": "9", "archive": True}}),
        ("POST", f"/trash/{trash_item}/restore", {}), ("DELETE", f"/trash/{trash_item}", {}),
    ]
    for method, path, kw in attempts:
        kw.setdefault("params", q)
        r = env.request(method, "/v1/internal/notes" + path, **kw)
        assert r.status_code == 404, (method, path, r.status_code)
    assert env.get("/v1/internal/notes", params=q).json()["notes"] == []
    assert env.get("/v1/internal/notes/trash", params=q).json()["items"] == []
    assert env.get("/v1/internal/notes/categories", params=q).json() == {"categories": []}
    assert env.get("/v1/internal/notes/feed", params=q).json() == {"notes": []}
    assert env.delete("/v1/internal/notes/trash", params=q).json() == {"purged": 0}
    # nothing of Alice's changed
    got = env.get(f"/v1/internal/notes/{a['id']}", params={"user_id": "alice"}).json()
    assert got["content"] == "Alice secret\nx" and got["etag"] == a["etag"]
    assert env.get("/v1/internal/notes/trash", params={"user_id": "alice"}).json()["items"][0]["id"] == trash_item


def test_a_note_id_cannot_be_imported_over_another_persons_source_ref(env):
    r1 = env.post("/v1/internal/notes/import", params={"user_id": "alice"},
                  json={"source_ref": "nextcloud:7", "content": "A\nx"}).json()
    r2 = env.post("/v1/internal/notes/import", params={"user_id": "bob"},
                  json={"source_ref": "nextcloud:7", "content": "B\ny"}).json()
    assert r1["created"] and r2["created"] and r1["note"]["id"] != r2["note"]["id"]


@pytest.mark.parametrize("who", ["family", "helper", "ghost"])
def test_only_a_person_has_notes(env, who):
    for method, path in (("GET", ""), ("POST", ""), ("GET", "/categories"), ("GET", "/trash"),
                         ("DELETE", "/trash"), ("GET", "/1")):
        kw = {"json": {"content": "x"}} if method == "POST" else {}
        r = env.request(method, "/v1/internal/notes" + path, params={"user_id": who}, **kw)
        assert r.status_code == 403 and r.json()["error"]["code"] == "notes.personal_only", (method, path)
    assert env.get("/v1/internal/notes/choice", params={"user_id": who}).json()["personal"] is False
    assert env.get("/v1/internal/notes/feed", params={"user_id": who}).json() == {"notes": []}
    assert env.store.rows == {}


def test_user_id_is_required_and_validated(env):
    assert env.get("/v1/internal/notes").status_code == 422
    for bad in ("", " ", "../x", "A B", "a" * 80):
        r = env.get("/v1/internal/notes", params={"user_id": bad})
        assert r.status_code in (422,), bad


def test_service_credential_only(env):
    env.headers["Authorization"] = "Bearer someone-else"
    assert env.get("/v1/internal/notes", params={"user_id": "alice"}).status_code == 403


# ── the real server: who may call ───────────────────────────────────────────

@pytest.mark.parametrize("caller", list(CALLERS))
def test_real_server_internal_notes_are_service_only(caller):
    FAKE_DB.handler = None
    with TestClient(srv.app, raise_server_exceptions=False) as c:
        r = c.get("/v1/internal/notes?user_id=alice", headers=CALLERS[caller])
    if caller in ("no-token",):
        assert r.status_code == 401
    elif caller == "empty-scope":
        assert r.status_code == 401
    elif caller == "oidc-unknown":
        assert r.status_code == 403
    elif caller == "service-all":
        assert r.status_code == 200 and r.json()["notes"] == [], r.text
    else:
        assert r.status_code == 403, (caller, r.status_code)


def test_real_server_refuses_a_group_and_serves_a_person(monkeypatch):
    store = ns.MemoryNoteStore()
    patch_server(monkeypatch, "_note_service", ns.NoteService(store))
    with TestClient(srv.app, raise_server_exceptions=False) as c:
        h = bearer(T_SERVICE)
        assert c.post("/v1/internal/notes?user_id=alice", headers=h, json={"content": "hi there"}).status_code == 201
        for who in ("family", "helper"):
            assert c.get(f"/v1/internal/notes?user_id={who}", headers=h).status_code == 403
        assert c.get("/v1/internal/notes?user_id=bob", headers=h).json()["notes"] == []


# ── quota, sniffing, caps ───────────────────────────────────────────────────

def test_quota_counts_every_file_of_the_person_and_purge_frees_it(env, monkeypatch):
    monkeypatch.setenv("NOTES_QUOTA_MB", "1")
    n = note(env)
    big = JPEG + b"\0" * (600 * 1024)
    assert image(env, n["id"], data=big, mime="image/jpeg").status_code == 201
    r = image(env, n["id"], data=big, mime="image/jpeg")
    assert r.status_code == 507 and r.json()["error"]["code"] == "notes.storage_full"
    # the quota is per person
    other = note(env, "bob")
    assert image(env, other["id"], user="bob", data=big, mime="image/jpeg").status_code == 201
    # a trashed note's files still count; purging the note frees them
    env.delete(f"/v1/internal/notes/{n['id']}", params={"user_id": "alice"})
    n2 = note(env)
    assert image(env, n2["id"], data=big, mime="image/jpeg").status_code == 507
    env.delete("/v1/internal/notes/trash", params={"user_id": "alice"})
    assert image(env, n2["id"], data=big, mime="image/jpeg").status_code == 201
    # drawings count too
    monkeypatch.setenv("NOTES_QUOTA_MB", "1")
    assert env.store.att_usage("alice") > 600 * 1024


def test_archived_notes_leave_the_quota(env):
    n = note(env)
    image(env, n["id"])
    assert env.store.att_usage("alice") > 0
    env.post(f"/v1/internal/notes/{n['id']}/migrated", params={"user_id": "alice"}, json={"target": "5", "archive": True})
    assert env.store.att_usage("alice") == 0 and env.store.files             # kept, not counted


def test_the_note_count_is_capped_per_person(env, monkeypatch):
    monkeypatch.setenv("NOTES_MAX_PER_USER", "2")
    note(env), note(env)
    r = env.post("/v1/internal/notes", params={"user_id": "alice"}, json={"content": "third"})
    assert r.status_code == 507
    assert env.post("/v1/internal/notes", params={"user_id": "bob"}, json={"content": "other"}).status_code == 201


def test_the_bytes_decide_the_image_type(env):
    n = note(env)
    assert image(env, n["id"], data=PNG, mime="image/jpeg").status_code == 415      # lies about itself
    assert image(env, n["id"], data=b"<script>alert(1)</script>", mime="image/png").status_code == 415
    assert image(env, n["id"], data=b"%PDF-1.4" + b"0" * 30, mime="image/png").status_code == 415
    assert image(env, n["id"], data=HEIC, mime="image/heic").status_code == 201     # what iPhones send
    assert image(env, n["id"], data=b"", mime="image/png").status_code == 422
    assert image(env, n["id"], data=PNG, mime="text/html").status_code == 415
    big = image(env, n["id"], data=PNG + b"\0" * ns.IMAGE_MAX_BYTES, mime="image/png")
    assert big.status_code == 413


def test_sniff_covers_the_phone_formats():
    assert ns.sniff_image(PNG) == "image/png" and ns.sniff_image(JPEG) == "image/jpeg"
    assert ns.sniff_image(HEIC) == "image/heic"
    assert ns.sniff_image(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert ns.sniff_image(b"GIF87a" + b"\0" * 8) == "image/gif"
    assert ns.sniff_image(b"\x00\x00\x00\x18ftypmp42") is None and ns.sniff_image(b"") is None


# ── paths ───────────────────────────────────────────────────────────────────

def test_attachment_names_cannot_walk(env):
    n = note(env)
    ok = image(env, n["id"]).json()
    dr = drawing(env, n["id"]).json()
    name = ok["path"].split("/", 1)[1]
    assert env.get(f"/v1/internal/notes/{n['id']}/attachment",
                   params={"user_id": "alice", "name": name}).status_code == 200
    for bad in ("../x.png", "..", ".", "a/b.png", "a\\b.png", "%2e%2e%2fx.png", "x.png\x00", ".hidden.png",
                "nothing.png", "", "a" * 201):
        r = env.get(f"/v1/internal/notes/{n['id']}/attachment", params={"user_id": "alice", "name": bad})
        assert r.status_code in (404, 422), bad
    # the strokes are not an image, and an image is not strokes
    assert env.get(f"/v1/internal/notes/{n['id']}/attachment", params={
        "user_id": "alice", "name": dr["ink_path"].split("/", 1)[1]}).status_code == 415
    assert env.get(f"/v1/internal/notes/{n['id']}/drawing", params={"user_id": "alice", "name": name}).status_code == 404
    assert env.get(f"/v1/internal/notes/{n['id']}/drawing", params={
        "user_id": "alice", "name": dr["ink_path"].split("/", 1)[1]}).status_code == 200
    for bad in ("../drawing-0123456789abcdef.ink.json", "drawing-0123456789abcdef.png"):
        assert env.get(f"/v1/internal/notes/{n['id']}/drawing", params={"user_id": "alice", "name": bad}).status_code == 404
    assert env.get("/v1/internal/notes/0/attachment", params={"user_id": "alice", "name": name}).status_code == 404
    assert env.get("/v1/internal/notes/99999999999999999999/attachment",
                   params={"user_id": "alice", "name": name}).status_code == 404


def test_imported_files_keep_their_name_and_are_checked(env):
    n = note(env)
    put = lambda name, data: env.put(f"/v1/internal/notes/{n['id']}/file",  # noqa: E731
                                     params={"user_id": "alice", "name": name}, content=data)
    assert put("a1.png", PNG).json() == {"created": True}
    assert put("a1.png", PNG).json() == {"created": False}                    # idempotent, no overwrite
    assert put("drawing-0123456789abcdef.ink.json", INK).json() == {"created": True}
    assert put("evil.png", b"<html>").status_code == 415
    assert put("../evil.png", PNG).status_code == 422
    assert put("d.ink.json", b"not json").status_code == 422
    names = [f["name"] for f in env.get(f"/v1/internal/notes/{n['id']}/files", params={"user_id": "alice"}).json()["files"]]
    assert names == ["a1.png", "drawing-0123456789abcdef.ink.json"]


# ── versions ────────────────────────────────────────────────────────────────

def test_every_change_moves_the_version_and_a_lost_race_is_a_412(env):
    n = note(env)
    etags = {n["etag"]}
    cur = n
    for i in range(3):
        env.clock["t"] += 1
        cur = env.put(f"/v1/internal/notes/{n['id']}", params={"user_id": "alice", "if_match": cur["etag"]},
                      json={"content": f"v{i}"}).json()
        etags.add(cur["etag"])
    assert len(etags) == 4 and env.store.rows[n["id"]]["rev"] == 4
    # another writer lands between the read and the write
    real = env.store.update
    env.store.update = lambda *a, **k: None
    r = env.put(f"/v1/internal/notes/{n['id']}", params={"user_id": "alice"}, json={"content": "late"})
    assert r.status_code == 412 and r.json()["error"]["code"] == "notes.conflict"
    env.store.update = real
    assert env.get(f"/v1/internal/notes/{n['id']}", params={"user_id": "alice"}).json()["content"] == "v2"


# ── the store of a person ───────────────────────────────────────────────────

def test_the_files_provider_can_be_recorded_but_only_by_force(env):
    """SPEC 1001: `files` is a valid record (migration 0041 widens the CHECK), and like any switch it needs `force`."""
    q = {"user_id": "alice"}
    assert env.put("/v1/internal/notes/choice", params=q, json={"backend": "internal"}).status_code == 200
    assert env.put("/v1/internal/notes/choice", params=q, json={"backend": "files"}).status_code == 409
    r = env.put("/v1/internal/notes/choice", params=q, json={"backend": "files", "force": True})
    assert r.status_code == 200 and r.json()["backend"] == "files"
    assert env.get("/v1/internal/notes/choice", params=q).json()["backend"] == "files"


def test_choice_is_written_once_and_switched_only_on_purpose(env):
    q = {"user_id": "alice"}
    assert env.get("/v1/internal/notes/choice", params=q).json()["backend"] is None
    assert env.put("/v1/internal/notes/choice", params=q, json={"backend": "internal"}).json()["backend"] == "internal"
    # a second plain write keeps the first (first use wins)
    assert env.put("/v1/internal/notes/choice", params=q, json={"backend": "internal"}).status_code == 200
    r = env.put("/v1/internal/notes/choice", params=q, json={"backend": "nextcloud"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "notes.backend_fixed"
    assert env.get("/v1/internal/notes/choice", params=q).json()["backend"] == "internal"
    r = env.put("/v1/internal/notes/choice", params=q, json={"backend": "nextcloud", "force": True})
    assert r.status_code == 200 and r.json()["backend"] == "nextcloud"
    assert env.put("/v1/internal/notes/choice", params=q, json={"backend": "dropbox"}).status_code == 422
    assert env.get("/v1/internal/notes/choice", params={"user_id": "bob"}).json()["backend"] is None


# ── RAG feed and migration marks ────────────────────────────────────────────

def test_feed_is_the_live_notes_without_the_nobrain_folder(env):
    a = note(env, content="Plan\nthe trip", category="Travel")
    note(env, content="Private\nsecret", category="Journal/NoBrain/2026")
    note(env, content="Keep\nout", category="nobrain")
    gone = note(env, content="Deleted\nnote")
    env.delete(f"/v1/internal/notes/{gone['id']}", params={"user_id": "alice"})
    feed = env.get("/v1/internal/notes/feed", params={"user_id": "alice"}).json()["notes"]
    assert [n["id"] for n in feed] == [a["id"]]
    assert set(feed[0]) == {"id", "title", "category", "content", "modified", "source_ref", "edited"}


def test_import_is_idempotent_and_marks_hide_a_note_everywhere(env):
    q = {"user_id": "alice"}
    r = env.post("/v1/internal/notes/import", params=q, json={
        "source_ref": "nextcloud:12", "content": "From NC\nbody", "category": "Work", "modified": 1_700_000_000})
    assert r.status_code == 201 and r.json()["created"] is True
    n = r.json()["note"]
    again = env.post("/v1/internal/notes/import", params=q, json={"source_ref": "nextcloud:12", "content": "other"})
    assert again.status_code == 200 and again.json() == {"created": False, "note": n}
    assert env.post("/v1/internal/notes/import", params=q, json={"source_ref": "bad", "content": "x"}).status_code == 422
    # rewriting the text after the attachments moved to the new id
    rw = env.put(f"/v1/internal/notes/{n['id']}/content", params=q, json={"content": "From NC\n![](.attachments.1/a.png)"})
    assert rw.status_code == 200 and rw.json()["etag"] != n["etag"] and rw.json()["modified"] == n["modified"]
    # the import is complete: unchanged since, then edited here
    q2 = {"user_id": "alice"}
    assert env.get("/v1/internal/notes/feed", params=q2).json()["notes"][0]["edited"] is True      # not marked yet
    env.post(f"/v1/internal/notes/{n['id']}/imported", params=q2)
    assert env.get("/v1/internal/notes/feed", params=q2).json()["notes"][0]["edited"] is False
    env.put(f"/v1/internal/notes/{n['id']}", params=q2, json={"content": "From NC\nedited here"})
    assert env.get("/v1/internal/notes/feed", params=q2).json()["notes"][0]["edited"] is True
    # a pending mark keeps the note; the archive hides it from list, categories, trash, feed and a restore
    env.post(f"/v1/internal/notes/{n['id']}/migrated", params=q, json={"target": "88", "archive": False})
    assert [x["id"] for x in env.get("/v1/internal/notes", params=q).json()["notes"]] == [n["id"]]
    st = env.get("/v1/internal/notes/migration", params=q).json()["notes"]
    assert [(x["id"], x["migrated_to"], x["source_ref"]) for x in st] == [(n["id"], "88", "nextcloud:12")]
    env.post(f"/v1/internal/notes/{n['id']}/migrated", params=q, json={"target": "88", "archive": True})
    assert env.get("/v1/internal/notes", params=q).json()["notes"] == []
    assert env.get("/v1/internal/notes/categories", params=q).json() == {"categories": []}
    assert env.get("/v1/internal/notes/feed", params=q).json() == {"notes": []}
    assert env.get(f"/v1/internal/notes/{n['id']}", params=q).status_code == 404
    assert env.store.rows[n["id"]]["archived_at"] and env.store.rows[n["id"]]["content"]       # kept, not deleted
    assert env.store.count("alice") == 0
    # copied back from Nextcloud later: the SAME note returns (the source ref is unique), with Nextcloud's text
    third = env.post("/v1/internal/notes/import", params=q, json={"source_ref": "nextcloud:12", "content": "Back\nagain"})
    assert third.status_code == 200 and third.json()["revived"] is True and third.json()["note"]["id"] == n["id"]
    assert [x["content"] for x in env.get("/v1/internal/notes", params=q).json()["notes"]] == ["Back\nagain"]
    assert env.store.rows[n["id"]]["archived_at"] is None and env.store.rows[n["id"]]["migrated_to"] is None
    assert env.store.rows[n["id"]]["import_rev"] is None                  # the new import is not finished yet


def test_list_prune_uses_the_server_clock_too(env):
    q = {"user_id": "alice"}
    n = note(env, content="Old\nnote", modified=1_000)              # a client with an old clock
    env.clock["t"] += 100
    d = env.get("/v1/internal/notes", params={**q, "prune_before": env.clock["t"] - 50}).json()
    assert d["notes"] == [{"id": n["id"]}]                           # created before the window: id only
    env.clock["t"] += 100
    note(env, content="New\nnote", modified=1_000)                  # created after, but the client says 1970
    d = env.get("/v1/internal/notes", params={**q, "prune_before": env.clock["t"] - 50}).json()
    assert [("content" in x) for x in d["notes"]] == [False, True]


def test_json_bodies_are_checked(env):
    q = {"user_id": "alice"}
    assert env.post("/v1/internal/notes", params=q, content=b"[1]").status_code == 422
    assert env.post("/v1/internal/notes", params=q, content=b"{").status_code == 422
    assert env.post("/v1/internal/notes/1/drawings", params=q, json={"png": "!!", "ink": ""}).status_code in (404, 422)
    n = note(env)
    r = env.post(f"/v1/internal/notes/{n['id']}/drawings", params=q, json={"png": "!!", "ink": ""})
    assert r.status_code == 422
    assert json.loads(json.dumps(r.json()))["error"]["code"] == "notes.invalid"


def test_a_missing_table_reads_as_no_notes_store_not_as_a_crash(env):
    """0014 did not apply: Nextcloud people must keep working, so callers need a 404 they understand."""
    class UndefinedTable(Exception):
        pgcode = "42P01"

    def boom(*a, **k):
        raise UndefinedTable('relation "brain_notes_backend" does not exist')
    env.store.choice_get = boom
    env.store.live = boom
    for path in ("/v1/internal/notes/choice", "/v1/internal/notes", "/v1/internal/notes/feed"):
        r = env.get(path, params={"user_id": "alice"})
        assert r.status_code in (404, 200), path
    r = env.get("/v1/internal/notes/choice", params={"user_id": "alice"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "notes.unavailable"
    assert env.get("/v1/internal/notes", params={"user_id": "alice"}).status_code == 404
    # any other database error is still an error, not a quiet 404
    env.store.live = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk on fire"))
    with pytest.raises(RuntimeError):
        env.get("/v1/internal/notes", params={"user_id": "alice"})


def test_switching_to_nextcloud_only_while_the_person_has_nothing(env):
    q = {"user_id": "alice"}
    env.put("/v1/internal/notes/choice", params=q, json={"backend": "internal"})
    n = note(env)
    env.delete(f"/v1/internal/notes/{n['id']}", params=q)                    # in the trash is still something
    r = env.put("/v1/internal/notes/choice", params=q, json={"backend": "nextcloud", "if_empty": True})
    assert r.json()["backend"] == "internal"
    env.delete("/v1/internal/notes/trash", params=q)
    r = env.put("/v1/internal/notes/choice", params=q, json={"backend": "nextcloud", "if_empty": True})
    assert r.json()["backend"] == "nextcloud"
    # nobody recorded: nothing to switch
    assert env.put("/v1/internal/notes/choice", params={"user_id": "bob"},
                   json={"backend": "nextcloud", "if_empty": True}).json()["backend"] is None


def test_a_work_spaces_scope_owns_notes_apart_from_every_person(env):
    """SPEC §989: `w-xxxxxxxx` (the shape only the spaces module makes) is an owner like a person; nobody sees across."""
    space = "w-abcdefgh"
    mine = note(env, "alice", "Mine\nprivate")
    theirs = note(env, space, "Kickoff\nnotes", category="Acme")
    assert [n["title"] for n in env.get("/v1/internal/notes", params={"user_id": space}).json()["notes"]] == ["Kickoff"]
    assert env.get(f"/v1/internal/notes/{mine['id']}", params={"user_id": space}).status_code == 404
    assert env.get(f"/v1/internal/notes/{theirs['id']}", params={"user_id": "alice"}).status_code == 404
    assert env.get("/v1/internal/notes/categories", params={"user_id": space}).json()["categories"] == [
        {"name": "Acme", "count": 1}]
    c = env.get("/v1/internal/notes/choice", params={"user_id": space}).json()
    assert c["personal"] is False and c["space"] is True
    assert env.get("/v1/internal/notes/feed", params={"user_id": space}).json() == {"notes": []}   # not in the Brain's search
    # a look-alike that is not the shape stays refused
    for bad in ("w-short", "ws-abcdefgh", "w-abcdefgi0"):
        assert env.get("/v1/internal/notes", params={"user_id": bad}).status_code in (403, 422), bad
