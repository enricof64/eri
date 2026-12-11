# SPDX-License-Identifier: AGPL-3.0-only
"""Images of the turn (P3 "Eyes"): screenshot, camera, gallery.

Rules:
- the image lives ONLY in memory (session, TTL 30 min): never on disk, never
  in the logs. Only sizes, bytes and source go in the logs;
- allowed formats: JPEG, PNG, WebP; at most 3 MB decoded;
- if the long side exceeds 1024 px and Pillow is present, it is reduced to 896 px JPEG q80
  (measured on 2026-10-06 on eri-tastiera: 896 px JPEG ~385 prompt tokens and
  1.8 s; full PNG 1080x2400 ~2,571 tokens and 6 s). Without Pillow it passes as is.
"""
from __future__ import annotations

import base64
import binascii
import io
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from .errors import ApiError

try:  # optional: without Pillow no reduction, the image passes untouched
    from PIL import Image as _PIL
except Exception:  # noqa: BLE001
    _PIL = None

log = logging.getLogger("brain-assist.vision")

MAX_BYTES = 3 * 1024 * 1024
MAX_SIDE = 1024
TARGET_SIDE = 896
JPEG_QUALITY = 80
ALLOWED = {"image/jpeg", "image/png", "image/webp"}
SOURCES = ("screen", "camera", "gallery")


@dataclass
class TurnImage:
    mime: str
    b64: str
    source: str
    width: Optional[int]
    height: Optional[int]
    nbytes: int
    ms: float
    resized: bool = False
    # Pictures that go to the model together with this one (tiles of a tall
    # screenshot, further attached pictures): the turn has a single image slot.
    caption: str = ""
    parts: list = field(default_factory=list, repr=False)
    bundle: bool = False

    def data_url(self) -> str:
        return f"data:{self.mime};base64,{self.b64}"

    def info(self) -> dict:
        """What can be shown/logged: never the content."""
        return {"source": self.source, "mime": self.mime, "bytes": self.nbytes,
                "w": self.width, "h": self.height, "resized": self.resized}


def _sniff(raw: bytes) -> Optional[str]:
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def norm_source(source: Optional[str]) -> str:
    s = (source or "").strip().lower()
    return s if s in SOURCES else "screen"


def from_b64(data_b64: str, mime: Optional[str], source: Optional[str]) -> TurnImage:
    t0 = time.perf_counter()
    data_b64 = (data_b64 or "").strip()
    if data_b64.startswith("data:") and "," in data_b64:      # tolerates a data URL
        data_b64 = data_b64.split(",", 1)[1]
    if not data_b64:
        raise ApiError(422, "image.empty", "data_b64 is empty")
    if len(data_b64) > (MAX_BYTES * 4) // 3 + 8:
        raise ApiError(413, "image.too_large", "image larger than 3 MB")
    try:
        raw = base64.b64decode(data_b64, validate=False)
    except (binascii.Error, ValueError):
        raise ApiError(422, "image.invalid", "data_b64 is not valid base64")
    return from_bytes(raw, mime, source, t0)


def from_bytes(raw: bytes, mime: Optional[str], source: Optional[str],
               t0: Optional[float] = None, max_bytes: int = MAX_BYTES) -> TurnImage:
    """`max_bytes` > 3 MB only for photos attached as FILES («Condividi con
    ERI»): the original stays for Paperless/Nextcloud, the model still gets
    a reduced version (above 3 MB it is always re-encoded)."""
    t0 = t0 or time.perf_counter()
    mime = (mime or "").split(";")[0].strip().lower() or None
    if mime == "image/jpg":
        mime = "image/jpeg"
    if mime is not None and mime not in ALLOWED:
        raise ApiError(415, "image.unsupported", "mime must be image/jpeg, image/png or image/webp")
    if len(raw) > max(max_bytes, MAX_BYTES) or (len(raw) > MAX_BYTES and _PIL is None):
        raise ApiError(413, "image.too_large", "image larger than 3 MB")
    real = _sniff(raw)
    if real is None:
        raise ApiError(422, "image.invalid", "not a JPEG, PNG or WebP image")
    # We trust the bytes, not the label: a PNG declared as JPEG goes to the model
    # as PNG (otherwise the data URL lies and the server's decoder may fail).
    mime = real
    src = norm_source(source)
    w = h = None
    resized = False
    if _PIL is not None:
        try:
            im = _PIL.open(io.BytesIO(raw))
            w, h = im.size
            if max(w, h) > MAX_SIDE or len(raw) > MAX_BYTES:
                im.thumbnail((TARGET_SIDE, TARGET_SIDE))
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=JPEG_QUALITY, optimize=True)
                raw, mime, resized = buf.getvalue(), "image/jpeg", True
                w, h = im.size
        except ApiError:
            raise
        except Exception as e:  # noqa: BLE001 — immagine corrotta
            raise ApiError(422, "image.invalid", f"cannot decode image ({type(e).__name__})")
    img = TurnImage(mime=mime, b64=base64.b64encode(raw).decode("ascii"), source=src,
                    width=w, height=h, nbytes=len(raw),
                    ms=round((time.perf_counter() - t0) * 1000, 1), resized=resized)
    log.info("immagine ricevuta: %s", img.info())
    return img


def label(img: TurnImage, foreground_app: Optional[str] = None) -> str:
    """The line that tells the model what it is looking at."""
    if img.source == "camera":
        return "(Immagine: la fotocamera del telefono adesso)"
    if img.source == "gallery":
        return "(Immagine allegata dall'utente)"
    app = (foreground_app or "").strip()
    return "(Immagine: lo schermo del telefono adesso" + (f", app {app})" if app else ")")


def placeholder(source: str) -> str:
    return f"[immagine: {source}]"
