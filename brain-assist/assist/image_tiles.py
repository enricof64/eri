# SPDX-License-Identifier: AGPL-3.0-only
"""Tall or wide pictures cut into overlapping tiles for the model (SPEC §868).

The everyday model sees one picture through a fixed vision-token budget
(about 1024 tokens). A long scrolling capture of a phone app (1248 x 3938) is
therefore squeezed to a sliver and small digits become unreadable. Instead of
one squeezed picture the model gets the SAME picture as a top-to-bottom series
of tiles, each one at a readable resolution, labelled «image k, part i/n».

- Only pictures attached as FILES are cut (gallery, share sheet, files): the live
  screen and camera paths keep their single reduced picture, as before.
- A picture is cut when its longer side exceeds `VISION_TILE_TRIGGER_PX` (1600)
  or its aspect ratio exceeds `VISION_TILE_ASPECT` (1.6) and its longer side is
  more than one tile. Everything else is untouched.
- The original is never changed: tiles are re-encoded copies, in memory only.
- Limits (environment): `VISION_TILE_PX` (1024, tile side and the width a wide
  picture is scaled to), `VISION_TILE_OVERLAP` (0.10), `VISION_TILE_MAX_PER_IMAGE`
  (6), `VISION_TILE_MAX_PER_TURN` (12 tiles in one turn, all pictures).
"""
from __future__ import annotations

import base64
import io
import os
from typing import List, Optional, Tuple

try:
    from PIL import Image, ImageOps
except Exception:  # noqa: BLE001
    Image = ImageOps = None  # type: ignore

JPEG_QUALITY = 85
MAX_DECODE_PIXELS = 80_000_000


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except ValueError:
        return default


def tile_px() -> int:
    return max(256, min(2048, _env_int("VISION_TILE_PX", 1024)))


def trigger_px() -> int:
    return max(512, _env_int("VISION_TILE_TRIGGER_PX", 1600))


def aspect_limit() -> float:
    try:
        return max(1.1, float(os.getenv("VISION_TILE_ASPECT", "1.6")))
    except ValueError:
        return 1.6


def overlap() -> float:
    try:
        return min(0.4, max(0.0, float(os.getenv("VISION_TILE_OVERLAP", "0.10"))))
    except ValueError:
        return 0.10


def max_per_image() -> int:
    return max(1, min(24, _env_int("VISION_TILE_MAX_PER_IMAGE", 6)))


def max_per_turn() -> int:
    return max(1, min(64, _env_int("VISION_TILE_MAX_PER_TURN", 12)))


def needs_tiling(w: Optional[int], h: Optional[int]) -> bool:
    if not w or not h:
        return False
    longer, shorter = max(w, h), min(w, h)
    if longer <= tile_px():
        return False
    return longer > trigger_px() or longer / max(1, shorter) > aspect_limit()


def geometry(w: int, h: int, side: Optional[int] = None) -> Tuple[float, List[Tuple[int, int, int, int]]]:
    """(scale, boxes) for a w x h picture. The picture is scaled so that its
    SHORTER side is at most `side` (a tall capture 1248 wide becomes 1024
    wide), then cut along its longer side into boxes of at most `side` with
    `overlap()` shared between neighbours. Boxes are in scaled pixels."""
    side = side or tile_px()
    short = min(w, h)
    scale = min(1.0, side / short) if short > side else 1.0
    sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
    tall = sh >= sw
    long_n, short_n = (sh, sw) if tall else (sw, sh)
    if long_n <= side:
        return scale, [(0, 0, sw, sh)]
    step = max(1, int(side * (1.0 - overlap())))
    starts = list(range(0, long_n - side, step))
    starts.append(long_n - side)             # last tile ends exactly at the edge
    boxes = [(0, s, sw, s + side) if tall else (s, 0, s + side, sh) for s in starts]
    return scale, boxes


def count(w: Optional[int], h: Optional[int]) -> int:
    """How many tiles the whole picture would need (0 = not tiled)."""
    if not needs_tiling(w, h):
        return 0
    return len(geometry(w, h)[1])


def _open(raw: bytes):
    if Image is None:
        return None
    Image.MAX_IMAGE_PIXELS = MAX_DECODE_PIXELS
    im = Image.open(io.BytesIO(raw))
    im = ImageOps.exif_transpose(im)
    return im


def dims(raw: bytes) -> Tuple[Optional[int], Optional[int]]:
    try:
        im = _open(raw)
        return (im.size if im is not None else (None, None))
    except Exception:  # noqa: BLE001
        return None, None


def cut(raw: bytes, parts: Optional[List[int]] = None, side: Optional[int] = None,
        native: bool = False) -> Tuple[List[Tuple[int, bytes]], int]:
    """([(part number from 1, JPEG bytes)], total parts). `parts` selects
    (1-based) which tiles to produce (default all, up to `max_per_image()`
    only when `parts` is None). `native=True`: no downscale (OCR wants the
    real pixels); tiles are then cut at `side` of the original. Never raises:
    an undecodable picture gives ([], 0)."""
    try:
        im = _open(raw)
        if im is None:
            return [], 0
        w, h = im.size
        if native:
            sd = side or min(max(w, h), 1600)
            scale, boxes = 1.0, _native_boxes(w, h, sd)
        else:
            scale, boxes = geometry(w, h, side)
        total = len(boxes)
        if parts is None:
            idx = list(range(1, min(total, max_per_image() if not native else total) + 1))
        else:
            idx = [i for i in parts if 1 <= i <= total]
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        if scale < 1.0:
            im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        out = []
        for i in idx:
            buf = io.BytesIO()
            im.crop(boxes[i - 1]).save(buf, "JPEG", quality=JPEG_QUALITY)
            out.append((i, buf.getvalue()))
        return out, total
    except Exception:  # noqa: BLE001
        return [], 0


def _native_boxes(w: int, h: int, side: int) -> List[Tuple[int, int, int, int]]:
    tall = h >= w
    long_n = h if tall else w
    if long_n <= side:
        return [(0, 0, w, h)]
    step = max(1, int(side * (1.0 - overlap())))
    starts = list(range(0, long_n - side, step)) + [long_n - side]
    return [(0, s, w, s + side) if tall else (s, 0, s + side, h) for s in starts]


def b64(jpeg: bytes) -> str:
    return base64.b64encode(jpeg).decode("ascii")


def budget_note(shown: int, total: int, name: str) -> str:
    return (f"«{name}» has {total} tiles in all, {shown} sent: ask attachment_view for the others "
            f"(parts=…) when they matter.")
