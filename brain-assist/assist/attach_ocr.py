# SPDX-License-Identifier: AGPL-3.0-only
"""OCR of scanned PDFs and unviewable images attached to a turn (SPEC §691).

The server's `ocr-proxy` (`OCR_PROXY_URL`, the same variable that feeds the «OCR
documenti» row of `/v1/integrations`) splits PDFs into pages and runs
PaddleOCR on CPU. Contract: `POST <url>/ocr`, body = the raw file bytes, header
`X-Filename: name.ext` (without it the proxy assumes `.pdf`), answer JSON
`{text, ocr_engine, ocr_confidence}`.

- `ATTACHMENT_OCR`: `auto` (default: on when `OCR_PROXY_URL` is set), `on`
  (same, but a missing URL is reported as "OCR not configured"), `off`.
  The URL is operator configuration, never a value from a request: the file
  goes only to the service the operator named.
- `ATTACHMENT_OCR_MAX_PAGES` (10, the proxy's own cap) pages are sent,
  `ATTACHMENT_OCR_TIMEOUT_S` (240) is the whole call, `ATTACHMENT_OCR_MIN_CHARS`
  (25) is the average characters per page under which a PDF counts as scanned.
- Never silent: every failure becomes a `Result.reason` the caller shows the
  model ("OCR unavailable: …"); the text is DATA and goes through
  `wrap_untrusted` like any other extraction.
- Blocking (httpx sync): callers run `attachments.from_bytes` in a thread.
"""

from __future__ import annotations

import io
import logging
import os
from dataclasses import dataclass
from typing import Optional

import httpx

log = logging.getLogger("brain-assist.attach-ocr")


@dataclass
class Result:
    text: Optional[str] = None
    reason: str = ""  # why there is no text (empty when there is)
    engine: str = ""
    confidence: Optional[float] = None
    pages_sent: Optional[int] = None


def _int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except ValueError:
        return default


def mode() -> str:
    m = os.getenv("ATTACHMENT_OCR", "auto").strip().lower()
    return m if m in ("auto", "on", "off") else "auto"


def base_url() -> str:
    return os.getenv("OCR_PROXY_URL", "").strip().rstrip("/")


def max_pages() -> int:
    return max(1, _int("ATTACHMENT_OCR_MAX_PAGES", 10))


def timeout_s() -> float:
    return float(max(5, _int("ATTACHMENT_OCR_TIMEOUT_S", 240)))


def min_chars_per_page() -> int:
    return max(1, _int("ATTACHMENT_OCR_MIN_CHARS", 25))


def enabled() -> bool:
    return mode() != "off" and bool(base_url())


def unavailable_reason() -> str:
    """Why OCR cannot even be tried (empty when it can)."""
    if mode() == "off":
        return "OCR is switched off (ATTACHMENT_OCR=off)"
    if not base_url():
        return "OCR is not configured on this server"
    return ""


def _first_pages(raw: bytes, n: int) -> bytes:
    """The PDF cut to its first `n` pages (so time and the proxy's cap are ours)."""
    import pypdf

    r = pypdf.PdfReader(io.BytesIO(raw))
    if len(r.pages) <= n:
        return raw
    w = pypdf.PdfWriter()
    for i in range(n):
        w.add_page(r.pages[i])
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def run(raw: bytes, name: str, pdf_pages: Optional[int] = None) -> Result:
    """OCR one PDF or image. Never raises."""
    why = unavailable_reason()
    if why:
        return Result(reason=why)
    send, pages_sent = raw, None
    if pdf_pages:
        pages_sent = min(pdf_pages, max_pages())
        if pdf_pages > pages_sent:
            try:
                send = _first_pages(raw, pages_sent)
            except Exception as e:  # noqa: BLE001 — the proxy will cut it itself
                log.info("ocr: taglio pagine non riuscito (%s)", type(e).__name__)
    try:
        r = httpx.post(
            base_url() + "/ocr",
            content=send,
            headers={"X-Filename": name or "file.pdf", "Content-Type": "application/octet-stream"},
            timeout=httpx.Timeout(timeout_s(), connect=5.0),
            follow_redirects=False,
        )
    except httpx.TimeoutException:
        return Result(reason=f"OCR too slow (over {int(timeout_s())} s)")
    except httpx.HTTPError as e:
        log.info("ocr: servizio non raggiungibile (%s)", type(e).__name__)
        return Result(reason="OCR service unreachable")
    if r.status_code >= 400:
        log.info("ocr: HTTP %s", r.status_code)
        return Result(reason=f"the OCR service answered with an error (HTTP {r.status_code})")
    try:
        body = r.json()
    except ValueError:
        return Result(reason="invalid answer from the OCR service")
    text = str(body.get("text") or "").strip() if isinstance(body, dict) else ""
    if not text:
        return Result(reason="OCR recognised no text (blank, too dark or illegible pages)", pages_sent=pages_sent)
    conf = body.get("ocr_confidence")
    return Result(
        text=text,
        engine=str(body.get("ocr_engine") or ""),
        confidence=float(conf) if isinstance(conf, (int, float)) else None,
        pages_sent=pages_sent,
    )
