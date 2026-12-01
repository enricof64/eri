# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §156: page provenance of PDF chunks. Offline: small PDFs generated
here (Helvetica text, no fonts embedded), no network, no database.

    python3 -m pytest mem0-ingest/test_pages.py -q
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pages  # noqa: E402
from extractors import pdf as pdfx  # noqa: E402
from test_support import _run, load_ingest  # noqa: E402


def make_pdf(pages_lines: list[list[str]]) -> bytes:
    """A minimal valid PDF, one page per list of lines (latin-1 text)."""
    objs: list = []

    def add(b):
        objs.append(b)
        return len(objs)
    cat, pg = add(None), add(None)
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    kids = []
    for lines in pages_lines:
        ops = ["BT /F1 11 Tf 14 TL 50 790 Td"]
        for ln in lines:
            ops.append("(" + ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj T*")
        ops.append("ET")
        data = "\n".join(ops).encode("latin-1")
        c = add(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] "
                        b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>" % (pg, font, c)))
    objs[cat - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pg
    objs[pg - 1] = (b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids)
                    + b"] /Count %d >>" % len(kids))
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, cat, x)
    return bytes(out)


def page_lines(n: int, lines: int = 12) -> list[str]:
    return [f"Pagina {n} riga {i}: clausola numero {n * 100 + i} del contratto di prova."
            for i in range(lines)]


# ── the matcher ──────────────────────────────────────────────────────────────

def test_exact_join_places_every_page():
    texts = ["Primo foglio con il testo della premessa generale.",
             "Secondo foglio: il canone mensile e le spese condominiali.",
             "Terzo foglio: recesso, foro competente e firme delle parti."]
    full = "\n".join(texts)
    starts = pages.page_starts(full, list(enumerate(texts, 1)))
    assert [p for _o, p in starts] == [1, 2, 3]
    assert [o for o, _p in starts] == [0, len(texts[0]) + 1, len(texts[0]) + len(texts[1]) + 2]
    assert pages.page_at(starts, 0) == 1
    assert pages.page_at(starts, len(full) - 1) == 3


def test_matching_ignores_whitespace_case_and_punctuation():
    """Paperless `content` vs the archived PDF's text layer: same words,
    different line breaks, hyphen spaces and case."""
    pdf_pages = [(1, "INTESTAZIONE STUDIO\nLettera del 3 marzo, oggetto: rinnovo."),
                 (2, "Il rinnovo decorre\ndal primo aprile; il canone resta invariato."),
                 (3, "Distinti saluti.\nFirma del titolare dello studio legale.")]
    content = ("Intestazione studio Lettera del 3 marzo oggetto rinnovo  "
               "il rinnovo decorre dal primo aprile — il canone resta invariato   "
               "distinti saluti firma del titolare dello studio legale")
    starts = pages.page_starts(content, pdf_pages)
    assert [p for _o, p in starts] == [1, 2, 3]
    assert content[starts[1][0]:].lower().startswith("il rinnovo")


def test_repeated_header_matches_the_page_being_looked_for():
    head = "Studio Esempio srl - via Roma 1 - documento riservato. "
    texts = [head + f"Contenuto proprio della pagina numero {w} con dettagli." for w in
             ("uno", "due", "tre")]
    full = "\n\n".join(texts)
    starts = pages.page_starts(full, list(enumerate(texts, 1)))
    assert [p for _o, p in starts] == [1, 2, 3]
    assert full[starts[2][0]:].startswith(head + "Contenuto proprio della pagina numero tre")


def test_missing_and_blank_pages_are_skipped_not_invented():
    texts = ["Prima pagina con il testo che esiste davvero nel documento.", "",
             "Questa pagina non e' nel testo indicizzato affatto, mai.",
             "Quarta pagina: anche questa esiste davvero nel documento."]
    full = texts[0] + "\n" + texts[3]
    starts = pages.page_starts(full, list(enumerate(texts, 1)))
    assert [p for _o, p in starts] == [1, 4]


def test_slice_starts_carries_the_running_page():
    starts = [[0, 1], [100, 2], [250, 3]]
    assert pages.slice_starts(starts, 120, 300) == [[0, 2], [130, 3]]
    assert pages.slice_starts(starts, 0, 100) == [[0, 1]]
    assert pages.slice_starts([[50, 1]], 0, 40) == []


def test_locate_chunks_multi_page_and_overlap():
    texts = [" ".join(page_lines(n, 6)) for n in (1, 2, 3)]
    full = "\n".join(texts)
    # overlapping chunks as eri-rag-api cuts them, one across pages 1-2
    a = full[:300]
    b = full[200:len(texts[0]) + 120]
    c = full[len(texts[0]) + len(texts[1]) + 10:]
    got = pages.locate_chunks(full, list(enumerate(texts, 1)), [a, b, c, "testo che non esiste da nessuna parte"])
    assert got == [(1, 1), (1, 2), (3, 3), None]


# ── extraction records the pages ─────────────────────────────────────────────

def extract(ing, data: bytes, name: str):
    """(text, PDF_PAGES) read inside the same task, as the connectors do:
    `asyncio.run` gives every run its own context."""
    async def go():
        t = await ing.extract_text(data, name)
        return t, ing.PDF_PAGES.get()
    return _run(go())


@pytest.fixture
def ing():
    return load_ingest()


def test_text_layer_pdf_records_its_pages(ing):
    data = make_pdf([page_lines(1), page_lines(2), page_lines(3)])
    text, got = extract(ing, data, "contratto.pdf")
    assert [n for n, _t in got] == [1, 2, 3]
    starts = pages.page_starts(text, got)
    assert [p for _o, p in starts] == [1, 2, 3]
    assert text[starts[1][0]:].startswith("Pagina 2 riga 0")


def test_a_non_pdf_clears_the_pages(ing):
    async def go():
        await ing.extract_text(make_pdf([page_lines(1)]), "a.pdf")
        first = ing.PDF_PAGES.get()
        await ing.extract_text(b"testo semplice " * 20, "nota.txt")
        return first, ing.PDF_PAGES.get()
    first, after = _run(go())
    assert first and after == []


def test_ocr_pages_keep_their_numbers_when_one_is_blank(ing, monkeypatch):
    """The OCR branch joins only non-empty pages: page 2 blank must not shift
    page 3 to «page 2»."""
    data = make_pdf([["x"], ["y"], ["z"]])        # sparse: < PDF_CHARS_PER_PAGE
    answers = iter(["Testo letto dall'OCR sulla prima pagina del documento.", "",
                    "Testo letto dall'OCR sulla terza pagina del documento."])

    class _Resp:
        def __init__(self, t):
            self._t = t

        def raise_for_status(self):
            pass

        def json(self):
            return {"text": self._t, "ocr_engine": "test", "ocr_confidence": 0.9}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            return _Resp(next(answers))

    monkeypatch.setattr(ing, "httpx", types.SimpleNamespace(AsyncClient=_Client))
    text, got = extract(ing, data, "scansione.pdf")
    assert [n for n, _t in got] == [1, 3]
    starts = pages.page_starts(text, got)
    assert [p for _o, p in starts] == [1, 3]


# ── rag_ingest sends page_starts per part, text and hash untouched ──────────

def _capture(ing, monkeypatch, max_chars=None):
    posts = []

    async def _post(path, **kw):
        posts.append(kw["json"])
        return types.SimpleNamespace(json=lambda: {"status": "queued"})

    async def _no_tag(*a, **k):
        return None, None
    monkeypatch.setattr(ing, "_rag_post", _post)
    monkeypatch.setattr(ing, "auto_tag", _no_tag)
    if max_chars:
        monkeypatch.setattr(ing, "RAG_PART_MAX_CHARS", max_chars)
    return posts


def test_rag_ingest_page_starts_one_part(ing, monkeypatch):
    posts = _capture(ing, monkeypatch)
    texts = ["\n".join(page_lines(n)) for n in (1, 2)]
    full = "\n".join(texts)
    assert _run(ing.rag_ingest(full, "nextcloud", "c.pdf", "/d/c.pdf", "pdf",
                               content_hash="h", pages=list(enumerate(texts, 1))))
    (p,) = posts
    assert p["text"] == full and p["content_hash"] == "h"
    assert p["page_starts"] == [[0, 1], [len(texts[0]) + 1, 2]]


def test_rag_ingest_page_starts_are_relative_to_each_part(ing, monkeypatch):
    posts = _capture(ing, monkeypatch, max_chars=1500)
    texts = ["\n".join(page_lines(n)) for n in range(1, 6)]
    full = "\n\n".join(texts)
    assert _run(ing.rag_ingest(full, "nextcloud", "b.pdf", "/d/b.pdf", "pdf",
                               content_hash="h", pages=list(enumerate(texts, 1))))
    assert len(posts) > 1
    assert "".join(p["text"] for p in posts) == full
    for p in posts:
        ps = p["page_starts"]
        assert ps[0][0] == 0
        for off, page in ps:
            # every page start lands on the first line of that page
            assert p["text"][off:].lstrip().startswith(f"Pagina {page} riga") or off == 0


def test_rag_ingest_without_pages_sends_no_page_field(ing, monkeypatch):
    posts = _capture(ing, monkeypatch)
    assert _run(ing.rag_ingest("x" * 500, "nextcloud", "n.txt", "/d/n.txt", content_hash="h"))
    assert "page_starts" not in posts[0]


def test_paperless_single_page_needs_no_download(ing):
    got = _run(ing.paperless_pages(None, {}, "7", {"mime_type": "application/pdf", "page_count": 1}, "testo"))
    assert got == [(1, "testo")]
    assert _run(ing.paperless_pages(None, {}, "7", {"mime_type": "image/png"}, "t")) is None


def test_generated_pdf_is_read_page_by_page():
    texts = pdfx.page_texts(make_pdf([page_lines(1, 2), page_lines(2, 2)]))
    assert len(texts) == 2 and texts[1].startswith("Pagina 2 riga 0")
