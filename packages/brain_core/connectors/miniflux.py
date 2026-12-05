# SPDX-License-Identifier: AGPL-3.0-only
"""Miniflux — feed entries, one document per article, text extracted from HTML."""

import hashlib
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

_PREFIX = "miniflux-"

# Miniflux ALWAYS returns the full `content` field in `/v1/entries`: there is no
# parameter to ask for a lean list. Wide pages therefore become megabytes of
# HTML, and 100 is the compromise that holds even on a feed of newspapers with
# full articles.
_PAGE = 100

# Safety cap: if the window is huge and the instance has years of history,
# better to stop than to keep the ingest busy for half an hour.
_MAX_PAGES = 50

_TRUE = {"1", "true", "si", "sì", "yes", "on"}

# Tags that, when opening or closing, count as a line break in the extracted
# text. Without them an article becomes a single paragraph and the RAG chunking
# cuts at random in the middle of sentences.
_BREAK = {"p", "br", "div", "li", "tr", "blockquote", "pre", "section",
          "article", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"}
_DROP = {"script", "style", "noscript"}


class _TextExtractor(HTMLParser):
    """Minimal HTML → text. Stdlib only: no parser dependency for one connector.

    `HTMLParser` is lenient by design, which is the property that matters here:
    feed content is other people's HTML, frequently unbalanced, and a strict
    parser would turn one malformed article into a failed ingest cycle.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list = []
        self._dropping = 0

    def handle_starttag(self, tag, attrs):
        if tag in _DROP:
            self._dropping += 1
        elif tag in _BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _DROP:
            self._dropping = max(0, self._dropping - 1)
        elif tag in _BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._dropping:
            self.parts.append(data)


def _strip_html(html: str) -> str:
    """Readable plain text out of feed HTML, blank lines collapsed."""
    parser = _TextExtractor()
    parser.feed(html or "")
    parser.close()
    lines = [line.strip() for line in "".join(parser.parts).splitlines()]
    out, blank = [], False
    for line in lines:
        if line:
            out.append(line)
            blank = False
        elif not blank and out:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _flag(conn: Connection, key: str) -> bool:
    return str(conn.get(key, "")).strip().lower() in _TRUE


def _entry_ref(e: dict) -> DocRef:
    """One feed entry → one DocRef. Pure: tests feed it fake JSON."""
    feed = e.get("feed") or {}
    return DocRef(
        ref_id=f"{_PREFIX}{e.get('id')}",
        title=(e.get("title") or e.get("url") or "").strip() or str(e.get("id", "")),
        # `changed_at` moves when Miniflux re-fetches the article or when the
        # read status changes; `published_at` is fixed. The first is needed as
        # the version, the second as the document's date.
        version=e.get("changed_at") or e.get("published_at") or "",
        source_date=(e.get("published_at") or "")[:10],
        url=e.get("url") or "",
        # `list()` already downloaded the content because the API forces it:
        # keeping it here avoids downloading the same HTML again in `fetch()`. If
        # the pipeline rebuilt the DocRefs by itself, `fetch()` falls back on a request.
        extra={"content": e.get("content") or "",
               "feed": feed.get("title") or "",
               "author": e.get("author") or "",
               "starred": bool(e.get("starred"))},
    )


def _entry_document(ref: DocRef, e: dict) -> Document:
    """Entry payload → indexable document."""
    feed = (e.get("feed") or {}).get("title") or ref.extra.get("feed") or ""
    author = e.get("author") or ref.extra.get("author") or ""
    body = _strip_html(e.get("content") or ref.extra.get("content") or "")
    header = [ref.title]
    if feed:
        header.append(f"Feed: {feed}")
    if author:
        header.append(f"Author: {author}")
    text = "\n".join([*header, "", body]).strip() if body else "\n".join(header).strip()
    return Document(
        ref_id=ref.ref_id,
        title=ref.title,
        text=text,
        file_type="text",
        source_date=ref.source_date,
        content_hash=hashlib.md5(text.encode()).hexdigest(),
        metadata={"url": e.get("url") or ref.url, "feed": feed, "author": author,
                  "starred": bool(e.get("starred", ref.extra.get("starred")))},
    )


class Miniflux(Connector):
    key = "miniflux"
    images = ('miniflux',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 8080
    label = "Miniflux"
    icon = "📰"
    category = "note"
    scope = SCOPE_PER_USER
    summary = "Articles from the RSS feeds you follow, as readable text."
    docs = "https://miniflux.app/"
    unlocks = "Articles from your feeds in search and chat."
    order = 150

    fields = [
        field("url", "Instance URL", "url", required=True,
              placeholder="http://miniflux:8080"),
        field("token", "API key", "secret", required=True,
              help="Miniflux → Settings → API keys → Create a new API key."),
        field("days", "Days to import", "int", default="30"),
        field("starred", "Only starred entries", "bool", default="false",
              help="Narrows the import to what you flagged as worth keeping."),
    ]
    env = {}
    consumers = ["mem0-ingest"]

    async def list(self, conn: Connection) -> list:
        """Entries published inside the window, newest first.

        No filter on read status, and that is a choice: `status` changes every
        time the user opens an article, and a list that shrinks by itself makes
        the pipeline think documents that still exist were deleted. The window
        is on the publication date, which does not move.

        The date is filtered here and not with `published_after` because that
        parameter appeared in recent versions and older builds accept only
        `after`, with a unix timestamp: sorting and stopping works everywhere.
        TO BE VERIFIED on a real instance whether to switch to `published_after`
        once the minimum supported version is higher.
        """
        import httpx

        days = conn.int_("days", 30)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
        params = {"order": "published_at", "direction": "desc", "limit": _PAGE}
        if _flag(conn, "starred"):
            params["starred"] = "true"

        refs: list = []
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"X-Auth-Token": str(conn.get("token"))}) as c:
            for page in range(_MAX_PAGES):
                r = await c.get("/v1/entries",
                                params={**params, "offset": page * _PAGE})
                r.raise_for_status()
                entries = r.json().get("entries") or []
                for e in entries:
                    # Comparing ISO dates as strings is fine because the format
                    # has a fixed length. The time zone can shift an article by a
                    # few hours around the edge, and for a window of days that
                    # does not matter.
                    if (e.get("published_at") or "")[:10] < cutoff:
                        return refs
                    refs.append(_entry_ref(e))
                if len(entries) < _PAGE:
                    break
        return refs

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """One entry. Uses the content `list()` already paid for, if it survived."""
        if ref.extra.get("content"):
            return _entry_document(ref, {"url": ref.url})

        import httpx

        entry_id = ref.ref_id.removeprefix(_PREFIX)
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"X-Auth-Token": str(conn.get("token"))}) as c:
            r = await c.get(f"/v1/entries/{entry_id}")
            r.raise_for_status()
            return _entry_document(ref, r.json())
