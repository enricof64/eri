# SPDX-License-Identifier: AGPL-3.0-only
"""Linkding — bookmarks, with the tags and notes the user wrote on them."""

import hashlib

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

_PREFIX = "linkding-"

# Linkding paginates with `limit`/`offset`, Django REST Framework style. 100 is
# the server default: asking for more is accepted, but on small instances (a
# Raspberry with SQLite) a wide page is the one request that times out.
_PAGE = 100

_TRUE = {"1", "true", "si", "sì", "yes", "on"}


def _flag(conn: Connection, key: str) -> bool:
    """Read a bool field. The UI stores it as a string, and `validate()` accepts
    several spellings ('1', 'true', 'si'): normalise here, once."""
    return str(conn.get(key, "")).strip().lower() in _TRUE


def _bookmark_ref(b: dict) -> DocRef:
    """One bookmark → one DocRef. Pure, so the tests can feed it fake JSON."""
    # `website_title`/`website_description` are what linkding scraped from the
    # page, and serve as a fallback when the user did not write a title of
    # their own. On very old instances the two fields do not exist: `.get()`.
    title = (b.get("title") or b.get("website_title") or b.get("url") or "").strip()
    return DocRef(
        ref_id=f"{_PREFIX}{b.get('id')}",
        title=title or str(b.get("id", "")),
        # `date_modified` changes on every edit of the bookmark, including those
        # the user makes to the tags alone: it is exactly the version we need.
        version=b.get("date_modified") or "",
        source_date=(b.get("date_added") or "")[:10],
        url=b.get("url") or "",
        extra={"tags": list(b.get("tag_names") or [])},
    )


def _bookmark_document(ref: DocRef, b: dict) -> Document:
    """Assemble the indexable text of one bookmark.

    Deliberately *not* the archived page: linkding's API exposes the snapshot
    only as an asset to download and parse (`/api/bookmarks/<id>/assets/`),
    which would mean an HTML parser and a binary transfer per bookmark. What
    goes in the index is what a person wrote or approved — title, the site's own
    description, personal notes, tags — and that is what a person searches for.
    """
    tags = list(b.get("tag_names") or ref.extra.get("tags") or [])
    lines: list = []
    # Deduplicated on purpose: when the title is missing the fallback is the URL,
    # and without this check the document starts with the same line twice —
    # which in the RAG is noise competing with itself.
    for value in (ref.title, b.get("url") or ref.url, b.get("description"),
                  b.get("website_description"), b.get("notes")):
        value = (value or "").strip()
        if value and value not in lines:
            lines.append(value)
    if tags:
        lines.append("Tags: " + ", ".join(tags))
    text = "\n".join(line for line in lines if line).strip()
    return Document(
        ref_id=ref.ref_id,
        title=ref.title,
        text=text,
        file_type="text",
        source_date=ref.source_date,
        content_hash=hashlib.md5(text.encode()).hexdigest(),
        metadata={"url": b.get("url") or ref.url, "tags": tags,
                  "unread": bool(b.get("unread")),
                  "archived": bool(b.get("is_archived"))},
    )


class Linkding(Connector):
    key = "linkding"
    images = ('linkding',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 9090
    label = "Linkding"
    icon = "🔗"
    category = "note"
    scope = SCOPE_PER_USER
    summary = "Bookmarks with their tags, descriptions and personal notes."
    docs = "https://linkding.link/"
    unlocks = "Your bookmarks in search and chat."
    order = 140

    fields = [
        field("url", "Instance URL", "url", required=True,
              placeholder="http://linkding:9090"),
        field("token", "API token", "secret", required=True,
              help="Linkding → Settings → Integrations → REST API."),
        field("query", "Search filter", "text", placeholder="#reading",
              help="Optional. Same syntax as the search box: «#reading» imports "
                   "only the bookmarks tagged reading."),
        field("archived", "Include archived bookmarks", "bool", default="false"),
    ]

    # New connector: no historical environment variable to honour, so `env`
    # stays empty and the configuration lives only in the registry.
    env = {}
    consumers = ["mem0-ingest"]

    async def list(self, conn: Connection) -> list:
        """Every bookmark, paginated, one DocRef each.

        `next` is deliberately not followed: linkding builds it as an absolute
        URL from the request's host, and behind a reverse proxy (or inside the
        docker network) that host is unreachable from here. `count` and
        `offset` are the only pagination that works in both cases.
        """
        # Lazy import: the registry imports *all* sibling modules at startup,
        # and a top-level `import httpx` would take down the whole catalog — and
        # with it the offline suite — on every image without httpx installed.
        import httpx

        base = {"limit": _PAGE}
        if conn.get("query"):
            base["q"] = conn.get("query")
        # The archive is a separate endpoint: `/api/bookmarks/` does NOT include it.
        paths = ["/api/bookmarks/"]
        if _flag(conn, "archived"):
            paths.append("/api/bookmarks/archived/")

        refs, seen = [], set()
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"Authorization": f"Token {conn.get('token')}"}) as c:
            for path in paths:
                offset = 0
                while True:
                    r = await c.get(path, params={**base, "offset": offset})
                    r.raise_for_status()
                    page = r.json()
                    results = page.get("results") or []
                    for b in results:
                        ref = _bookmark_ref(b)
                        if ref.ref_id not in seen:
                            seen.add(ref.ref_id)
                            refs.append(ref)
                    offset += len(results)
                    if not results or offset >= int(page.get("count") or 0):
                        break
        return refs

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """Re-read one bookmark and turn it into a document.

        Re-reading it costs one request even if `list()` already had everything:
        keeping the full payload of three thousand bookmarks in memory between
        the two phases costs more than a handful of GETs on the few that really
        changed.
        """
        import httpx

        bookmark_id = ref.ref_id.removeprefix(_PREFIX)
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"Authorization": f"Token {conn.get('token')}"}) as c:
            # The trailing slash is not optional: without it Django answers 301 to
            # the canonical URL and httpx does not follow redirects by default.
            r = await c.get(f"/api/bookmarks/{bookmark_id}/")
            r.raise_for_status()
            return _bookmark_document(ref, r.json())
