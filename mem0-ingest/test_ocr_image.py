# SPDX-License-Identifier: AGPL-3.0-only
"""OCR_MAX_SIDE: images are shrunk before OCR (extractors/ocr_image.py).

Synthetic images only (no personal data, no network). The quality benchmark on
real documents is docs/benchmarks/ocr-max-side.md; these tests pin the
mechanics: never upscale, keep the aspect, upright first, never break an input.
"""
from __future__ import annotations

import io
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from extractors import ocr_image  # noqa: E402


def _img(w, h, fmt="JPEG", mode="RGB", exif_orientation=None):
    im = Image.new(mode, (w, h), "white" if mode in ("RGB", "L") else (255, 255, 255, 0))
    buf = io.BytesIO()
    kw = {}
    if exif_orientation:
        ex = Image.Exif()
        ex[0x0112] = exif_orientation
        kw["exif"] = ex.tobytes()
    im.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _size(data):
    with Image.open(io.BytesIO(data)) as im:
        return im.size, im.format


def test_max_side_env(monkeypatch):
    monkeypatch.delenv("OCR_MAX_SIDE", raising=False)
    assert ocr_image.max_side() == ocr_image.DEFAULT_MAX_SIDE
    for raw, want in (("0", 0), ("-5", 0), ("abc", 0), ("2800", 2800), ("300", ocr_image.MIN_MAX_SIDE)):
        monkeypatch.setenv("OCR_MAX_SIDE", raw)
        assert ocr_image.max_side() == want, raw


def test_target_size_keeps_aspect_and_never_upscales():
    assert ocr_image.target_size(4000, 3000, 2800) == (2800, 2100)
    assert ocr_image.target_size(3000, 4000, 2800) == (2100, 2800)
    assert ocr_image.target_size(2800, 100, 2800) is None          # exactly the cap
    assert ocr_image.target_size(1000, 800, 2800) is None          # smaller: untouched
    assert ocr_image.target_size(14028, 9920, 2800) == (2800, 1980)
    assert ocr_image.target_size(4000, 3000, 0) is None            # off


def test_large_jpeg_is_shrunk_and_stays_jpeg():
    data = _img(4000, 3000)
    out, info = ocr_image.shrink(data, 2800)
    assert info == (4000, 3000, 2800, 2100)
    assert _size(out) == ((2800, 2100), "JPEG")


def test_small_or_disabled_is_the_same_bytes():
    data = _img(1200, 900)
    assert ocr_image.shrink(data, 2800) == (data, None)
    big = _img(4000, 3000)
    assert ocr_image.shrink(big, 0) == (big, None)


def test_exif_orientation_is_applied_before_resizing():
    # stored 4000×3000 landscape, tagged «rotate 90°»: the page is portrait
    data = _img(4000, 3000, exif_orientation=6)
    out, info = ocr_image.shrink(data, 2800)
    assert info[2:] == (2100, 2800)
    assert _size(out)[0] == (2100, 2800)
    with Image.open(io.BytesIO(out)) as im:
        assert im.getexif().get(0x0112, 1) == 1                    # no stale tag


def test_png_scan_stays_lossless_and_transparency_is_flattened():
    data = _img(3600, 5000, fmt="PNG", mode="RGBA")
    out, info = ocr_image.shrink(data, 2800)
    (w, h), fmt = _size(out)
    assert fmt == "PNG" and max(w, h) == 2800
    with Image.open(io.BytesIO(out)) as im:
        assert im.mode == "RGB" and im.getpixel((10, 10)) == (255, 255, 255)


def test_16bit_tiff_becomes_8bit_grey_png():
    im = Image.new("I;16", (5000, 3000))
    buf = io.BytesIO()
    im.save(buf, format="TIFF")
    out, info = ocr_image.shrink(buf.getvalue(), 2800)
    with Image.open(io.BytesIO(out)) as o:
        assert o.format == "PNG" and o.mode == "L" and o.size == (2800, 1680)


def test_garbage_is_sent_unchanged():
    junk = b"not an image at all" * 10
    assert ocr_image.shrink(junk, 2800) == (junk, None)
    assert ocr_image.shrink(b"", 2800) == (b"", None)


# ── wiring in ingest.py ───────────────────────────────────────────────────

class _Resp:
    def raise_for_status(self):
        pass

    def json(self):
        return {"text": "ok", "ocr_confidence": 0.9, "ocr_min_confidence": 0.8}


def _client(posted):
    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, content=None):
            posted.append(content)
            return _Resp()
    return _Client


@pytest.mark.parametrize("cap,want", [("2800", (2800, 2100)), ("0", (4000, 3000))])
def test_ingest_sends_the_shrunk_photo(monkeypatch, cap, want):
    import test_support
    monkeypatch.setenv("OCR_MAX_SIDE", cap)
    ING = test_support.load_ingest()
    posted = []
    ING.httpx = types.SimpleNamespace(AsyncClient=_client(posted))
    text = test_support._run(ING._extract_image_ocr(_img(4000, 3000), "photo.jpg"))
    assert text == "ok"
    assert _size(posted[0])[0] == want
