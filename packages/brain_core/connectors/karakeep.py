# SPDX-License-Identifier: AGPL-3.0-only
"""Karakeep — bookmarks, text notes and highlights, one document each."""

import hashlib

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

_PREFIX = "karakeep-"
_PAGE = 100

# Cap on pages: pagination is cursor-based, and a cursor that returned the
# same value forever because of a server bug would loop endlessly without this.
_MAX_PAGES = 100

_TRUE = {"1", "true", "si", "sì", "yes", "on"}


def _flag(conn: Connection, key: str) -> bool:
    return str(conn.get(key, "")).strip().lower() in _TRUE


def _tag_names(bookmark: dict) -> list:
    """Tag names, whatever shape the API used for them.

    Karakeep serialises tags as objects `{id, name, attachedBy}`, but the field
    went through several renames since the Hoarder days: accepting a plain list
    of strings costs one line and keeps an old instance from importing empty tags.
    """
    out = []
    for tag in bookmark.get("tags") or []:
        name = tag.get("name") if isinstance(tag, dict) else tag
        if name:
            out.append(str(name))
    return out


def _bookmark_ref(b: dict) -> DocRef:
    """One Karakeep bookmark → one DocRef. Pure, testable with fake JSON."""
    content = b.get("content") or {}
    title = (b.get("title") or content.get("title") or content.get("fileName")
             or content.get("url") or content.get("sourceUrl") or "")
    return DocRef(
        ref_id=f"{_PREFIX}{b.get('id')}",
        # `modifiedAt` is null until the bookmark is touched: without the
        # fallback on `createdAt` the version would stay empty and every pass
        # would re-download the whole collection.
        title=str(title).strip() or str(b.get("id", "")),
        version=b.get("modifiedAt") or b.get("createdAt") or "",
        source_date=(b.get("createdAt") or "")[:10],
        url=content.get("url") or content.get("sourceUrl") or "",
        extra={"type": content.get("type") or "", "tags": _tag_names(b)},
    )


def _bookmark_document(ref: DocRef, b: dict, highlights: list) -> Document:
    """Bookmark payload (+ its highlights) → indexable document.

    The crawled page HTML (`content.htmlContent`) is left out on purpose: it is
    the whole rendered page, boilerplate included, and turning it into text
    would need an HTML parser here. What is indexed is what somebody wrote or
    approved — the note, the summary, the saved text, the highlighted passages.
    """
    content = b.get("content") or {}
    tags = _tag_names(b) or list(ref.extra.get("tags") or [])
    url = content.get("url") or content.get("sourceUrl") or ref.url
    lines: list = []
    # Deduplicated: without a title the fallback is the URL, and the same line
    # repeated at the top of the document is just noise for search.
    for value in (ref.title, url, content.get("description"), b.get("summary"),
                  b.get("note"), content.get("text")):
        value = (value or "").strip()
        if value and value not in lines:
            lines.append(value)
    for h in highlights or []:
        quote = (h.get("text") or "").strip()
        note = (h.get("note") or "").strip()
        if quote:
            lines.append(f"> {quote}" + (f" — {note}" if note else ""))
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
        metadata={"url": url, "tags": tags,
                  "type": content.get("type") or ref.extra.get("type") or "",
                  "highlights": len(highlights or []),
                  "archived": bool(b.get("archived")),
                  "favourited": bool(b.get("favourited"))},
    )


class Karakeep(Connector):
    key = "karakeep"
    images = ('karakeep',)      # discovery: container image names that mean this service (install/discover.py)
    default_port = 3000
    label = "Karakeep"
    icon = "📌"
    category = "note"
    scope = SCOPE_PER_USER
    summary = "Saved links, text notes and the passages you highlighted."
    docs = "https://docs.karakeep.app/"
    unlocks = "Saved links, notes and highlights in search and chat."
    order = 160

    fields = [
        field("url", "Instance URL", "url", required=True,
              placeholder="http://karakeep:3000"),
        field("token", "API key", "secret", required=True,
              help="Karakeep → Settings → API keys."),
        field("archived", "Include archived bookmarks", "bool", default="false"),
        field("highlights", "Import highlights", "bool", default="true",
              help="Costs one extra request per changed bookmark."),
    ]
    env = {}
    consumers = ["mem0-ingest"]

    async def list(self, conn: Connection) -> list:
        """Every bookmark, cursor-paginated, one DocRef each.

        Without `includeContent` the response stays lean: the full text is paid
        for only in `fetch()`, on the few items that really changed.
        """
        import httpx

        params = {"limit": _PAGE}
        # Omitting `archived` is different from passing `false`: without the
        # parameter Karakeep returns everything, archived included. TO BE VERIFIED
        # on a real instance — the OpenAPI spec describes the filter but does not
        # say what happens when it is missing.
        if not _flag(conn, "archived"):
            params["archived"] = "false"

        refs, cursor = [], None
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"Authorization": f"Bearer {conn.get('token')}"}) as c:
            for _ in range(_MAX_PAGES):
                page_params = dict(params)
                if cursor:
                    page_params["cursor"] = cursor
                r = await c.get("/api/v1/bookmarks", params=page_params)
                r.raise_for_status()
                page = r.json()
                for b in page.get("bookmarks") or []:
                    refs.append(_bookmark_ref(b))
                cursor = page.get("nextCursor")
                if not cursor:
                    break
        return refs

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """One bookmark, with its text content and — if enabled — its highlights."""
        import httpx

        bookmark_id = ref.ref_id.removeprefix(_PREFIX)
        async with httpx.AsyncClient(
                base_url=str(conn.get("url")).rstrip("/"), timeout=60,
                headers={"Authorization": f"Bearer {conn.get('token')}"}) as c:
            r = await c.get(f"/api/v1/bookmarks/{bookmark_id}",
                            params={"includeContent": "true"})
            r.raise_for_status()
            bookmark = r.json()

            highlights: list = []
            if _flag(conn, "highlights"):
                h = await c.get(f"/api/v1/bookmarks/{bookmark_id}/highlights")
                # A bookmark without highlights must not make the document fail:
                # some versions answer 404 instead of an empty list, and the
                # bookmark's text is worth indexing anyway.
                if h.status_code == 200:
                    highlights = h.json().get("highlights") or []
        return _bookmark_document(ref, bookmark, highlights)
