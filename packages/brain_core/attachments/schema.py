# SPDX-License-Identifier: AGPL-3.0-only
"""The one channel out of the sandbox: a single JSON object with a FIXED schema and a maximum length.

The gate never trusts it: `validate` rebuilds a clean `Extract` from the parsed object (unknown keys dropped,
types and sizes checked, text cleaned again, image bytes checked by magic) or raises `SchemaError`.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List

from .policy import Limits, sniff
from .textclean import clean_text

SCHEMA_VERSION = 1


class SchemaError(ValueError):
    pass


@dataclass
class Image:
    mime: str
    width: int
    height: int
    data: bytes


@dataclass
class Extract:
    kind: str
    text: str = ""
    images: List[Image] = field(default_factory=list)
    truncated: bool = False
    stats: Dict[str, int] = field(default_factory=dict)


def ok_line(kind: str, text: str, images: List[Dict[str, Any]], truncated: bool, stats: Dict[str, int]) -> bytes:
    return json.dumps({"v": SCHEMA_VERSION, "ok": True, "kind": kind, "text": text, "images": images,
                       "truncated": bool(truncated), "stats": stats}, ensure_ascii=True).encode() + b"\n"


def err_line(reason: str) -> bytes:
    return json.dumps({"v": SCHEMA_VERSION, "ok": False, "reason": str(reason)[:64]}).encode() + b"\n"


def _int(v: Any, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise SchemaError("bad int")
    return v


def validate(raw: bytes, limits: Limits = Limits()) -> Extract:
    """Parse the sandbox output. Returns an Extract for ok=true; raises `Rejected` (a SchemaError carrying the
    sandbox's reason) for ok=false; SchemaError for anything malformed."""
    if len(raw) > limits.max_output_bytes:
        raise SchemaError("output_too_large")
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise SchemaError("output_not_json") from None
    if not isinstance(obj, dict) or obj.get("v") != SCHEMA_VERSION:
        raise SchemaError("output_bad_version")
    if obj.get("ok") is not True:
        reason = obj.get("reason")
        raise Rejected(reason if isinstance(reason, str) and reason.isascii() and len(reason) <= 64 else "sandbox_error")
    kind = obj.get("kind")
    if not isinstance(kind, str) or len(kind) > 16:
        raise SchemaError("bad kind")
    text = obj.get("text")
    if not isinstance(text, str) or len(text) > limits.max_text_chars + 64:
        raise SchemaError("bad text")
    text, _ = clean_text(text)
    imgs = obj.get("images")
    if not isinstance(imgs, list) or len(imgs) > limits.max_images:
        raise SchemaError("bad images")
    out: List[Image] = []
    for im in imgs:
        if not isinstance(im, dict):
            raise SchemaError("bad image")
        try:
            data = base64.b64decode(str(im.get("b64", "")), validate=True)
        except ValueError:
            raise SchemaError("bad image data") from None
        mime = im.get("mime")
        magic = sniff(data)
        if mime not in ("image/png", "image/jpeg") or magic not in ("png", "jpeg") or mime != f"image/{magic}":
            raise SchemaError("bad image type")
        w = _int(im.get("width"), 1, limits.out_image_side)
        h = _int(im.get("height"), 1, limits.out_image_side)
        out.append(Image(mime, w, h, data))
    stats_in = obj.get("stats") if isinstance(obj.get("stats"), dict) else {}
    stats = {str(k)[:24]: v for k, v in list(stats_in.items())[:16] if isinstance(v, int) and not isinstance(v, bool)}
    return Extract(kind=kind, text=text, images=out, truncated=bool(obj.get("truncated")), stats=stats)


class Rejected(SchemaError):
    """The sandbox refused the file (ok=false) with a reason code."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
