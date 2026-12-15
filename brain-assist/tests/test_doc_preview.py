# SPDX-License-Identifier: MPL-2.0
"""SPEC §939: in-app preview of Office files, spreadsheets, images and text in the artifact card. Everything is synthetic."""
import asyncio
import io
import re

import pytest

pytest.importorskip("pypdfium2")
openpyxl = pytest.importorskip("openpyxl")
from PIL import Image  # noqa: E402

from assist.artifacts import doc_preview, pdf_preview, render  # noqa: E402
from assist.convert import engine  # noqa: E402
from test_pdf_preview import make_pdf  # noqa: E402

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture(autouse=True)
def fresh():
    pdf_preview.clear_cache()
    doc_preview.clear_cache()
    yield
    pdf_preview.clear_cache()
    doc_preview.clear_cache()


def run(coro):
    return asyncio.run(coro)


def card(version, lang="en", type_="file"):
    v = {"type": type_, "title": "Notes", "content": "summary", "size": len(version.get("data") or b""), **version}
    v = run(doc_preview.prepare(v))
    return render.document({"type": type_, "title": "Notes"}, v, lang=lang)[0]


def xlsx(sheets: dict, formulas=False) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def png(size=(40, 30)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(b, "PNG")
    return b.getvalue()


def test_kind_of():
    assert doc_preview.kind_of("pdf", "a.pdf", "application/pdf") == "pdf"
    assert doc_preview.kind_of("file", "a.odt", "application/x") == "office"
    assert doc_preview.kind_of("pptx", "", "") == "office"
    assert doc_preview.kind_of("file", "t.csv", "text/csv") == "sheet"
    assert doc_preview.kind_of("file", "a.JPG", "") == "image"
    assert doc_preview.kind_of("file", "run.py", "text/plain") == "text"
    assert doc_preview.kind_of("file", "a.zip", "application/zip") is None


def test_sheet_native_tabs_and_caps(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PREVIEW_SHEET_MAX_ROWS", "10")
    rows = [["name", "qty"]] + [[f"item <{i}>", i] for i in range(40)]
    html = card({"data": xlsx({"Stock": rows, "Empty": [[None]], "Two": [["a", 1.5]]}), "filename": "stock.xlsx", "mime": XLSX},
                type_="xlsx")
    assert 'id="sh0"' in html and 'id="sh1"' in html and "Stock" in html
    assert "First 10 rows of 41." in html
    assert "item &lt;3&gt;" in html and "item <3>" not in html          # cells are escaped
    assert "<script" not in html


def test_sheet_cell_and_column_caps(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PREVIEW_SHEET_MAX_COLS", "3")
    monkeypatch.setenv("ARTIFACT_PREVIEW_SHEET_CELL_CHARS", "20")
    html = card({"data": xlsx({"S": [["x" * 100, 2, 3, 4, 5]]}), "filename": "w.xlsx", "mime": XLSX}, type_="xlsx")
    assert "x" * 20 + "…" in html and "x" * 21 not in html and "First 3 columns." in html


def test_csv_is_a_table():
    html = card({"data": b"a;b\n1;2\n3;4\n", "filename": "d.csv", "mime": "text/csv"})
    assert "<table>" in html and "<td>a</td>" in html


def test_xlsx_without_cached_values_goes_the_pdf_way(monkeypatch):
    wb = openpyxl.Workbook()
    wb.active["A1"] = "=1+1"                      # a formula nobody calculated: no cached value
    b = io.BytesIO()
    wb.save(b)
    monkeypatch.setenv("CONVERT_URL", "http://converter.invalid")
    called = []

    async def fake(name, raw, timeout=None):
        called.append(name)
        return make_pdf(1)
    monkeypatch.setattr(engine, "office_to_pdf", fake)
    html = card({"data": b.getvalue(), "filename": "f.xlsx", "mime": XLSX}, type_="xlsx")
    assert called and "data:image/jpeg" in html


def test_zip_bomb_is_refused_without_parsing():
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/big.xml", b"0" * (210 * 1024 * 1024))
    assert doc_preview._sheets({"data": b.getvalue(), "filename": "b.xlsx"}) is None


def test_office_converted_once_and_cached(monkeypatch):
    monkeypatch.setenv("CONVERT_URL", "http://converter.invalid")
    calls = []

    async def fake(name, raw, timeout=None):
        calls.append((name, timeout))
        return make_pdf(3)
    monkeypatch.setattr(engine, "office_to_pdf", fake)
    v = {"data": b"PK\x03\x04docx-bytes", "filename": "report.docx", "mime": "application/zip"}
    html = card(v)
    assert html.count("data:image/jpeg") == 3 and calls[0][0] == "document.docx" and calls[0][1] == 45
    card(v)
    assert len(calls) == 1


@pytest.mark.parametrize("exc,line", [(engine.ConvertError("the converter did not answer within 45 s"), "too complex"),
                                      (engine.ConvertError("the converter refused the file (500)"), "cannot be read"),
                                      (engine.ConvertError("the converter is not reachable right now"), "No preview on this server")])
def test_conversion_failures_degrade_to_the_card(monkeypatch, exc, line):
    monkeypatch.setenv("CONVERT_URL", "http://converter.invalid")

    async def boom(name, raw, timeout=None):
        raise exc
    monkeypatch.setattr(engine, "office_to_pdf", boom)
    html = card({"data": b"PK\x03\x04x", "filename": "r.pptx", "mime": "application/zip"})
    assert "data:image/jpeg" not in html and line in html and "Use Download to save the file." in html


def test_converter_not_configured(monkeypatch):
    monkeypatch.delenv("CONVERT_URL", raising=False)
    html = card({"data": b"PK\x03\x04x", "filename": "r.odt", "mime": "application/zip"}, lang="fr")
    assert "Aperçu indisponible sur ce serveur." in html


def test_conversion_input_ceiling(monkeypatch):
    monkeypatch.setenv("CONVERT_URL", "http://converter.invalid")
    monkeypatch.setenv("ARTIFACT_PREVIEW_CONVERT_MAX_INPUT_MB", "1")
    html = card({"data": b"x" * (1024 * 1024 + 1), "filename": "r.rtf", "mime": "application/rtf"})
    assert "too large" in html


def test_image_original_bytes_not_recompressed():
    data = png()
    html = card({"data": data, "filename": "p.png", "mime": "image/png"})
    import base64
    assert base64.b64encode(data).decode() in html and 'class="big"' in html


def test_big_image_is_reduced_with_exif_rotation(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PREVIEW_IMAGE_MAX_BYTES", "100000")        # the ceiling is the minimum: use a noisy image
    import os
    im = Image.frombytes("RGB", (600, 300), os.urandom(600 * 300 * 3))
    exif = Image.Exif()
    exif[0x0112] = 6                                                          # rotate 90 on display
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95, exif=exif)
    assert len(b.getvalue()) > 100_000
    monkeypatch.setenv("ARTIFACT_PREVIEW_IMAGE_MAX_PX", "400")
    html = card({"data": b.getvalue(), "filename": "p.jpg", "mime": "image/jpeg"})
    m = re.search(r'src="data:image/jpeg;base64,([A-Za-z0-9+/=]+)"', html)
    import base64
    out = Image.open(io.BytesIO(base64.b64decode(m.group(1))))
    assert out.size == (200, 400) and "Image reduced" in html


def test_svg_in_an_img_only():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>alert(1)</script><rect width="10" height="10"/></svg>'
    html = card({"data": svg, "filename": "s.svg", "mime": "image/svg+xml"})
    assert "data:image/svg+xml;base64," in html and "<script" not in html


def test_undecodable_image_falls_back():
    html = card({"data": b"\x00\x00\x00\x18ftypheic" + b"x" * 50, "filename": "h.heic", "mime": "image/heic"})
    assert "the image cannot be read" in html


def test_text_is_escaped_and_capped(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PREVIEW_TEXT_MAX_CHARS", "1000")
    html = card({"data": ("<script>x</script>\n" + "line\n" * 500).encode(), "filename": "n.md", "mime": "text/markdown"})
    assert "&lt;script&gt;" in html and "<script>x" not in html and "first 1000 characters of" in html


def test_binary_blob_named_txt_is_not_shown():
    html = card({"data": b"\x00\x01\x02" * 50, "filename": "n.txt", "mime": "text/plain"})
    assert "<pre>" not in html


def test_active_text_is_never_drawn():
    for name, mime in (("p.html", "text/html"), ("d.xml", "application/xml"), ("x.xhtml", "")):
        assert doc_preview.kind_of("file", name, mime) is None
    html = card({"data": b"<html><script>alert(1)</script></html>", "filename": "p.html", "mime": "text/html"})
    assert "alert(1)" not in html and "<pre>" not in html


def test_unknown_type_is_the_plain_card():
    html = card({"data": b"PK\x03\x04", "filename": "a.zip", "mime": "application/zip"})
    assert "Use Download to save the file." in html and 'class="view"' not in html and "class=\"pages\"" not in html


def test_policy_unchanged_and_only_data_urls():
    for v in ({"data": png(), "filename": "p.png", "mime": "image/png"},
              {"data": b"a,b\n1,2\n", "filename": "d.csv", "mime": "text/csv"},
              {"data": b"hello", "filename": "n.txt", "mime": "text/plain"}):
        html = card(v)
        assert "http://" not in html and "https://" not in html and "<script" not in html
        assert not re.search(r'(href|src)="(?!data:image/(png|jpeg);base64,[A-Za-z0-9+/=]+")', html)
        assert "default-src &#x27;none&#x27;" in html and "connect-src &#x27;none&#x27;" in html
