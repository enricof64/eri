# SPDX-License-Identifier: AGPL-3.0-only
"""Import and export (SPEC §806.10): round trip, zip safety, SiYuan cleaning, PDF-as-wiki, dry run, isolation."""
from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest

from wikilib import transfer as T
from wikilib.access import AllowAll
from wikilib.index import MemoryWikiIndex
from wikilib.service import WikiError, WikiService
from wikilib.vault import MemVault

ALICE = SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None)
BOB = SimpleNamespace(user_id="bob", scopes=["bob"], write_scopes=None)
SP = "personal:alice"


@pytest.fixture
def svc():
    s = WikiService(MemVault(), MemoryWikiIndex(), AllowAll({"alice": [SP, "personal:alice"], "bob": ["personal:bob"]}),
                    lambda: 1_800_000_000)
    s.create_wiki(ALICE, SP, "notes", "Notes")
    return s


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


def err(fn, *a, **k):
    with pytest.raises(WikiError) as e:
        fn(*a, **k)
    return e.value


def test_export_import_round_trip(svc):
    svc.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Alpha", "body": "see [[Beta]]", "tags": ["x"]})
    svc.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Beta", "body": "b"})
    data = T.export_zip(svc, ALICE, SP, "notes")
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "wiki.json" in names and "alpha.md" in names and not any(n.startswith(".trash") for n in names)
    svc.create_wiki(ALICE, SP, "copy", "Copy")
    dry = T.import_zip(svc, ALICE, SP, "copy", data)
    assert dry["dry_run"] and dry["pages"] == 2 and svc.list_pages(ALICE, SP, "copy") == []
    done = T.import_zip(svc, ALICE, SP, "copy", data, dry_run=False)
    assert done["pages"] == 2
    got = {p["title"]: p for p in svc.list_pages(ALICE, SP, "copy")}
    assert set(got) == {"Alpha", "Beta"} and got["Alpha"]["tags"] == ["x"]
    orig_ids = {p["id"] for p in svc.list_pages(ALICE, SP, "notes")}
    assert not orig_ids & {p["id"] for p in got.values()}            # fresh ids: never two pages with one id
    a = got["Alpha"]["id"]
    assert [o["resolved"] for o in svc.outgoing(ALICE, a)] == [True]


def test_collision_goes_under_a_dated_folder_never_in_place(svc):
    svc.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Alpha", "body": "mine"})
    rep = T.import_zip(svc, ALICE, SP, "notes", zipped({"alpha.md": "# Alpha\n\ntheirs"}), dry_run=False)
    assert rep["collisions"] and rep["into"].startswith("imported-")
    bodies = sorted(p["path"] for p in svc.list_pages(ALICE, SP, "notes"))
    assert "alpha.md" in bodies and any(b.startswith("imported-") for b in bodies)
    assert svc.get_page(ALICE, svc.list_pages(ALICE, SP, "notes")[0]["id"]) is not None


def test_zip_safety(svc):
    z = zipped({"../evil.md": "x", "/abs.md": "x", ".obsidian/app.json": "{}", "__MACOSX/a.md": "x", ".git/c": "x",
                "ok.md": "# ok", "pic.png": b"\x89PNG\r\n\x1a\n", "weird.exe": b"MZ", "huge.md": "z" * (600 * 1024)})
    rep = T.import_zip(svc, ALICE, SP, "notes", z, dry_run=False)
    assert rep["pages"] == 2 and rep["assets"] == 1      # `/abs.md` is read as a relative path, `../evil.md` is dropped
    why = {s["path"]: s["why"] for s in rep["skipped"]}
    assert why["weird.exe"] == "unsupported_type" and why["huge.md"] == "too_large"
    assert sorted(p["path"] for p in svc.list_pages(ALICE, SP, "notes")) == ["abs.md", "ok.md"]
    assert svc.vault.read_bytes(f"personal--alice/notes/_assets/pic.png") == b"\x89PNG\r\n\x1a\n"
    assert err(T.import_zip, svc, ALICE, SP, "notes", b"not a zip").status == 422
    assert err(T.import_zip, svc, ALICE, SP, "notes", b"0" * (33 * 1024 * 1024)).status == 413


def test_isolation_on_transfer(svc):
    svc.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "A", "body": "x"})
    assert err(T.export_zip, svc, BOB, SP, "notes").status == 404
    assert err(T.import_zip, svc, BOB, SP, "notes", zipped({"a.md": "x"}), dry_run=False).status == 404


def test_siyuan_markdown_is_cleaned_and_notebook_import(svc):
    md = ('# Doc\n{: id="20240101120000-abcdefg" updated="1"}\n\nsee ((20240101120000-abcdefg "that block")) and '
          '[a link](siyuan://blocks/20240101120000-hijklmn) end{: style="x"}\n')
    out = T.clean_siyuan(md)
    assert "{:" not in out and "((" not in out and "siyuan://" not in out and "that block" in out and "a link" in out
    rep = T.import_siyuan_notebook(svc, ALICE, SP, "notes", "20240101120000-abcdefg",
                                   lambda box: [("/Guide/Intro", md)], dry_run=False)
    assert rep["pages"] == 1 and svc.list_pages(ALICE, SP, "notes")[0]["title"] == "Intro"
    assert err(T.import_siyuan_notebook, svc, ALICE, SP, "notes", "x'; DROP", lambda b: []).status == 422


def test_pdf_as_wiki_is_reference_and_never_in_the_graph(svc):
    text = "# Engine\n\nOil.\n\n# Brakes\n\nPads."
    seen = []
    rep = T.import_pdf(svc, ALICE, SP, "manual", b"%PDF-1.4 x", "car-manual.pdf", "Car manual",
                       ocr=lambda d, n: seen.append(n) or text, dry_run=False)
    assert rep["pages"] == 2 and seen == ["car-manual.pdf"]
    w = svc.get_wiki(ALICE, SP, "manual")
    assert w["kind"] == "reference"
    pages = svc.list_pages(ALICE, SP, "manual")
    assert len(pages) == 3 and not any(p["graph_eligible"] for p in pages)
    assert all(p["graph_attrs"].get("custom-graph") == "false" for p in pages)
    assert svc.vault.read_bytes("personal--alice/manual/_assets/original/car-manual.pdf").startswith(b"%PDF")
    assert err(T.import_pdf, svc, ALICE, SP, "manual", b"nope", "x.pdf", "x", ocr=lambda d, n: "").status == 422


def test_split_text_fallbacks():
    assert [t for t, _ in T.split_text("a\fb\fc", "M")] == ["M - part 1", "M - part 2", "M - part 3"]
    assert len(T.split_text("para\n\n" * 3000, "M")) > 1
