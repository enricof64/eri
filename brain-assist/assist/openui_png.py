# SPDX-License-Identifier: AGPL-3.0-only
"""A `ui` card (issue #354) as a PNG, for the channels that cannot run the
viewer: WhatsApp gets the card as an image, its short text as the caption.

The page is the SAME sandboxed viewer document the apps show
(`artifacts/render.document`, light theme, nonce'd scripts, CSP with no
network), laid out 420 px wide at twice the size. It is drawn by the
Chromium of the Gotenberg service (`--profile convert`, see docker-compose.yml)
through its screenshot route: nothing is installed in brain-assist and no
browser runs in this process. Gotenberg refuses private addresses and the
page itself may not load anything (`default-src 'none'`).

Off unless `OPENUI_WHATSAPP` is on AND a renderer URL is set
(`OPENUI_RENDER_URL`, default `CONVERT_URL`). Any failure — renderer down,
slower than `OPENUI_PNG_TIMEOUT_S` (8 s), a reply that is not a PNG, an image
too tall or too heavy — returns None: the caller sends the text instead.
"""
from __future__ import annotations

import asyncio
import logging
import os
import struct
from typing import Any, Dict, Optional, Tuple

import httpx

from . import http
from .lang import default_lang

log = logging.getLogger("brain-assist.openui_png")

ROUTE = "/forms/chromium/screenshot/html"
WIDTH = 840                       # 420 CSS px at zoom 2 (render.UI_SHOT_CSS)
MAX_BYTES = 3 * 1024 * 1024
MAX_HEIGHT = 6000                 # px: a longer card is a document, not an image
PNG_SIG = b"\x89PNG\r\n\x1a\n"

_SEM: Optional[asyncio.Semaphore] = None


def base_url() -> str:
    return (os.getenv("OPENUI_RENDER_URL") or os.getenv("CONVERT_URL") or "").strip().rstrip("/")


def enabled() -> bool:
    on = (os.getenv("OPENUI_WHATSAPP") or "").strip().lower() in ("1", "true", "yes", "on")
    return on and bool(base_url())


def timeout_s() -> float:
    try:
        return min(30.0, max(1.0, float(os.getenv("OPENUI_PNG_TIMEOUT_S", "8"))))
    except ValueError:
        return 8.0


def png_size(data: bytes) -> Optional[Tuple[int, int]]:
    """(width, height) of a PNG, None when `data` is not one."""
    if len(data) < 24 or not data.startswith(PNG_SIG) or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def _sem() -> asyncio.Semaphore:
    global _SEM
    if _SEM is None:
        _SEM = asyncio.Semaphore(2)          # one Chromium, a small queue
    return _SEM


async def render(art: Dict[str, Any], version: Dict[str, Any], lang: Optional[str] = None) -> Optional[bytes]:
    """The card as PNG bytes, or None (the caller falls back to text)."""
    if not enabled():
        return None
    from .artifacts import render as viewer
    try:
        doc, _ = viewer.document(art, version, theme="light", lang=lang or default_lang(), shot=True)
    except Exception:  # noqa: BLE001 - a broken artifact is just «no image»
        log.exception("openui_png: documento non generato")
        return None
    form = {"width": str(WIDTH), "height": "600", "format": "png", "clip": "false",
            "skipNetworkIdleEvent": "true", "waitForExpression": "window.__eriReady === true"}
    files = {"files": ("index.html", doc.encode(), "text/html")}
    t = timeout_s()
    try:
        async with _sem():
            r = await asyncio.wait_for(http.client().post(base_url() + ROUTE, data=form, files=files,
                                                          timeout=t), timeout=t)
    except (asyncio.TimeoutError, httpx.HTTPError) as e:
        log.warning("openui_png: renderer non disponibile (%s)", type(e).__name__)
        return None
    if r.status_code != 200:
        log.warning("openui_png: renderer HTTP %s", r.status_code)
        return None
    data = r.content
    size = png_size(data)
    if size is None or len(data) > MAX_BYTES or size[1] > MAX_HEIGHT:
        log.warning("openui_png: immagine scartata (%s byte, %s)", len(data), size)
        return None
    return data
