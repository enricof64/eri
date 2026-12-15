# SPDX-License-Identifier: MPL-2.0
"""SPEC §938: the page-by-page preview of a PDF artifact card. Synthetic PDFs built here (Pillow writes them), nothing real."""
import io
import re

import pytest

pytest.importorskip("pypdfium2")
from PIL import Image  # noqa: E402

from assist.artifacts import pdf_preview, render  # noqa: E402


def make_pdf(pages: int = 3, size=(300, 400), noise: bool = False) -> bytes:
    imgs = []
    for i in range(pages):
        im = Image.new("RGB", size, (255, 255, 255))
        px = im.load()
        for x in range(0, size[0], 7):                      # something to draw, different per page
            for y in range(0, size[1], 11):
                px[x, y] = ((x * 7 + i * 40) % 255, (y * 3) % 255, (i * 90) % 255)
        if noise:
            import os
            im = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))
        imgs.append(im)
    buf = io.BytesIO()
    imgs[0].save(buf, "PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


def card(data: bytes, lang: str = "en"):
    art = {"type": "pdf", "title": "Plans.pdf"}
    v = {"type": "pdf", "title": "Plans.pdf", "content": "PDF «Plans.pdf» (1 KB).", "size": len(data), "data": data}
    return render.document(art, v, lang=lang)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    pdf_preview.clear_cache()
    yield
    pdf_preview.clear_cache()


def test_every_page_is_drawn_and_the_card_stays():
    html, _ = card(make_pdf(4))
    assert html.count('src="data:image/jpeg;base64,') == 4
    assert "Plans.pdf" in html and "Use Download to save the PDF." in html
    assert "Page 4 of 4" in html and "very long" not in html


def test_no_default_page_cap_beyond_the_old_limit():
    p = pdf_preview.preview(make_pdf(25, (120, 160)))
    assert len(p.pages) == 25 and not p.truncated


def test_truncated_by_the_pages_ceiling(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PDF_PREVIEW_PAGES", "2")
    html, _ = card(make_pdf(5))
    assert html.count("data:image/jpeg") == 2
    assert "Pages 2 of 5" in html


def test_truncated_by_the_bytes_ceiling_and_adapts_first(monkeypatch):
    data = make_pdf(6, (600, 800), noise=True)
    full = pdf_preview.preview(data)
    total = sum(len(x) for x in full.pages)
    assert len(full.pages) == 6
    pdf_preview.clear_cache()
    # a budget below the full size: pages are drawn smaller instead of dropped
    monkeypatch.setenv("ARTIFACT_PDF_PREVIEW_MAX_BYTES", str(64 * 1024 + int(total * 0.5)))
    squeezed = pdf_preview.preview(data)
    assert len(squeezed.pages) == 6
    assert sum(len(x) for x in squeezed.pages) < total
    pdf_preview.clear_cache()
    # a budget no tier can meet: truncation with the note
    monkeypatch.setenv("ARTIFACT_PDF_PREVIEW_MAX_BYTES", str(100_000))
    tiny = pdf_preview.preview(data)
    assert tiny.truncated or not tiny.pages


def test_corrupt_falls_back_to_the_card_with_a_reason():
    html, _ = card(b"%PDF-1.4\n" + b"garbage" * 50)
    assert "data:image/jpeg" not in html
    assert "Use Download to save the PDF." in html and "No preview: the PDF cannot be read." in html


def test_not_a_pdf_at_all():
    html, _ = card(b"hello" * 20)
    assert "No preview: the PDF cannot be read." in html


def test_encrypted_is_reported():
    pypdf = pytest.importorskip("pypdf")
    w = pypdf.PdfWriter()
    w.add_blank_page(200, 200)
    w.encrypt("secret-pw")
    buf = io.BytesIO()
    w.write(buf)
    html, _ = card(buf.getvalue(), lang="it")
    assert "data:image/jpeg" not in html and "protetto da password" in html


def test_too_large_input(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PDF_PREVIEW_MAX_INPUT_MB", "1")
    html, _ = card(make_pdf(1) + b"\0" * (1024 * 1024 + 1))
    assert "too large" in html


def test_off_switch_is_the_plain_card(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PDF_PREVIEW_PAGES", "0")
    html, _ = card(make_pdf(2))
    assert "data:image/jpeg" not in html and "No preview" not in html


def test_cache_reuse(monkeypatch):
    calls = []
    real = pdf_preview._run_worker
    monkeypatch.setattr(pdf_preview, "_run_worker", lambda d, c: (calls.append(1), real(d, c))[1])
    data = make_pdf(2)
    a = pdf_preview.preview(data)
    b = pdf_preview.preview(bytes(data))
    assert a is b and len(calls) == 1
    monkeypatch.setenv("ARTIFACT_PDF_PREVIEW_WIDTH", "500")      # other settings = other entry
    pdf_preview.preview(data)
    assert len(calls) == 2


def test_cache_is_byte_bounded(monkeypatch):
    monkeypatch.setenv("ARTIFACT_PDF_PREVIEW_CACHE_MB", "1")
    for n in range(8):
        pdf_preview.preview(make_pdf(1, (300 + n, 400), noise=True))
    assert pdf_preview._cache.size <= 1024 * 1024


def test_worker_crash_degrades(monkeypatch):
    monkeypatch.setattr(pdf_preview, "WORKER", "/nonexistent-worker.py")
    p = pdf_preview.preview(make_pdf(1))
    assert not p.pages and p.reason == "unreadable"


def test_html_safety_under_the_viewer_policy():
    html, nonce = card(make_pdf(2))
    # only data: images, no script, no external reference; CSP unchanged (img-src data: blob:, connect none, no scripts)
    assert "<script" not in html and "http://" not in html and "https://" not in html
    assert not re.search(r'(href|src)="(?!data:image/jpeg;base64,[A-Za-z0-9+/=]+")', html)
    csp = render.csp("pdf", nonce, False)
    assert "img-src data: blob:" in csp and "connect-src 'none'" in csp and "object-src 'none'" in csp
    assert 'content="' + render._html.escape(csp) + '"' in html


def test_localised_notes_exist_for_the_three_languages():
    for d in list(pdf_preview.REASON.values()) + [pdf_preview.TRUNCATED, pdf_preview.PAGE_ALT]:
        assert set(d) == {"it", "en", "fr"}
