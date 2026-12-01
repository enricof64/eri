# SPDX-License-Identifier: AGPL-3.0-only
"""Notes as Markdown (SPEC §784.2b): export, import (also of a foreign Obsidian vault), the mirror.
Fictional people and content only."""
from __future__ import annotations

import asyncio
import io
import json
import os
import zipfile

import pytest

from conftest import bearer
from test_notes_backend import World, status  # noqa: F401  (the shared test world)

from assist import docstores, notes_backend, notes_markdown as nm

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\1" * 80
INK = b'{"format":"eri-ink","version":1,"strokes":[{"tool":"pen","points":[1,2,0.5]}]}'


@pytest.fixture
def w(fake, client, monkeypatch):
    world = World(fake, monkeypatch)
    yield world
    docstores.reset_cache()
    notes_backend.reset_cache()


# ── pure ───────────────────────────────────────────────────────────────────────────────
def test_front_matter_round_trips_awkward_text():
    n = {"id": 7, "title": 'Plan: "A" #1 — café', "modified": 1_700_000_000, "favorite": True,
         "category": "Work/Q4: plan"}
    text = nm.render_note(n, "line one\n---\nline two\n")
    front, body = nm.parse_note(text)
    assert front["title"] == n["title"] and front["favorite"] is True and front["category"] == n["category"]
    assert front["eri_id"] == 7 and nm._ts(front["modified"]) == 1_700_000_000
    assert body == "line one\n---\nline two\n"


def test_foreign_front_matter_is_read_leniently():
    text = ("---\r\ntags:\r\n  - project\r\n  - idea\r\naliases: [Foo, Bar]\r\nfavorite: yes\r\n"
            "modified: 2024-03-01 10:20\r\nnested:\r\n  deep: 1\r\n---\r\nBody\r\n")
    front, body = nm.parse_note(text)
    assert front["tags"] == ["project", "idea"] and front["aliases"] == ["Foo", "Bar"]
    assert front["favorite"] is True and nm._ts(front["modified"]) == 1_709_288_400
    assert "deep" not in front and body == "Body\r\n"
    assert nm.parse_note("no front matter\n") == ({}, "no front matter\n")
    assert nm.parse_note("---\nnot closed\n")[0] == {}


def test_file_names_are_safe_and_unique():
    assert nm.clean_filename('a/b:c*?"<>|') == "a-b-c------"
    assert "/" not in nm.clean_filename("../../etc/passwd") and nm.clean_filename("  ..  ") == "Untitled"
    assert nm.folder_of("Work/../x") == "Work/x" and nm.folder_of("_attachments/a") == "_attachments_/a"
    taken: set = set()
    assert nm.safe_attachment_name("sub dir/My Pic.PNG", taken) == "My-Pic.PNG"
    assert nm.safe_attachment_name("other/My Pic.PNG", taken) == "My-Pic-2.PNG"
    assert nm.safe_attachment_name("d.ink.json", taken) == "d.ink.json"


class FakeIO:
    """In-memory stand-in for InternalIO, for the mirror."""

    def __init__(self, notes, files=None):
        self.notes, self.f = notes, files or {}

    async def list_all(self):
        return [dict(n) for n in self.notes]

    async def files(self, nid):
        return [{"name": k[1], "mime": "image/png", "size": len(v)} for k, v in sorted(self.f.items()) if k[0] == nid]

    async def read(self, nid, name):
        return self.f[(nid, name)]


def note(i, title, content="body\n", category="", etag=None):
    return {"id": i, "title": title, "content": content, "category": category, "favorite": False,
            "modified": 1_700_000_000 + i, "etag": etag or f"e{i}-{len(content)}"}


# ── the mirror ─────────────────────────────────────────────────────────────────────────
def run(coro):
    return asyncio.run(coro)


def test_mirror_is_one_way_and_never_touches_foreign_files(tmp_path):
    (tmp_path / "mine.txt").write_text("keep me")
    io_ = FakeIO([note(1, "Alpha", category="Work"), note(2, "Beta"), note(3, "Alpha", category="Work")],
                 {(1, "p.png"): PNG})
    sink = nm.LocalDirSink(str(tmp_path))
    r = run(nm.mirror(io_, sink))
    assert r["written"] == 3 and r["conflicts"] == []
    assert (tmp_path / "Work" / "Alpha.md").exists() and (tmp_path / "Work" / "Alpha (3).md").exists()
    assert (tmp_path / "_attachments" / "1" / "p.png").read_bytes() == PNG
    assert (tmp_path / "README-ERI.txt").exists() and (tmp_path / "mine.txt").read_text() == "keep me"
    assert run(nm.mirror(io_, sink))["unchanged"] == 3
    # a title change moves the file; a deleted note disappears; the foreign file stays
    io_.notes[1] = note(2, "Gamma", etag="e2-new")
    del io_.notes[2]
    r = run(nm.mirror(io_, sink))
    assert r["written"] == 1 and r["deleted"] == 1
    assert (tmp_path / "Gamma.md").exists() and not (tmp_path / "Beta.md").exists()
    assert not (tmp_path / "Work" / "Alpha (3).md").exists() and (tmp_path / "mine.txt").exists()


def test_mirror_does_not_overwrite_a_file_it_did_not_write(tmp_path):
    (tmp_path / "Alpha.md").write_text("somebody's own file")
    r = run(nm.mirror(FakeIO([note(1, "Alpha")]), nm.LocalDirSink(str(tmp_path))))
    assert r["conflicts"] == ["Alpha.md"] and r["written"] == 0
    assert (tmp_path / "Alpha.md").read_text() == "somebody's own file"


def test_mirror_refuses_to_delete_when_the_list_looks_emptied(tmp_path):
    notes = [note(i, f"N{i}") for i in range(1, 12)]
    sink = nm.LocalDirSink(str(tmp_path))
    run(nm.mirror(FakeIO(notes), sink))
    r = run(nm.mirror(FakeIO([]), sink))
    assert r["refused"] and r["deleted"] == 0 and (tmp_path / "N1.md").exists()
    r = run(nm.mirror(FakeIO(notes[:4]), sink))                 # more than half gone
    assert r["refused"] and r["deleted"] == 0 and (tmp_path / "N9.md").exists()


def test_mirror_stays_inside_its_folder(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside").mkdir()
    os.symlink(tmp_path / "outside", root / "Work")
    r = None
    with pytest.raises(Exception):
        r = run(nm.mirror(FakeIO([note(1, "Alpha", category="Work")]), nm.LocalDirSink(str(root))))
    assert r is None and list((tmp_path / "outside").iterdir()) == []


def test_mirror_job_is_off_by_default(monkeypatch):
    monkeypatch.delenv("NOTES_MIRROR_ROOTS", raising=False)
    out = run(nm.job({}))
    assert out["status"] == "ok" and "disabled" in out["detail"]
    from assist import jobs
    assert "notes-mirror" in jobs.JOBS


# ── through the routes ─────────────────────────────────────────────────────────────────
def seed(client, headers):
    n = client.post("/v1/notes", json={"content": "Trip\nplan", "category": "Travel/Spain", "favorite": True,
                                       "modified": 1_700_000_000}, headers=headers).json()
    img = client.post(f"/v1/notes/{n['id']}/attachments", files={"file": ("p.png", PNG, "image/png")},
                      headers=headers).json()
    dr = client.post(f"/v1/notes/{n['id']}/drawings", headers=headers, files={
        "png": ("d.png", PNG2, "image/png"), "ink": ("d.json", INK, "application/json")}).json()
    body = f"Trip\nplan\n\n{img['markdown']}\n{dr['markdown']}\n"
    client.put(f"/v1/notes/{n['id']}", json={"content": body}, headers=headers)
    client.post("/v1/notes", json={"content": "Plain\nnote: with colon"}, headers=headers)
    gone = client.post("/v1/notes", json={"content": "Gone\nnote"}, headers=headers).json()
    client.delete(f"/v1/notes/{gone['id']}", headers=headers)
    return n


def export_of(client, headers):
    r = client.get("/v1/notes/export", headers=headers)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(r.content))


def test_export_is_an_obsidian_vault_and_leaves_the_trash_out(client, w):
    n = seed(client, B)
    z = export_of(client, B)
    names = z.namelist()
    assert nm.MANIFEST in names and "Travel/Spain/Trip.md" in names and "Plain.md" in names
    assert not any("Gone" in x for x in names)
    atts = [x for x in names if x.startswith(f"_attachments/{n['id']}/")]
    assert len(atts) == 3 and any(x.endswith(".ink.json") for x in atts)
    text = z.read("Travel/Spain/Trip.md").decode()
    front, body = nm.parse_note(text)
    assert front["title"] == "Trip" and front["category"] == "Travel/Spain" and front["favorite"] is True
    assert "](../../_attachments/" in body and ".attachments." not in body
    assert json.loads(z.read(nm.MANIFEST))["format"] == nm.FORMAT


def test_round_trip_into_another_person_keeps_everything(client, w):
    n = seed(client, B)
    bob_modified = client.get(f"/v1/notes/{n['id']}", headers=B).json()["modified"]
    blob = export_of(client, B)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for name in blob.namelist():
            out.writestr(name, blob.read(name))
    w.users.clear()                      # alice has no Nextcloud: the internal store
    w.refresh()
    assert status(client, A).json()["backend"] == "internal"
    dry = client.post("/v1/notes/import", content=buf.getvalue(), headers=A).json()
    assert dry["apply"] is False and dry["notes"] == 2 and dry["files"] == 3 and dry["created"] == 0
    assert client.get("/v1/notes", headers=A).json()["notes"] == []        # a dry run wrote nothing
    rep = client.post("/v1/notes/import?apply=true", content=buf.getvalue(), headers=A).json()
    assert rep["created"] == 2 and rep["files"] == 3 and rep["errors"] == [] and rep["files_skipped"] == []
    mine = {x["title"]: x for x in client.get("/v1/notes", headers=A).json()["notes"]}
    trip = mine["Trip"]
    assert trip["category"] == "Travel/Spain" and trip["favorite"] is True and trip["modified"] == bob_modified
    import re
    refs = re.findall(r"\]\((\.attachments\.\d+/[^)]+)\)", trip["content"])
    assert len(refs) == 2 and all(r.startswith(f".attachments.{trip['id']}/") for r in refs)
    assert "@ID@" not in trip["content"]
    # the image bytes are there under the new id
    got = client.get(f"/v1/notes/{trip['id']}/attachment", params={"path": refs[0]}, headers=A)
    assert got.status_code == 200 and got.content in (PNG, PNG2)
    assert mine["Plain"]["content"] == "Plain\nnote: with colon"
    # idempotent: the same archive again changes nothing
    again = client.post("/v1/notes/import?apply=true", content=buf.getvalue(), headers=A).json()
    assert again["created"] == 0 and again["already_there"] == 2
    assert len(client.get("/v1/notes", headers=A).json()["notes"]) == 2
    assert n["id"]                                                      # (bob's own notes were never touched)


def vault(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def test_a_foreign_obsidian_vault_imports(client, w):
    w.users.clear()
    w.refresh()
    status(client, A)
    blob = vault({
        ".obsidian/workspace.json": "{}",
        "Projects/Idea.md": "---\ntags: [x]\nmodified: 2024-03-01\n---\n# Idea\nSee ![[pic.png]] and ![r](../assets/pic2.png) and [site](https://example.com/a.png).\n",
        "assets/pic2.png": PNG2,
        "Attachments/pic.png": PNG,
        "Root note.md": "just text\n",
        "Docs/report.pdf": b"%PDF",
        "Docs/Linked.md": "![](report.pdf) ![](missing.png)\n",
        "../evil.md": "x",
        "bad.md": b"\xff\xfe\x00bad",
    })
    rep = client.post("/v1/notes/import?apply=true", content=blob, headers=A).json()
    assert rep["errors"] == [] and rep["created"] == 3
    assert {s["why"] for s in rep["skipped"]} == {"not_utf8"}
    notes = {x["title"]: x for x in client.get("/v1/notes", headers=A).json()["notes"]}
    assert set(notes) == {"Idea", "Root note", "Linked"}
    idea = notes["Idea"]
    assert idea["category"] == "Projects" and idea["modified"] == 1_709_251_200
    assert idea["content"].count(f".attachments.{idea['id']}/") == 2 and "![[" not in idea["content"]
    assert "https://example.com/a.png" in idea["content"]                 # external links stay as they are
    assert "report.pdf" in notes["Linked"]["content"] and "missing.png" in notes["Linked"]["content"]
    assert notes["Root note"]["category"] == ""


def test_import_refuses_what_is_not_a_zip_and_nextcloud_people(client, w):
    w.users.clear()
    w.refresh()
    status(client, A)
    assert client.post("/v1/notes/import", content=b"not a zip", headers=A).status_code == 422


def test_a_person_in_nextcloud_is_told_where_their_markdown_already_is(client, w):
    assert status(client, A).json()["backend"] == "nextcloud"           # alice has a connector in this world
    for r in (client.get("/v1/notes/export", headers=A), client.post("/v1/notes/import", content=b"x", headers=A)):
        assert r.status_code == 409 and r.json()["error"]["code"] == "notes.internal_only"


def test_zip_limits(monkeypatch):
    big = vault({f"n{i}.md": "x" for i in range(5)})
    monkeypatch.setattr(nm, "MAX_MEMBERS", 3)
    with pytest.raises(Exception) as e:
        nm.plan_import(zipfile.ZipFile(io.BytesIO(big)))
    assert getattr(e.value, "code", "") == "notes.import_too_big"
