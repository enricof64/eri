# SPDX-License-Identifier: AGPL-3.0-only
"""Shrink an image before it is sent to OCR.

paddle-ocr (PP-OCRv6 on OpenVINO, CPU) keeps buffers sized for the LARGEST
input it has seen and caches kernels per shape, so a 48-megapixel phone photo
costs memory long after its request, and time while it runs. Text detection
does not need that many pixels: the longest side is capped at
``OCR_MAX_SIDE`` (aspect kept, never upscaled) before the image leaves
ingest. The cap and its default come from a benchmark on real document photos
and scans: docs/benchmarks/ocr-max-side.md.

The EXIF orientation is applied first (the OCR service decodes with OpenCV,
which honours it; a re-encoded image without the tag must already be upright).
Anything that cannot be decoded, or is already small enough, is returned
UNCHANGED: this step may only ever make an input smaller, never break it.
"""
from __future__ import annotations

import io
import logging
import os
from typing import Optional, Tuple

log = logging.getLogger("ingest.ocr_image")

# 0 = off: on real scans the text drifted beyond the noise floor (no ground
# truth there), so it is opt-in. Numbers: docs/benchmarks/ocr-max-side.md.
DEFAULT_MAX_SIDE = 0
MIN_MAX_SIDE = 1000        # below this small print becomes unreadable: refused
JPEG_QUALITY = 95


def max_side() -> int:
    """`OCR_MAX_SIDE`: the cap in pixels; 0 or empty = off. A value below
    MIN_MAX_SIDE is raised to it (a typo must not destroy small text)."""
    raw = os.getenv("OCR_MAX_SIDE", "").strip()
    if not raw:
        return DEFAULT_MAX_SIDE
    try:
        v = int(raw)
    except ValueError:
        log.warning("OCR_MAX_SIDE=%r is not an integer: OCR images are not shrunk", raw)
        return 0
    if v <= 0:
        return 0
    return max(v, MIN_MAX_SIDE)


def target_size(width: int, height: int, cap: int) -> Optional[Tuple[int, int]]:
    """The new (w, h) with the longest side = cap, or None when no shrink is due."""
    if cap <= 0 or width <= 0 or height <= 0 or max(width, height) <= cap:
        return None
    scale = cap / float(max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def shrink(data: bytes, cap: Optional[int] = None) -> Tuple[bytes, Optional[Tuple[int, int, int, int]]]:
    """(bytes to send, (w0, h0, w1, h1) when resized else None)."""
    cap = max_side() if cap is None else cap
    if cap <= 0 or not data:
        return data, None
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as im:
            w0, h0 = im.size
            # cheap check on the header before decoding anything (a rotation
            # does not change the longest side)
            if max(w0, h0) <= cap:
                return data, None
            fmt = (im.format or "").upper()
            img = ImageOps.exif_transpose(im)
            size = target_size(img.width, img.height, cap)
            if size is None:
                return data, None                      # upright and small enough: untouched
            img = _flat(img)
            img = img.resize(size, Image.LANCZOS, reducing_gap=3.0)
            out = io.BytesIO()
            if fmt in ("JPEG", "MPO", "WEBP"):
                # photos: JPEG at high quality, no chroma subsampling
                img.save(out, format="JPEG", quality=JPEG_QUALITY, subsampling=0)
            else:
                # scans (PNG, TIFF…): lossless
                img.save(out, format="PNG")
            return out.getvalue(), (w0, h0, size[0], size[1])
    except Exception as e:  # noqa: BLE001 - never block OCR on the shrink step
        log.warning("OCR image not shrunk (%s): sent as is", type(e).__name__)
        return data, None


def _flat(img):
    """RGB or L: transparency flattened on white (OCR reads dark on light)."""
    from PIL import Image
    if img.mode in ("RGB", "L"):
        return img
    if img.mode in ("RGBA", "LA", "P", "PA"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    if img.mode.startswith("I;16") or img.mode in ("I", "F"):
        return img.convert("L")
    return img.convert("RGB")
