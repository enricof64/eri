#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Tests of extractors/ (PDF, EPUB, Outlook .msg) on permissive libraries.

    cd eri-brain-ingest && python -m pytest test_extractors.py -q

The PDF fixtures in fixtures/ carry their ground truth in
fixtures/pdf_truth.json; they were generated with LibreOffice (prose, two
columns, table) and reportlab (form, slide badges, OCR'd scan, rotated text,
hard hyphenation, ligature glyphs). The .msg fixtures are synthetic OLE files.
The EPUBs are built here. How they compare with pymupdf / ebooklib /
extract-msg on real documents: docs/benchmarks/pdf-epub-msg.md.
"""
from __future__ import annotations

import collections
import io
import json
import re
import sys
import unicodedata
import zipfile
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# No importorskip: these libraries are in .github/requirements-ci.txt, and a
# suite that silently skips is how a broken extractor reaches the image.
from extractors import epub, msg, pdf  # noqa: E402

TRUTH = json.loads((FIX / "pdf_truth.json").read_text())


def words(t: str) -> list[str]:
    return [w.lower() for w in re.findall(r"\w+", unicodedata.normalize("NFC", t))]


def f1(a: list[str], b: list[str]) -> float:
    ca, cb = collections.Counter(a), collections.Counter(b)
    inter = sum((ca & cb).values())
    return 2 * inter / (len(a) + len(b)) if inter else 0.0


def pdf_text(name: str) -> str:
    return "\n".join(pdf.page_texts((FIX / f"{name}.pdf").read_bytes()))


# ── PDF ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(TRUTH))
def test_pdf_words_match_ground_truth(name):
    got = words(pdf_text(name))
    want = words(TRUTH[name])
    # table: LibreOffice writes «Elettricità» and «2.550,00» as they are, the
    # only loss is the row order of one merged cell; everything else is exact.
    assert f1(want, got) >= (0.97 if name == "table" else 0.999), (name, pdf_text(name)[:300])


@pytest.mark.parametrize("name", sorted(TRUTH))
def test_pdf_reading_order_follows_the_document(name):
    """Every truth line appears, and in order (two columns read column by column)."""
    text = re.sub(r"\s+", " ", pdf_text(name))
    pos = -1
    for line in TRUTH[name].split("\n"):
        line = re.sub(r"\s+", " ", line).strip()
        if name == "table" and line[:1].isupper() and " " in line and line.split()[0] in {"Voce", "Affitto", "Elettricità", "Assicurazione", "Spesa", "Trasporti"}:
            continue  # cells: covered by the word test above
        idx = text.find(line, pos + 1)
        assert idx > pos, (name, line, text[:400])
        pos = idx


def test_italian_accents_survive():
    text = pdf_text("prose_it")
    for w in ("città", "perché", "più", "È necessario", "caffè", "tè", "università", "ventitré"):
        assert w in text


def test_ligatures_are_expanded():
    text = pdf_text("ligature")
    assert not re.search("[ﬀ-ﬆ]", text)
    for w in ("ufficio", "finanziario", "verificato", "efficienza", "flusso", "official", "affluent", "offers"):
        assert w in text


def test_line_end_hyphenation_is_rejoined():
    text = pdf_text("hyphen")
    for w in ("rendiconto", "sull'andamento", "attenzione"):
        assert w in text
    assert "-\n" not in text


def test_badge_and_label_are_separate_words():
    """«1» and «Plan» are two text objects 1.5 pt apart: pymupdf and plain PDFium
    both returned «1Plan»."""
    text = pdf_text("slide")
    for i, w in enumerate(["Plan", "Define", "Estimate", "Control", "Close"], 1):
        assert f"{i} {w}" in text
        assert f"{i}{w}" not in text


def test_invisible_ocr_layer_is_read():
    assert "Verbale di consegna dell'immobile" in pdf_text("scan_ocr")


def test_rotated_text_is_read_whole():
    assert "Documento riservato uso interno" in pdf_text("rotated")


def test_page_count_and_render_for_ocr():
    data = (FIX / "scan_ocr.pdf").read_bytes()
    with pdf.PdfPages(data) as doc:
        assert len(doc) == 1
        png = doc.render_png(0, dpi=150)
    from PIL import Image
    img = Image.open(io.BytesIO(png))
    assert img.format == "PNG"
    # A4 at 150 dpi
    assert abs(img.size[0] - 1240) <= 2 and abs(img.size[1] - 1754) <= 2


def test_pages_end_with_a_line_break():
    """Joined with "\n" by ingest.py, page boundaries become blank lines: the
    RAG chunker prefers to cut there (pymupdf behaved the same way)."""
    pages = pdf.page_texts((FIX / "twocol.pdf").read_bytes())
    assert all(p.endswith("\n") for p in pages if p)


def test_unreadable_pdf_raises():
    with pytest.raises(Exception):
        pdf.page_texts(b"%PDF-1.4 not really a pdf")


def test_clean_rules():
    assert pdf.clean("il rendi-\nconto") == "il rendiconto\n"
    assert pdf.clean("Amministra-\nzione") == "Amministrazione\n"
    # a fragment that already has a hyphen is a compound: keep it
    assert pdf.clean("Saint-Vallier-\nde-Thiey") == "Saint-Vallier-\nde-Thiey"
    # numbers and capitals are not hyphenation
    assert pdf.clean("2019-\n2020") == "2019-\n2020"
    assert pdf.clean("ABC-\nDEF") == "ABC-\nDEF"
    assert pdf.clean("ﬁnanza\r\nok") == "finanza\nok"


def test_mojibake_page_is_reread_with_pdfminer():
    """PDFium decodes TrueType fonts without /Encoding as Mac Roman on some
    files («dÈtails»); that page, and only that page, comes from pdfminer."""
    pages = ["Les dÈtails du rËglement et la conformitÈ", "pagina pulita"]
    with mock.patch.object(pdf, "_pdfminer_pages",
                           return_value={0: "Les détails du règlement et la conformité"}) as pm:
        out = pdf._repair_mojibake(b"%PDF", pages)
    pm.assert_called_once_with(b"%PDF", [0])
    assert out == ["Les détails du règlement et la conformité", "pagina pulita"]


def test_mojibake_fallback_keeps_pdfium_when_pdfminer_is_worse():
    pages = ["Les dÈtails du rËglement et la conformitÈ"]
    with mock.patch.object(pdf, "_pdfminer_pages", return_value={0: ""}):
        assert pdf._repair_mojibake(b"%PDF", pages) == pages
    with mock.patch.object(pdf, "_pdfminer_pages", side_effect=RuntimeError("boom")):
        assert pdf._repair_mojibake(b"%PDF", pages) == pages


def test_clean_text_never_triggers_the_fallback():
    with mock.patch.object(pdf, "_pdfminer_pages") as pm:
        pdf._repair_mojibake(b"%PDF", ["È necessario: perché la città è PIÙ grande. ÈÀ"])
    pm.assert_not_called()


def test_pymupdf_is_opt_in_only(monkeypatch):
    pdf._use_pymupdf.cache_clear()
    monkeypatch.setattr(pdf, "ENGINE", "auto")
    assert pdf.engine_name() == "pdfium"
    pdf._use_pymupdf.cache_clear()
    monkeypatch.setattr(pdf, "ENGINE", "pymupdf")
    monkeypatch.setitem(sys.modules, "pymupdf", None)  # not installed
    assert pdf.engine_name() == "pdfium"
    pdf._use_pymupdf.cache_clear()


# ── EPUB ──────────────────────────────────────────────────────────────────

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="{opf}" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def xhtml(title: str, body: str) -> str:
    return (f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml">'
            f"<head><title>{title}</title><style>p{{margin:0}}</style></head><body>{body}</body></html>")


def make_epub(files: dict[str, str | bytes], opf_path: str = "OEBPS/content.opf") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER.format(opf=opf_path))
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def epub3() -> bytes:
    """Spine order differs from manifest order; nav (nested TOC) is NOT in the
    spine; an image; a non-linear notes file; NCX too; hrefs with %20 and ../."""
    opf = """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Libro</dc:title></metadata>
  <manifest>
    <item id="notes" href="text/notes.xhtml" media-type="application/xhtml+xml"/>
    <item id="c2" href="text/cap%202.xhtml" media-type="application/xhtml+xml"/>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="c1" href="text/cap1.xhtml" media-type="application/xhtml+xml"/>
    <item id="img" href="img/cover.png" media-type="image/png"/>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="css" href="style.css" media-type="text/css"/>
  </manifest>
  <spine toc="ncx">
    <itemref idref="c1"/>
    <itemref idref="notes" linear="no"/>
    <itemref idref="c2"/>
  </spine>
</package>"""
    nav = xhtml("Indice", '<nav epub:type="toc"><ol><li><a href="text/cap1.xhtml">Capitolo primo</a>'
                          '<ol><li><a href="text/cap1.xhtml#s1">Sezione uno</a></li></ol></li>'
                          '<li><a href="text/cap%202.xhtml">Capitolo secondo</a></li></ol></nav>')
    c1 = xhtml("Capitolo primo", '<h1>Capitolo primo</h1><p>La città è antica.</p>'
                                 '<img src="../img/cover.png" alt="copertina"/><p>Perché? Perché sì.</p>')
    c2 = xhtml("Capitolo secondo", "<h1>Capitolo secondo</h1><p>Il caffè è pronto.</p><p>Fine.</p>")
    notes = xhtml("Note", "<p>Nota 1: fonte archivio.</p>")
    return make_epub({
        "OEBPS/content.opf": opf, "OEBPS/nav.xhtml": nav, "OEBPS/text/cap1.xhtml": c1,
        "OEBPS/text/cap 2.xhtml": c2, "OEBPS/text/notes.xhtml": notes,
        "OEBPS/img/cover.png": b"\x89PNG\r\n\x1a\n" + b"\0" * 32,
        "OEBPS/toc.ncx": "<ncx><navMap><navPoint><navLabel><text>Capitolo primo</text></navLabel></navPoint></navMap></ncx>",
        "OEBPS/style.css": "p { color: red }",
    })


def test_epub_follows_the_spine_and_skips_the_toc():
    text = epub.epub_text(epub3())
    order = ["Capitolo primo", "La città è antica.", "Perché? Perché sì.",
             "Capitolo secondo", "Il caffè è pronto.", "Fine.", "Nota 1: fonte archivio."]
    pos = -1
    for s in order:
        idx = text.find(s, pos + 1)
        assert idx > pos, (s, text)
        pos = idx
    assert "Sezione uno" not in text          # nav document is not content
    assert "color" not in text                # no CSS
    assert "copertina" not in text            # alt text is not body text


def test_epub_block_elements_do_not_glue_words():
    body = "<table><tr><td>Totale</td><td>1.234</td></tr></table><p>Prezzo</p><p>Quantità</p>"
    opf = ('<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
           '<item id="a" href="a.xhtml" media-type="application/xhtml+xml"/></manifest>'
           '<spine><itemref idref="a"/></spine></package>')
    text = epub.epub_text(make_epub({"content.opf": opf, "a.xhtml": xhtml("T", body)}, "content.opf"))
    assert "PrezzoQuantità" not in text and "Totale1.234" not in text
    assert {"Prezzo", "Quantità", "Totale", "1.234"} <= set(text.split())


def test_epub2_with_ncx_only_and_manifest_documents_outside_the_spine():
    opf = """<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><manifest>
      <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
      <item id="a" href="a.html" media-type="application/xhtml+xml"/>
      <item id="b" href="b.html" media-type="application/xhtml+xml"/>
    </manifest><spine toc="ncx"><itemref idref="a"/></spine></package>"""
    data = make_epub({"OPS/book.opf": opf, "OPS/a.html": xhtml("A", "<p>Primo</p>"),
                      "OPS/b.html": xhtml("B", "<p>Dimenticato dallo spine</p>"),
                      "OPS/toc.ncx": "<ncx/>"}, "OPS/book.opf")
    text = epub.epub_text(data)
    assert text.index("Primo") < text.index("Dimenticato dallo spine")


def test_epub_without_container_falls_back_to_all_html():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ch1.xhtml", xhtml("x", "<p>Uno</p>"))
        z.writestr("ch2.xhtml", xhtml("y", "<p>Due</p>"))
    assert epub.epub_text(buf.getvalue()).split() == ["x", "Uno", "y", "Due"]


def test_epub_broken_chapter_does_not_lose_the_book(monkeypatch):
    real = epub.html_text
    def flaky(data):
        if b"Rotto" in data:
            raise ValueError("bad chapter")
        return real(data)
    monkeypatch.setattr(epub, "html_text", flaky)
    opf = ('<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
           '<item id="a" href="a.xhtml" media-type="application/xhtml+xml"/>'
           '<item id="b" href="b.xhtml" media-type="application/xhtml+xml"/></manifest>'
           '<spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
    data = make_epub({"c.opf": opf, "a.xhtml": xhtml("A", "<p>Rotto</p>"), "b.xhtml": xhtml("B", "<p>Sano</p>")}, "c.opf")
    assert "Sano" in epub.epub_text(data)


def test_epub_zip_bomb_is_refused(monkeypatch):
    monkeypatch.setattr(epub, "_MAX_UNCOMPRESSED", 100)
    with pytest.raises(ValueError):
        epub.epub_text(epub3())


# ── Outlook .msg ──────────────────────────────────────────────────────────

def test_msg_unicode_plain_body_with_recipients_and_date():
    text = msg.msg_text((FIX / "plain_unicode.msg").read_bytes())
    lines = text.split("\n")
    assert lines[0] == "Subject: Verbale riunione: però è già approvato"
    assert lines[1] == "From: Maria Bianchi <maria.bianchi@example.org>"
    assert lines[2] == "To: Luca Verdi <luca.verdi@example.org>"
    assert lines[3] == "Cc: Anna Neri <anna.neri@example.org>"
    assert lines[4] == "Date: 2024-03-15 09:30"
    assert "la città ospiterà l'evento a maggio." in text
    assert "\r" not in text and "\x00" not in text


def test_msg_ansi_properties_and_html_only_body():
    text = msg.msg_text((FIX / "ansi_html.msg").read_bytes())
    assert "Subject: Fattura n. 42 – scadenza" in text
    assert "From: Ufficio Contabilità <contabilita@example.org>" in text
    assert "la fattura n. 42 scade il 30 aprile." in re.sub(r"\s+", " ", text)
    assert "1.234,00 €" in text
    assert "color:red" not in text and "<p>" not in text


def test_msg_compressed_rtf_only_body():
    text = msg.msg_text((FIX / "rtf_only.msg").read_bytes())
    assert "Promemoria: consegna del progetto venerdì alle 10." in text


def test_msg_not_an_ole_file_raises():
    with pytest.raises(Exception):
        msg.msg_text(b"not an outlook message")


def test_msg_extract_msg_is_opt_in_and_degrades_gracefully(monkeypatch):
    data = (FIX / "plain_unicode.msg").read_bytes()
    monkeypatch.setattr(msg, "ENGINE", "extract-msg")
    monkeypatch.setitem(sys.modules, "extract_msg", None)   # not installed
    assert msg.msg_text(data).startswith("Subject: Verbale riunione")


# ── wiring in ingest.py ───────────────────────────────────────────────────

def _ingest():
    import test_support  # the offline loader: no network, no database
    return test_support


def test_ingest_routes_pdf_epub_msg_to_the_new_extractors():
    TI = _ingest()
    ING = TI.ING
    t = TI._run(ING.extract_text((FIX / "prose_it.pdf").read_bytes(), "Relazione.pdf"))
    assert "La città di Torino è famosa" in t
    t = TI._run(ING.extract_text(epub3(), "Libro.epub"))
    assert "Il caffè è pronto." in t
    t = TI._run(ING.extract_text((FIX / "plain_unicode.msg").read_bytes(), "Mail.msg"))
    assert t.startswith("Subject: Verbale riunione")


def test_ingest_sends_rendered_pages_of_a_scanned_pdf_to_ocr():
    import pypdfium2 as pdfium
    import types
    doc = pdfium.PdfDocument.new()
    for _ in range(2):
        doc.new_page(595, 842)                    # no text layer: a "scan"
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()

    posted = []

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"text": f"pagina {len(posted)}", "ocr_confidence": 0.9, "ocr_min_confidence": 0.8}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, content=None):
            posted.append((url, content))
            return _Resp()

    TI = _ingest()
    ING = TI.load_ingest()
    ING.httpx = types.SimpleNamespace(AsyncClient=_Client)
    text = TI._run(ING.extract_pdf(buf.getvalue(), "scan.pdf"))
    assert text == "pagina 1\n\npagina 2"
    assert len(posted) == 2
    assert all(url.endswith("/ocr") and body.startswith(b"\x89PNG") for url, body in posted)


def test_without_ocr_url_an_image_is_skipped_with_a_clear_log(caplog):
    TI = _ingest()
    ING = TI.load_ingest(OCR_PROXY_URL="")
    called = []
    ING.httpx = mock.Mock(AsyncClient=lambda *a, **k: called.append(1))
    with caplog.at_level("WARNING", logger="ingest"):
        text = TI._run(ING._extract_image_ocr(b"\x89PNG", "scan.png"))
    assert text == "" and not called
    assert "OCR_PROXY_URL is not set" in caplog.text


def test_without_stt_url_audio_is_skipped_with_a_clear_log(caplog):
    TI = _ingest()
    ING = TI.load_ingest(SPEACHES_URL="")
    called = []
    ING.httpx = mock.Mock(AsyncClient=lambda *a, **k: called.append(1))
    with caplog.at_level("WARNING", logger="ingest"):
        text = TI._run(ING._transcribe_audio_path("/nonexistent.wav", "note.wav"))
    assert text == "" and not called
    assert "SPEACHES_URL is not set" in caplog.text
