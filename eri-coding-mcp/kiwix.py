# SPDX-License-Identifier: AGPL-3.0-only
"""Offline docs search and read (local kiwix-serve 3.x)."""
from __future__ import annotations

import html
import re
import time
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

# ── Catalog cache ────────────────────────────────────────────────────────────
_CATALOG: Dict[str, Any] = {}
_CATALOG_TIME = 0.0
_CATALOG_TTL = 600.0  # 10 minutes
_CATALOG_BASE = ""


def reset_cache() -> None:
    """Clear the catalog cache (for tests)."""
    global _CATALOG, _CATALOG_TIME, _CATALOG_BASE
    _CATALOG = {}
    _CATALOG_TIME = 0.0
    _CATALOG_BASE = ""


DEFAULT_PREFIXES = (
    "stackoverflow.com", "superuser.com", "serverfault.com",
    "unix.stackexchange.com", "askubuntu.com", "security.stackexchange.com",
    "android.stackexchange.com", "archlinux", "devdocs_"
)


async def fetch_catalog(base: str) -> Dict[str, Any]:
    """Fetch and parse Kiwix catalog. Caches for 600s per base."""
    global _CATALOG, _CATALOG_TIME, _CATALOG_BASE
    now = time.monotonic()
    if _CATALOG and _CATALOG_BASE == base and (now - _CATALOG_TIME) < _CATALOG_TTL:
        return _CATALOG

    # httpx.HTTPError propagates
    async with httpx.AsyncClient(timeout=10, follow_redirects=True) as c:
        resp = await c.get(f"{base}/catalog/v2/entries?count=-1")
        resp.raise_for_status()

    books = {}
    try:
        from xml.etree import ElementTree as ET
        root = ET.fromstring(resp.content)
        # Namespace for Atom
        ns = {"atom": "http://www.w3.org/2005/Atom"}

        for entry in root.findall("atom:entry", ns):
            # Extract direct children <title>, <name>, <language>
            title_elem = entry.find("atom:title", ns)
            name_elem = entry.find("atom:name", ns)
            lang_elem = entry.find("atom:language", ns)

            title = (title_elem.text or "").strip() if title_elem is not None else ""
            name = (name_elem.text or "").strip() if name_elem is not None else ""
            lang = (lang_elem.text or "").strip() if lang_elem is not None else ""

            # Extract book id from <link href="/content/..."/>
            # the first <link> is usually the thumbnail: take the /content/ one
            href = next((lk.get("href", "") for lk in entry.findall("atom:link", ns)
                        if lk.get("href", "").startswith("/content/")), "")
            if not href:
                continue

            book_id = href[9:].rstrip("/")  # Strip "/content/"
            if not book_id:
                continue

            if name and book_id:
                books[book_id] = {"id": book_id, "name": name, "title": title, "lang": lang}
    except Exception:
        pass

    _CATALOG = books
    _CATALOG_TIME = now
    _CATALOG_BASE = base
    return books


def resolve(source: Optional[str], catalog: Dict[str, Any]) -> List[str]:
    """Map a source family (stackoverflow, devdocs, linux, archlinux) to book IDs."""
    if not source:
        # Default: programming books (not wikipedia, not cooking)
        books = []
        for prefix in DEFAULT_PREFIXES:
            prefix_lower = prefix.lower()
            for bid, book in catalog.items():
                bname = book["name"].lower()
                if bname.startswith(prefix_lower):
                    if bid not in books:
                        books.append(bid)
        return books

    source_lower = source.lower()
    matches = []

    # Family mappings
    if source_lower == "stackoverflow":
        for bid, book in catalog.items():
            if book["name"].lower().startswith("stackoverflow.com"):
                matches.append(bid)
    elif source_lower in ("stackexchange", "stack exchange"):
        prefixes = ("stackoverflow.com", "serverfault.com", "superuser.com",
                   "askubuntu.com", "security.stackexchange.com",
                   "android.stackexchange.com", "stackexchange.com")
        for bid, book in catalog.items():
            bname = book["name"].lower()
            if "stackexchange.com" in bname or any(bname.startswith(p) for p in prefixes):
                matches.append(bid)
    elif source_lower in ("devdocs", "docs"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("devdocs_"):
                matches.append(bid)
    elif source_lower in ("linux",):
        prefixes = ("archlinux", "unix.stackexchange.com", "askubuntu.com",
                   "serverfault.com", "superuser.com")
        for bid, book in catalog.items():
            bname = book["name"].lower()
            if any(bname.startswith(p) for p in prefixes):
                matches.append(bid)
    elif source_lower in ("archlinux", "arch"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("archlinux"):
                matches.append(bid)

    if matches:
        return matches

    # Exact match on id or name
    for bid, book in catalog.items():
        if bid.lower() == source_lower or book["name"].lower() == source_lower:
            matches.append(bid)

    if matches:
        return matches

    # Substring match in id, name, or title
    for bid, book in catalog.items():
        if (source_lower in bid.lower() or
            source_lower in book["name"].lower() or
            source_lower in book["title"].lower()):
            matches.append(bid)

    return matches


class _TextParser(HTMLParser):
    """Convert HTML to plain text, preserving headings and code blocks."""
    SKIP = {"script", "style", "noscript", "nav", "footer", "form", "svg",
            "button", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False
        self._in_pre = False
        self._in_code = False
        self.pre_blocks: List[str] = []
        self._pre_parts: List[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "pre" and not self.skip:
            self._in_pre = True
            self._pre_parts = []
        elif tag == "code" and not self.skip and not self._in_pre:
            self._in_code = True
            self.parts.append("`")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and not self.skip:
            level = int(tag[1])
            self.parts.append("\n\n" + "#" * level + " ")
        elif tag in ("p", "div", "br", "li", "tr", "section", "article", "table",
                    "blockquote", "dd", "dt") and not self.skip and not self._in_pre:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "pre" and self._in_pre:
            self._in_pre = False
            self.pre_blocks.append("".join(self._pre_parts).strip("\n"))
            self.parts.append(f"\n\x00{len(self.pre_blocks) - 1}\x00\n")
        elif tag == "code" and self._in_code:
            self._in_code = False
            self.parts.append("`")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6") and not self.skip:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            (self._pre_parts if self._in_pre else self.parts).append(data)


def html_to_text(html_content: str) -> str:
    """Convert HTML to plain text with headings and code blocks."""
    parser = _TextParser()
    try:
        parser.feed(html_content)
    except Exception:
        pass

    text = "".join(parser.parts)
    # Collapse runs of spaces/tabs outside pre blocks
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    # Collapse 3+ newlines to 2
    text = re.sub(r" *\n[ \n]*\n *", "\n\n", text)
    text = re.sub(r" *\n *", "\n", text).strip()
    # Restore the <pre> blocks untouched
    text = re.sub(r"\x00(\d+)\x00",
                  lambda m: "```\n" + parser.pre_blocks[int(m.group(1))] + "\n```", text)

    title = parser.title.strip()
    # Build output: title first (if present), then text
    if title:
        # Check if text already starts with the title as a heading
        if not text.startswith(f"# {title}"):
            text = f"# {title}\n\n{text}"

    return text


async def search(base: str, query: str, source: Optional[str] = None,
                 limit: int = 5) -> tuple[bool, str]:
    """Search offline docs. Returns (ok, text)."""
    query = (query or "").strip()

    try:
        limit = max(1, min(int(limit), 10))
    except (TypeError, ValueError):
        limit = 5

    if not query:
        return (False, "A query is needed.")

    try:
        catalog = await fetch_catalog(base)
    except httpx.HTTPError as e:
        return (False,
                f"Offline docs (Kiwix) unreachable ({type(e).__name__}): "
                f"answer without them or use the web.")

    if not catalog:
        return (False, "No Kiwix books available.")

    # Resolve books to search
    if source:
        books = resolve(source, catalog)
        if not books:
            available = ", ".join(sorted(set(book["name"] for book in catalog.values()))[:40])
            return (False, f"Source '{source}' not found. Available: {available}")
    else:
        books = resolve(None, catalog)

    if not books:
        return (False, "No Kiwix books available.")

    # Build search params: repeated (books.name, book_id) for each book
    params: list[tuple[str, str]] = [("pattern", query), ("pageLength", str(limit)),
                                      ("format", "xml")]
    for bid in books:
        params.append(("books.name", bid))

    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as c:
            resp = await c.get(f"{base}/search", params=params)
    except httpx.HTTPError as e:
        return (False,
                f"Offline docs (Kiwix) unreachable ({type(e).__name__}): "
                f"answer without them or use the web.")

    # Check for error response (400, 404, etc.)
    if resp.status_code >= 400:
        try:
            detail_match = re.search(r"<detail>(.+?)</detail>", resp.text)
            if detail_match:
                detail = detail_match.group(1)
                return (False, f"Kiwix: {detail}")
        except Exception:
            pass
        return (False, f"Kiwix answered HTTP {resp.status_code}.")

    # Parse RSS response
    out = []
    try:
        from xml.etree import ElementTree as ET
        root = ET.fromstring(resp.content)
        for i, item in enumerate(root.findall(".//item"), 1):
            title_elem = item.find("title")
            link_elem = item.find("link")
            desc_elem = item.find("description")

            title = (title_elem.text or "").strip() if title_elem is not None else ""
            link = (link_elem.text or "").strip() if link_elem is not None else ""
            # <b> highlights are XML children: take all the text, not just .text
            desc = "".join(desc_elem.itertext()).strip() if desc_elem is not None else ""

            # Extract path from link (strip "/content/")
            if link.startswith("/content/"):
                path = link[9:]
            else:
                path = link

            # Clean description: remove HTML tags, unescape, collapse whitespace
            desc_text = re.sub(r"<[^>]+>", "", desc)
            desc_text = html.unescape(desc_text)
            desc_text = re.sub(r"\s+", " ", desc_text).strip()
            desc_text = desc_text.strip(".")
            if len(desc_text) > 250:
                desc_text = desc_text[:250]

            # Find book_id from path
            book_id = path.split("/")[0] if "/" in path else path

            out.append(f"{i}. {title} [{book_id}] — {path}\n   {desc_text}")
    except Exception:
        return (False, "Could not parse the Kiwix answer.")

    if not out:
        return (False, f"No offline docs found for '{query}'.")

    result = "\n".join(out)
    result += "\nFull text: read_offline_doc(path)."
    return (True, result)


async def read(base: str, path: str, max_chars: int = 8000) -> tuple[bool, str]:
    """Read an offline doc page. Returns (ok, text)."""
    path = (path or "").strip()

    try:
        max_chars = max(500, min(int(max_chars), 20000))
    except (TypeError, ValueError):
        max_chars = 8000

    # Reject paths with unexpected schemes (but allow http(s):// at the start)
    if "://" in path and not (path.startswith("http://") or path.startswith("https://")):
        return (False, "Invalid path: use a path returned by search_offline_docs.")

    # Normalize path
    if path.startswith("http://") or path.startswith("https://"):
        # Extract path from URL
        parts = urlsplit(path)
        path = parts.path

    # Remove leading slashes and "/content/"
    path = path.lstrip("/")
    if path.startswith("content/"):
        path = path[8:]

    # Reject invalid paths (empty, ".." segments in ANY spelling). `%2e%2e` used to pass this check and be
    # decoded later by the server: the check runs on the DECODED path (twice), and refuses `\\` and NUL.
    from urllib.parse import unquote as _unq
    dec = _unq(_unq(path))
    if (not path or "\\" in dec or "\x00" in dec
            or any(seg in ("..", ".") for seg in dec.split("/"))):
        return (False, "Invalid path: use a path returned by search_offline_docs.")

    # Build URL
    url = f"{base}/content/{path}"

    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as c:
            resp = await c.get(url)
    except httpx.HTTPError as e:
        return (False,
                f"Offline docs (Kiwix) unreachable ({type(e).__name__}): "
                f"answer without them or use the web.")

    if 300 <= resp.status_code < 400:
        return (False, "Kiwix redirected the request: use a path returned by search_offline_docs.")
    if resp.status_code == 404:
        return (False, f"Doc not found: {path}")
    elif resp.status_code >= 400:
        return (False, f"Kiwix answered HTTP {resp.status_code}.")

    # Convert HTML to text
    try:
        text = html_to_text(resp.text)
    except Exception:
        text = resp.text

    # Truncate if needed
    if len(text) > max_chars:
        text = text[:max_chars] + "\n… (truncated)"

    return (True, text)
