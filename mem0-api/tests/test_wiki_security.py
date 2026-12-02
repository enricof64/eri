# SPDX-License-Identifier: AGPL-3.0-only
"""Security regressions of the wiki (audit «Vertical 6»): V6-C1 cross-tenant page takeover through ids in imported or
scanned files, V6-C2 import hardening, V6-H2 project moves, the assistant secret guard and the folder mirror.
Every case runs over both indexes. Synthetic people only (alice, bob, dave); nothing here touches real data."""
from __future__ import annotations

import asyncio
import io
import os
import struct
import threading
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Header
from fastapi.testclient import TestClient

from brain_core.scopes import spaces as sp
from wiki_sqlite_pg import SqlitePgWikiIndex
from wikilib import fm, mirror as M, transfer as T
from wikilib.access import WikiAccess
from wikilib.index import IdTaken, MemoryWikiIndex
from wikilib.routes import make_router
from wikilib.service import WikiError, WikiService
from wikilib.vault import FsVault, MemVault, wiki_dir

ALICE = SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None)
BOB = SimpleNamespace(user_id="bob", scopes=["bob"], write_scopes=None)
PA, PB = "personal:alice", "personal:bob"
WS = "ws_" + "0" * 25 + "1"
PR_A = "pr_" + "0" * 25 + "1"
PR_B = "pr_" + "0" * 25 + "2"
FRESH = "01HZZZZZZZZZZZZZZZZZZZZZZ9"


def _access():
    members = {"alice": sp.Membership(WS, "alice", sp.ROLE_OWNER),
               "bob": sp.Membership(WS, "bob", sp.ROLE_MEMBER, sp.PROJECT_SCOPE_SELECTED, {PR_A: "member", PR_B: "guest_readonly"})}
    return WikiAccess(
        memberships=lambda uid: [({"id": WS, "kind": sp.SPACE_WORK}, {})] if uid in members else [],
        member_of=lambda sid, act: members.get(act.user_id) if sid == WS else None,
        shared_scopes=lambda act: [], project_exists=lambda sid, pid: False,
        project_ids=lambda sid: [PR_A, PR_B] if sid == WS else [], enabled=lambda: True)


@pytest.fixture(params=["memory", "postgres-sql-on-sqlite"])
def svc(request):
    idx = MemoryWikiIndex() if request.param == "memory" else SqlitePgWikiIndex()
    s = WikiService(MemVault(), idx, _access(), lambda: 1_800_000_000)
    s.create_wiki(ALICE, PA, "notes", "Notes")
    s.create_wiki(BOB, PB, "notes", "Notes")
    return s


def zipped(files, method=zipfile.ZIP_STORED):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", method) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


def err(fn, *a, **k) -> WikiError:
    with pytest.raises(WikiError) as e:
        fn(*a, **k)
    return e.value


def alice_secret_page(svc):
    p = svc.create_page(ALICE, {"space": PA, "wiki": "notes", "title": "Diary", "body": "alice private v1"})
    svc.update_page(ALICE, p["id"], {"body": "alice private v2 - the secret part"}, p["etag"])
    return p["id"]


# ── V6-C1 ────────────────────────────────────────────────────────────────────

def test_c1_import_zip_cannot_take_over_another_persons_page(svc):
    pid = alice_secret_page(svc)
    versions_before = len(svc.versions(ALICE, pid))
    text = f"---\nid: {pid}\ntitle: Mine now\n---\nbob wrote this"
    rep = T.import_zip(svc, BOB, PB, "notes", zipped({"loot.md": text}), dry_run=False)
    assert rep["pages"] == 1
    a = svc.get_page(ALICE, pid)                                         # alice's page is untouched, in her space
    assert a["space"] == PA and a["title"] == "Diary" and "alice private v2" in a["body"]
    assert len(svc.versions(ALICE, pid)) == versions_before
    assert err(svc.versions, BOB, pid).status == 404                     # bob cannot read her history
    assert err(svc.version, BOB, pid, svc.versions(ALICE, pid)[0]["id"]).status == 404
    mine = [p for p in svc.list_pages(BOB, PB, "notes")]
    assert len(mine) == 1 and mine[0]["id"] != pid and mine[0]["title"] == "Mine now"


def test_c1_import_zip_cannot_take_an_id_that_sits_in_the_trash(svc):
    pid = alice_secret_page(svc)
    svc.delete_page(ALICE, pid)
    T.import_zip(svc, BOB, PB, "notes", zipped({"x.md": f"---\nid: {pid}\n---\nbody"}), dry_run=False)
    assert svc.index.get_page(pid)["space"] == PA and svc.index.get_page(pid)["deleted_at"] is not None
    assert [p["id"] for p in svc.list_pages(BOB, PB, "notes")] != [pid]


def test_c1_scan_of_a_dropped_file_cannot_take_over_a_page(svc):
    pid = alice_secret_page(svc)
    svc.vault.write(f"{wiki_dir(PB, 'notes')}/evil.md", f"---\nid: {pid}\ntitle: Evil\n---\nx")   # external edit / mirror
    svc.scan(BOB, PB, "notes")
    a = svc.index.get_page(pid)
    assert a["space"] == PA and a["title"] == "Diary"
    assert err(svc.versions, BOB, pid).status == 404
    got = svc.list_pages(BOB, PB, "notes")
    assert len(got) == 1 and got[0]["title"] == "Evil" and got[0]["id"] != pid
    assert fm.parse(svc.vault.read(f"{wiki_dir(PB, 'notes')}/evil.md")[0])[0]["id"] == got[0]["id"]   # the file was re-stamped


def test_c1_an_edited_file_cannot_swap_the_id_of_an_existing_page(svc):
    pid = alice_secret_page(svc)
    mine = svc.create_page(BOB, {"space": PB, "wiki": "notes", "title": "Own", "body": "b"})
    path = f"{wiki_dir(PB, 'notes')}/{mine['path']}"
    svc.vault.write(path, f"---\nid: {pid}\ntitle: Own\n---\nb")
    assert err(svc.update_page, BOB, mine["id"], {"body": "changed"}, None).status == 409       # the disk edit wins, adopted
    svc.scan(BOB, PB, "notes", force=True)
    assert svc.index.get_page(pid)["space"] == PA and svc.index.get_page(pid)["title"] == "Diary"
    assert [p["title"] for p in svc.list_pages(BOB, PB, "notes")] == ["Own"]
    assert err(svc.versions, BOB, pid).status == 404


def test_c1_the_index_never_moves_a_page_to_another_space(svc):
    pid = alice_secret_page(svc)
    row = dict(svc.index.get_page(pid), space=PB, wiki="notes", path="stolen.md")
    with pytest.raises(IdTaken):
        svc.index.put_page(row)
    assert svc.index.get_page(pid)["space"] == PA


def test_c1_version_reads_are_checked_against_the_space(svc):
    pid = alice_secret_page(svc)
    vid = svc.versions(ALICE, pid)[0]["id"]
    assert svc.index.versions(pid, PB) == [] and svc.index.get_version(pid, vid, PB) is None
    assert svc.index.versions(pid, PA) and svc.index.get_version(pid, vid, PA)["text"]


def test_c1_legit_import_keeps_an_unused_id_and_regenerates_a_taken_one(svc):
    """The SiYuan script relies on its deterministic ids surviving the import route."""
    pid = alice_secret_page(svc)
    T.import_zip(svc, BOB, PB, "notes", zipped({"a.md": f"---\nid: {FRESH}\ntitle: A\n---\nx", "b.md": f"---\nid: {pid}\ntitle: B\n---\ny"}),
                 dry_run=False)
    ids = {p["title"]: p["id"] for p in svc.list_pages(BOB, PB, "notes")}
    assert ids["A"] == FRESH and ids["B"] != pid


def test_c1_work_space_other_wiki_cannot_be_hijacked_either(svc):
    svc.create_wiki(ALICE, WS, "ops", "Ops", project_id=PR_A)
    svc.create_wiki(ALICE, WS, "board", "Board")                          # work-space level: bob (project-scoped) cannot see it
    secret = svc.create_page(ALICE, {"space": WS, "wiki": "board", "title": "Board only", "body": "pr_b secret"})
    T.import_zip(svc, BOB, WS, "ops", zipped({"x.md": f"---\nid: {secret['id']}\n---\nmine"}), dry_run=False)
    row = svc.index.get_page(secret["id"])
    assert row["wiki"] == "board" and row["title"] == "Board only"
    assert err(svc.versions, BOB, secret["id"]).status == 404


def test_c1_scan_cannot_pull_a_page_out_of_a_sibling_wiki_of_the_same_space(svc):
    """import_zip was already guarded inside one space (ids_taken); `_scan` was not: a file naming the id of a page
    of a wiki the member cannot read moved that page into the member's wiki, and with it its history."""
    svc.create_wiki(ALICE, WS, "ops", "Ops", project_id=PR_A)
    svc.create_wiki(ALICE, WS, "board", "Board")
    secret = svc.create_page(ALICE, {"space": WS, "wiki": "board", "title": "Board only", "body": "hidden"})
    svc.vault.write(f"{wiki_dir(WS, 'ops')}/x.md", f"---\nid: {secret['id']}\ntitle: X\n---\nmine")
    svc.scan(BOB, WS, "ops")
    assert svc.index.get_page(secret["id"])["wiki"] == "board"
    assert err(svc.versions, BOB, secret["id"]).status == 404


# ── V6-C2 ────────────────────────────────────────────────────────────────────

def test_c2_import_checks_the_permission_before_it_touches_the_data(svc):
    assert err(T.import_zip, svc, BOB, PA, "notes", b"not a zip at all").status == 404        # not 422 bad_zip
    assert err(T.import_zip, svc, BOB, PA, "notes", b"x" * (T.MAX_ZIP + 1)).status == 404     # not 413
    assert err(T.import_siyuan_notebook, svc, BOB, PA, "notes", "bad box", lambda b: []).status == 404


def test_c2_import_pdf_never_calls_ocr_for_someone_who_cannot_write(svc):
    calls = []
    ocr = lambda d, n: calls.append(n) or "# T\nbody"
    for who, space in ((BOB, PA), (BOB, "personal:carol")):
        assert err(T.import_pdf, svc, who, space, "notes", b"%PDF-1.4 x", "a.pdf", "T", ocr=ocr, dry_run=True).status == 404
    assert calls == []
    rep = T.import_pdf(svc, ALICE, PA, "notes", b"%PDF-1.4 x", "a.pdf", "T", ocr=ocr, dry_run=True)
    assert rep["pages"] >= 1 and len(calls) == 1


def test_c2_pdf_size_cap_and_ocr_concurrency_limit(svc):
    ocr = lambda d, n: "# T\nbody"
    assert err(T.import_pdf, svc, ALICE, PA, "notes", b"%PDF" + b"0" * T.MAX_PDF, "a.pdf", "T", ocr=ocr).status == 413
    held = [T.OCR_SLOTS.acquire(blocking=False) for _ in range(2)]
    try:
        e = err(T.import_pdf, svc, ALICE, PA, "notes", b"%PDF-1", "a.pdf", "T", ocr=ocr)
        assert e.status == 429 and e.code == "wiki.busy"
    finally:
        for h in held:
            if h:
                T.OCR_SLOTS.release()


def test_c2_zip_declared_sizes_are_not_trusted_and_the_count_is_read_first():
    """A central directory that lies about sizes never yields more than what is really inflated and counted."""
    big = zipped({"a.md": "0" * (3 * 1024 * 1024)})
    forged = bytearray(big)
    cd = forged.rfind(b"PK\x01\x02")
    struct.pack_into("<I", forged, cd + 24, 10)                          # declared file_size = 10
    try:
        out = T._entries(bytes(forged))
        assert sum(len(b) for _n, b in out) <= 10                         # zipfile bounds the read by the declared size
    except WikiError as e:
        assert e.code in ("wiki.bad_zip", "wiki.too_large")
    bomb = zipped({f"f{i}.md": "0" * (4 * 1024 * 1024) for i in range(12)}, zipfile.ZIP_DEFLATED)   # ~48 MiB of zeros in ~50 KiB
    assert len(bomb) < 200 * 1024
    assert err(T._entries, bomb).code == "wiki.too_large"                 # ratio cap, enforced on bytes really produced
    many = bytearray(zipped({"a.md": "x"}))
    eocd = many.rfind(b"PK\x05\x06")
    struct.pack_into("<H", many, eocd + 10, 0xFFFF)
    assert err(T._entries, bytes(many)).code == "wiki.too_large"          # entry count from the end record, before parsing


def test_c2_imported_assets_must_be_what_their_extension_says(svc):
    real = b"\x89PNG\r\n\x1a\n" + b"0" * 8
    rep = T.import_zip(svc, ALICE, PA, "notes", zipped({"ok.png": real, "evil.png": b"<html><script>1</script>",
                                                         "fake.pdf": b"<html>", "real.pdf": b"%PDF-1.7 x", "gif.jpg": b"GIF89a...."}),
                       dry_run=False)
    assert rep["assets"] == 2
    assert {s["path"] for s in rep["skipped"] if s["why"] == "bad_asset"} == {"evil.png", "fake.pdf", "gif.jpg"}
    assert svc.vault.read_bytes(f"{wiki_dir(PA, 'notes')}/_assets/evil.png") is None


def test_c2_siyuan_title_cannot_inject_front_matter(svc):
    fetch = lambda box: [("/Folder/Hello\nstatus: pwned\ntype: injected\nid: " + FRESH, "body")]
    T.import_siyuan_notebook(svc, ALICE, PA, "notes", "20240101120000-abcdefg", fetch, dry_run=False)
    (p,) = [x for x in svc.list_pages(ALICE, PA, "notes")]
    assert p["status"] == "" and p["type"] == "" and p["id"] != FRESH
    assert p["title"].startswith("Hello status: pwned")                  # it stayed a (flattened) title


def test_c2_routes_read_the_body_after_the_check_and_cap_it():
    svc = WikiService(MemVault(), MemoryWikiIndex(), _access(), lambda: 1_800_000_000)
    svc.create_wiki(ALICE, PA, "notes", "Notes")
    seen = {}

    def ocr(data, name):
        try:
            asyncio.get_running_loop()
            seen["on_loop"] = True
        except RuntimeError:
            seen["on_loop"] = False
        return "# T\nbody"
    svc.ocr = ocr

    def actor(x_user: str = Header("alice")):
        return SimpleNamespace(user_id=x_user, scopes=[x_user], write_scopes=None)
    app = FastAPI()
    app.include_router(make_router(get_service=lambda: svc, any_actor=actor, enabled=lambda: True))
    c = TestClient(app)
    base = f"/v1/wiki/wikis/{PA}/notes"
    assert c.post(f"{base}/import", content=b"junk", headers={"X-User": "bob"}).status_code == 404
    assert c.post(f"{base}/import-pdf", content=b"%PDF-1", headers={"X-User": "bob"}).status_code == 404
    assert "on_loop" not in seen
    r = c.post(f"{base}/import", content=b"x", headers={"Content-Length": str(T.MAX_ZIP + 1)})
    assert r.status_code == 413
    r = c.post(f"{base}/import-pdf", content=(b"0" * 1024 for _ in range(T.MAX_PDF // 1024 + 2)))      # no Content-Length: streamed
    assert r.status_code == 413
    r = c.post(f"{base}/import-pdf", content=b"%PDF-1.4 x")
    assert r.status_code == 200 and seen["on_loop"] is False             # OCR ran in a worker thread


# ── V6-H2 ────────────────────────────────────────────────────────────────────

def test_h2_update_wiki_needs_write_on_both_projects(svc):
    svc.create_wiki(ALICE, WS, "ops", "Ops", project_id=PR_A)
    assert svc.update_wiki(BOB, WS, "ops", {"title": "Ops 2"})["title"] == "Ops 2"            # still allowed
    e = err(svc.update_wiki, BOB, WS, "ops", {"project_id": PR_B})                            # read-only there
    assert e.status in (403, 404) and svc.index.get_wiki(WS, "ops")["project_id"] == PR_A
    e = err(svc.update_wiki, BOB, WS, "ops", {"project_id": None})                            # detach = work-space level
    assert e.status in (403, 404) and svc.index.get_wiki(WS, "ops")["project_id"] == PR_A
    assert svc.update_wiki(ALICE, WS, "ops", {"project_id": PR_B})["project_id"] == PR_B      # the owner may
    assert svc.update_wiki(ALICE, WS, "ops", {"project_id": None})["project_id"] is None


def test_h2_a_page_is_not_hung_on_a_project_you_only_read(svc):
    svc.create_wiki(ALICE, WS, "ops", "Ops", project_id=PR_A)
    assert err(svc.create_page, BOB, {"space": WS, "wiki": "ops", "title": "x", "project_id": PR_B}).status in (403, 404)
    assert svc.create_page(BOB, {"space": WS, "wiki": "ops", "title": "y", "project_id": PR_A})["project_id"] == PR_A


def _routes_env():
    svc = WikiService(MemVault(), MemoryWikiIndex(), _access(), lambda: 1_800_000_000)

    def actor(x_user: str = Header("alice")):
        return SimpleNamespace(user_id=x_user, scopes=[x_user], write_scopes=None)
    app = FastAPI()
    app.include_router(make_router(get_service=lambda: svc, any_actor=actor, enabled=lambda: True))
    app.include_router(make_router(get_service=lambda: svc, any_actor=actor, enabled=lambda: True, internal=True))
    return svc, TestClient(app)


def test_h2_internal_writes_default_to_the_assistant_and_its_secret_guard():
    _svc, c = _routes_env()
    key = "sk-" + "a" * 24
    c.post("/v1/wiki/wikis", json={"space": PA, "slug": "notes", "title": "N"})
    ok = c.post("/v1/internal/wiki/pages", json={"space": PA, "wiki": "notes", "title": "Doc", "body": "fine"})
    assert ok.status_code == 201
    p = ok.json()
    r = c.put(f"/v1/internal/wiki/page/{p['id']}", json={"body": f"token {key}"}, headers={"If-Match": str(p["rev"])})
    assert r.status_code == 422 and r.json()["error"]["code"] == "wiki.secret"                # was written before
    r = c.post("/v1/internal/wiki/pages", json={"space": PA, "wiki": "notes", "title": "K", "body": key, "source": "app"})
    assert r.status_code == 422                                                                 # a body cannot claim to be a person
    r = c.post("/v1/internal/wiki/pages", json={"space": PA, "wiki": "notes", "title": key, "body": "x"})
    assert r.status_code == 422                                                                 # title too
    r = c.put(f"/v1/internal/wiki/page/{p['id']}/../../../x", json={})                          # (no such route: just not a 500)
    assert r.status_code in (404, 405, 422)
    # a person (public mount) and the apps' pass-through (explicit header) are not the assistant
    assert c.post("/v1/wiki/pages", json={"space": PA, "wiki": "notes", "title": "mine", "body": key}).status_code == 201
    r = c.post("/v1/internal/wiki/pages", json={"space": PA, "wiki": "notes", "title": "app", "body": key},
               headers={"X-Wiki-Source": "app"})
    assert r.status_code == 201
    r = c.put(f"/v1/internal/wiki/page/{p['id']}", json={"body": "plain"}, headers={"If-Match": str(p["rev"])})
    assert r.status_code == 200
    vs = c.get(f"/v1/wiki/page/{p['id']}/versions").json()["versions"]
    assert vs[0]["source"] == "assistant"


def test_h2_mirror_route_holds_the_lock_and_rescans(tmp_path, monkeypatch):
    svc, c = _routes_env()
    c.post("/v1/wiki/wikis", json={"space": PA, "slug": "notes", "title": "N"})
    monkeypatch.setenv("WIKI_MIRROR_DIR", str(tmp_path))
    monkeypatch.setattr(M, "is_fuse", lambda *a, **k: False)
    svc.vault = FsVault(str(tmp_path / "vault"))
    c.post("/v1/wiki/wikis", json={"space": PA, "slug": "other", "title": "O"})   # lives on the new vault
    seen = {}
    real = M.mirror

    def spy(*a, **k):
        seen["locked"] = svc.lock._is_owned()
        return real(*a, **k)
    monkeypatch.setattr(M, "mirror", spy)
    folder = tmp_path / "personal--alice" / "other"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "from-folder.md").write_text("---\ntitle: From folder\n---\nhi")
    r = c.post(f"/v1/wiki/wikis/{PA}/other/mirror?dry_run=false")
    assert r.status_code == 200 and seen["locked"] is True
    assert [p["title"] for p in svc.list_pages(ALICE, PA, "other")] == ["From folder"]   # indexed right away


def test_h2_mirror_writes_are_safe(tmp_path):
    v = MemVault()
    v.write(f"{wiki_dir(PA, 'notes')}/sub/x.md", "---\ntitle: X\n---\nbody")
    v.write(f"{wiki_dir(PA, 'notes')}/y.md", "---\ntitle: Y\n---\nbody")
    outside = tmp_path / "outside"
    outside.mkdir()
    mir = tmp_path / "mirror"
    target = mir / "personal--alice" / "notes"
    target.mkdir(parents=True)
    (target / "sub").symlink_to(outside)                                  # a link where the folder `sub` must be
    plain = "/ ext4 rw 0 0"
    with pytest.raises(WikiError) as e:
        M.mirror(v, PA, "notes", str(mir), dry_run=False, mounts=plain)
    assert e.value.code == "wiki.mirror_path" and list(outside.iterdir()) == []
    (target / "sub").unlink()
    (target / "y.md.tmp-1").symlink_to(outside / "pwned")                  # the old predictable temp name is not used any more
    M.mirror(v, PA, "notes", str(mir), dry_run=False, mounts=plain)
    assert not (outside / "pwned").exists() and (target / "y.md").read_text().startswith("---")
    assert oct((target / "y.md").stat().st_mode & 0o777) == "0o640"
    assert not [n for n in os.listdir(target) if n.startswith(".tmp-")]


def test_h2_is_fuse_fails_closed_when_mounts_are_unreadable(monkeypatch):
    def boom(*a, **k):
        raise OSError("no /proc")
    monkeypatch.setattr(M, "open", boom, raising=False)
    assert M.is_fuse("/srv/anything") is True
    with pytest.raises(WikiError) as e:
        M.mirror(MemVault(), PA, "notes", "/srv/anything", dry_run=False)
    assert e.value.code == "wiki.mirror_fuse"
