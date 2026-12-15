# SPDX-License-Identifier: MPL-2.0
"""The converter behind `convert_file` (SPEC §81): a Gotenberg service.

Gotenberg is an optional compose service (`--profile convert`, pinned image,
memory-capped). brain-assist only talks to `CONVERT_URL`; nothing is
installed in the brain-assist image. Routes used:

- `POST /forms/chromium/convert/html`  — one `index.html` (HTML, and every
  text-like source rendered to HTML here first: Markdown, code, images)
- `POST /forms/libreoffice/convert`    — office documents (docx, odt, xlsx…)

The documents are the person's own files, but they may reference remote
resources: the service runs with `--chromium-deny-private-ips` and
`--libreoffice-deny-private-ips` (no fetch into the LAN, SSRF) and with the
download-from and webhook features off (see docker-compose.yml).

Errors raise `ConvertError` with a short reason for the model; the file's
content never goes to the log.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
from typing import Dict, Optional, Tuple

import httpx

from .. import http

log = logging.getLogger("brain-assist.convert")

ENGINE_NAME = "Gotenberg"

OFFICE_EXT = frozenset({"doc", "docx", "odt", "rtf", "xls", "xlsx", "ods", "ppt", "pptx", "odp",
                        "wpd"})
# A4 in inches (Gotenberg's default paper is US Letter)
PAPER = {"a4": ("8.27", "11.7"), "letter": ("8.5", "11")}

_SEM: Optional[asyncio.Semaphore] = None


class ConvertError(Exception):
    """A message for the MODEL (and, through the loop guard, the person)."""


def base_url() -> str:
    return (os.getenv("CONVERT_URL") or "").strip().rstrip("/")


def enabled() -> bool:
    return bool(base_url())


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(float(os.getenv(name, str(default)))))
    except ValueError:
        return default


def max_input_bytes() -> int:
    return _int_env("CONVERT_MAX_BYTES", 25 * 1024 * 1024)


def timeout_s() -> float:
    return float(_int_env("CONVERT_TIMEOUT_S", 90))


def paper() -> Tuple[str, str]:
    return PAPER.get((os.getenv("CONVERT_PAPER") or "a4").strip().lower(), PAPER["a4"])


def _sem() -> asyncio.Semaphore:
    # One conversion at a time by default: Chromium and LibreOffice are the
    # memory-hungry part of the stack.
    global _SEM
    if _SEM is None:
        _SEM = asyncio.Semaphore(_int_env("CONVERT_CONCURRENCY", 1))
    return _SEM


def page_count(pdf: bytes) -> Optional[int]:
    """Pages of a PDF (pypdf when installed, else a count of page objects)."""
    try:
        import pypdf  # type: ignore
        return len(pypdf.PdfReader(io.BytesIO(pdf)).pages)
    except Exception:  # noqa: BLE001 — a count is a nicety, never an error
        n = len(re.findall(rb"/Type\s*/Page(?![s\w])", pdf))
        return n or None


async def _post(path: str, files: Dict[str, Tuple[str, bytes, str]],
                data: Dict[str, str], timeout: Optional[float] = None) -> bytes:
    url = base_url()
    if not url:
        raise ConvertError("file conversion is not configured on this server")
    tmo = float(timeout or timeout_s())
    async with _sem():
        try:
            r = await http.client().post(
                url + path, files=[("files", f) for f in files.values()], data=data,
                timeout=httpx.Timeout(tmo, connect=5.0))
        except httpx.TimeoutException:
            raise ConvertError(f"the converter did not answer within {int(tmo)} s")
        except httpx.HTTPError as e:
            log.warning("convert: converter unreachable (%s)", type(e).__name__)
            raise ConvertError("the converter is not reachable right now")
    if r.status_code != 200:
        # Gotenberg's error body is a short sentence; never the document
        why = " ".join((r.text or "").split())[:160]
        log.warning("convert: %s answered %s", path, r.status_code)
        raise ConvertError(f"the converter refused the file ({r.status_code}"
                           + (f": {why}" if why else "") + ")")
    body = r.content
    if not body.startswith(b"%PDF-"):
        raise ConvertError("the converter did not return a PDF")
    return body


async def html_to_pdf(html: bytes, wait_ms: int = 0) -> bytes:
    """HTML (one self-contained page) -> PDF with Chromium, backgrounds printed."""
    w, h = paper()
    data = {"paperWidth": w, "paperHeight": h, "printBackground": "true"}
    if wait_ms:
        data["waitDelay"] = f"{int(wait_ms)}ms"
    return await _post("/forms/chromium/convert/html",
                       {"index.html": ("index.html", html, "text/html")}, data)


async def office_to_pdf(name: str, raw: bytes, timeout: Optional[float] = None) -> bytes:
    """An office document -> PDF with LibreOffice. `name` keeps its extension:
    LibreOffice picks the import filter from it. `timeout`: a shorter budget than CONVERT_TIMEOUT_S (the in-app preview)."""
    return await _post("/forms/libreoffice/convert",
                       {name: (name, raw, "application/octet-stream")}, {}, timeout)
