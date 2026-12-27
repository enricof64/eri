# SPDX-License-Identifier: MPL-2.0
"""Reading one web page for research (SPEC §76, v2 2026-10-25): a chain of readers."""
from __future__ import annotations

import asyncio
import io
import os
import re
from typing import Sequence
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from . import http
from .config import settings
from .tools.web import fetch, html_to_text

MIN_TEXT = 300

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
    "Accept-Language": "it,en;q=0.8"
}

_sleep = asyncio.sleep


def old_reddit(url: str) -> str:
    """New Reddit is a JavaScript shell for a plain reader; old Reddit is HTML."""
    u = urlsplit(url)
    if (u.hostname or "").lower() in ("www.reddit.com", "reddit.com"):
        return urlunsplit((u.scheme, "old.reddit.com", u.path, u.query, ""))
    return url


def main_text(html: str) -> tuple[str, str]:
    """Readability-lite: extract title and main content from HTML.

    Returns (title, text): title from <title> tag, text from the largest
    <article> / <main> / role="main" element, or the whole page if none found.
    Text must be >= MIN_TEXT chars to be used as main content.
    """
    title, full_text = html_to_text(html)

    # The longest <article>, else <main>, else role="main" region.
    for pattern in (r"<article\b[^>]*>(.*?)</article>", r"<main\b[^>]*>(.*?)</main>",
                    r"<(\w+)\b[^>]*role=[\"']main[\"'][^>]*>(.*?)</\1>"):
        best = ""
        for m in re.finditer(pattern, html, re.IGNORECASE | re.DOTALL):
            _, fragment = html_to_text(m.groups()[-1])
            if len(fragment) > len(best):
                best = fragment
        if len(best) >= MIN_TEXT:
            return title, best

    return title, full_text


def pdf_text(body: bytes, max_pages: int = 40) -> str:
    """Extract text from PDF using pypdf.

    Returns extracted text or empty string on any error.
    """
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(body))
        pages = []
        for i, page in enumerate(reader.pages):
            if i >= max_pages:
                break
            text = page.extract_text()
            if text:
                pages.append(text)
        return "\n".join(pages)
    except (ImportError, Exception):
        return ""


def relevant_sections(text: str, terms: Sequence[str], limit: int) -> str:
    """Extract relevant sections from text based on term matching.

    If text fits in limit, return it unchanged. Otherwise, keep leading
    paragraphs, score remaining paragraphs by term matches, and select
    by score desc then position asc. Join results with "[…]" for gaps.
    """
    if len(text) <= limit:
        return text

    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if not paragraphs:
        return text[:limit]

    # Keep leading paragraphs up to ~1/6 of the limit or 1500 chars
    head = min(1500, limit // 6)
    head_paras = []
    head_len = 0
    head_count = 0
    for para in paragraphs:
        head_len += len(para) + 1  # +1 for newline
        head_paras.append(para)
        head_count += 1
        if head_len >= head:
            break

    remaining_paras = paragraphs[head_count:]

    # Score remaining paragraphs
    scored = []
    term_set = {t.lower() for t in terms if len(t) >= 3}

    for idx, para in enumerate(remaining_paras):
        para_lower = para.lower()
        score = sum(1 for term in term_set if term in para_lower)
        if score > 0:
            scored.append((idx, score, para))

    # Sort by score desc, then position asc
    scored.sort(key=lambda x: (-x[1], x[0]))

    # Select paragraphs while staying under limit
    chosen_indices = []
    total = sum(len(p) + 1 for p in head_paras)  # current total

    for idx, score, para in scored:
        para_len = len(para) + 1  # +1 for newline
        if total + para_len <= limit:
            chosen_indices.append(idx)
            total += para_len

    if not chosen_indices:
        # Fill with following paragraphs in order
        for idx, para in enumerate(remaining_paras):
            para_len = len(para) + 1
            if total + para_len <= limit:
                chosen_indices.append(idx)
                total += para_len
            else:
                break

    # Rebuild in original order, marking gaps
    if not chosen_indices:
        result_text = "\n".join(head_paras)
    else:
        chosen_indices.sort()  # Sort by original position
        result_parts = head_paras.copy()

        # Track the last index we've included from remaining_paras
        last_included = -1

        for orig_idx in chosen_indices:
            # Check if there's a gap
            if orig_idx > last_included + 1:
                result_parts.append("[…]")
            result_parts.append(remaining_paras[orig_idx])
            last_included = orig_idx

        result_text = "\n".join(result_parts)

    # Hard cut at limit as safety
    return result_text[:limit]


async def direct(url: str, limit: int, terms: Sequence[str] = ()) -> tuple[str, str]:
    """Direct page reader: fetch with browser headers, extract text.

    Returns (text, why): text from relevant_sections, why is error code or "".
    """
    try:
        f = await fetch(old_reddit(url), headers=BROWSER_HEADERS)
    except ValueError:
        return "", "blocked_url"
    except httpx.TimeoutException:
        return "", "timeout"
    except httpx.HTTPError as e:
        return "", type(e).__name__

    if f.status >= 400:
        return "", f"http_{f.status}"

    try:
        body = f.body.decode(f.charset, errors="replace")
    except LookupError:
        body = f.body.decode("utf-8", errors="replace")

    # Determine content type
    if "pdf" in f.ctype or f.body.startswith(b"%PDF"):
        text = pdf_text(f.body)
        if len(text.strip()) < MIN_TEXT:
            return "", "pdf_empty"
    elif "html" in f.ctype or body.lstrip().startswith("<"):
        title, text = main_text(body)
    elif f.ctype.startswith("text/") or not f.ctype:
        text = body
    else:
        return "", "not_text"

    if len(text.strip()) < MIN_TEXT:
        return "", "thin"

    return relevant_sections(text, terms, limit), ""


RETRY_STATUS = {408, 429, 500, 502, 503, 504}


# Anti-bot interstitials that browser readers hand back as if they were the page.
# Matched only on SHORT texts: a real article that merely mentions a captcha is long.
_BLOCK_MARKERS = (
    "prove your humanity", "blocked by network security", "you've been blocked",
    "you have been blocked", "verify you are human", "verify you are a human",
    "are you a robot", "checking your browser", "just a moment",
    "enable javascript and cookies to continue", "attention required",
    "complete the challenge below", "unusual traffic from your",
)
_BLOCK_MAX_CHARS = 2500


def blocked_page(text: str) -> bool:
    """True when a short reader result is an anti-bot / captcha page, not content (SPEC §929)."""
    t = (text or "").strip()
    if not t or len(t) > _BLOCK_MAX_CHARS:
        return False
    low = t.lower().replace("\u2019", "'")
    return any(m in low for m in _BLOCK_MARKERS)


async def _post_reader(name: str, endpoint: str, payload: dict, extract, limit: int,
                       terms: Sequence[str], headers: dict | None = None,
                       tries: int = 2, backoff: float = 2.0) -> tuple[str, str]:
    """POST to a browser-grade reader with retry on transient errors.

    `extract(json) -> markdown`. Returns (text, why): the relevant sections, or
    an error code prefixed with the reader name."""
    client = http.client()

    for attempt in range(tries):
        try:
            r = await client.post(endpoint, timeout=30, json=payload, headers=headers)

            if r.status_code in RETRY_STATUS:
                if attempt < tries - 1:
                    await _sleep(backoff * (attempt + 1))
                    continue
                return "", f"{name}_{r.status_code}"

            if r.status_code >= 400:
                return "", f"{name}_{r.status_code}"

            markdown = str(extract(r.json()) or "")

            if len(markdown.strip()) < MIN_TEXT:
                return "", f"{name}_thin"

            if blocked_page(markdown):
                return "", f"{name}_blocked"

            return relevant_sections(markdown, terms, limit), ""

        except httpx.TimeoutException:
            if attempt < tries - 1:
                await _sleep(backoff * (attempt + 1))
                continue
            return "", f"{name}_timeout"
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as e:
            return "", f"{name}_{type(e).__name__}"

    return "", f"{name}_error"


async def firecrawl(url: str, limit: int, terms: Sequence[str] = (),
                   tries: int = 2, backoff: float = 2.0) -> tuple[str, str]:
    """Firecrawl browser reader with retry on transient errors.

    Returns (text, why): text from relevant_sections or error code.
    """
    return await _post_reader(
        "firecrawl", f"{settings().firecrawl_url}/v1/scrape",
        {"url": url, "formats": ["markdown"], "timeout": 20000, "onlyMainContent": True},
        lambda j: (j.get("data") or {}).get("markdown"), limit, terms,
        tries=tries, backoff=backoff)


async def crawl4ai(url: str, limit: int, terms: Sequence[str] = (),
                   tries: int = 2, backoff: float = 2.0) -> tuple[str, str]:
    """Crawl4AI browser reader (SPEC §929): `POST /md` with the `raw` filter
    by default (`CRAWL4AI_FILTER=fit` selects the pruned one), same retry and thin-content rules as Firecrawl.
    The Bearer token is sent only when CRAWL4AI_API_TOKEN is set.

    Returns (text, why): text from relevant_sections or error code.
    """
    s = settings()
    headers = {"Authorization": f"Bearer {s.crawl4ai_api_token}"} if s.crawl4ai_api_token else None
    return await _post_reader(
        "crawl4ai", f"{s.crawl4ai_url}/md", {"url": url, "f": s.crawl4ai_filter if s.crawl4ai_filter in ("raw", "fit") else "raw"},
        lambda j: j.get("markdown") if j.get("success", True) else "", limit, terms,
        headers=headers, tries=tries, backoff=backoff)


async def fallback_reader(url: str, limit: int, terms: Sequence[str] = ()) -> tuple[str, str]:
    """Template-based reader from RESEARCH_READER_URL environment variable.

    Off by default: it sends the page URL to another service. Configure only
    a reader you run or trust (the URL was vetted as public by the caller).

    Returns (text, why): text from relevant_sections or error code.
    """
    reader_url = os.environ.get("RESEARCH_READER_URL", "").strip()
    if not reader_url:
        return "", "no_reader"

    if "{url}" not in reader_url:
        return "", "no_reader"

    templated_url = reader_url.replace("{url}", quote(url, safe=""))

    client = http.client()
    try:
        r = await client.get(templated_url, timeout=25)

        if r.status_code >= 400:
            return "", f"reader_{r.status_code}"

        text = r.text

        if len(text.strip()) < MIN_TEXT:
            return "", "reader_thin"

        # If it looks like HTML, parse it
        if text.lstrip().startswith("<"):
            title, text = main_text(text)

        return relevant_sections(text, terms, limit), ""

    except httpx.TimeoutException:
        return "", "reader_timeout"
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as e:
        return "", f"reader_{type(e).__name__}"


async def read_chain(url: str, limit: int, terms: Sequence[str] = ()) -> tuple[str, str, str]:
    """Chain of readers: direct → browser readers → fallback.

    The browser readers are the configured ones among Firecrawl and Crawl4AI
    (`Settings.page_readers`, WEB_READER selects; Firecrawl first in auto), so a
    failure of one falls through to the next.

    Returns (text, why, reader): stops at first successful reader.
    reader is "reddit_archive" | "direct" | "firecrawl" | "crawl4ai" | "paid" | "reader" | "".
    """
    whys = []

    # Reddit thread, only with REDDIT_ARCHIVE on (SPEC §930): the archive first, the
    # browser-grade readers only get blocked by Reddit. Any failure falls through.
    from . import research_reddit
    text, why = await research_reddit.read_reddit(url, limit, terms)
    if text:
        return text, "", "reddit_archive"
    if why:
        whys.append(why)

    # Try direct first (fastest)
    text, why = await direct(url, limit, terms)
    if text:
        return text, "", "direct"
    whys.append(why)

    # Browser readers, when configured
    for name in settings().page_readers():
        text, why = await (firecrawl if name == "firecrawl" else crawl4ai)(url, limit, terms)
        if text:
            return text, "", name
        whys.append(why)

    # Paid scraping API: only for a public URL and within today's share of the credits
    from . import read_paid
    if read_paid.configured():
        text, why = await read_paid.read(url, limit, terms)
        if text:
            return text, "", "paid"
        whys.append(why)

    # Try fallback reader if configured
    text, why = await fallback_reader(url, limit, terms)
    if text:
        return text, "", "reader"
    whys.append(why)

    return "", "+".join(whys), ""
