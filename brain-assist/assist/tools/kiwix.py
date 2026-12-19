# SPDX-License-Identifier: MPL-2.0
"""Offline knowledge from local kiwix-serve 3.x: Wikipedia, Stack Exchange,
DevDocs, Arch Wiki, iFixit, medical docs, travel guides, dictionaries."""
from __future__ import annotations

import html
import os
import re
import time
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx

from .. import http
from ..config import settings
from ..tool_core import REGISTRY, ServerTool, ToolContext, register, report


def timeout_s() -> float:
    """Search/read timeout (`KIWIX_TIMEOUT_S`, default 30 s). The first full-text
    search in a large book on a spinning disk reads its index cold: measured
    over 30 s on a 115 GB Stack Overflow ZIM, then under 2 s (SPEC §160)."""
    try:
        return max(5.0, min(float(os.getenv("KIWIX_TIMEOUT_S") or 30), 120.0))
    except ValueError:
        return 30.0


# ── Catalog cache ────────────────────────────────────────────────────────────
_CATALOG: Dict[str, Any] = {}
_CATALOG_TIME = 0.0
_CATALOG_TTL = 600.0  # 10 minutes


def reset_cache() -> None:
    """Clear the catalog cache (for tests)."""
    global _CATALOG, _CATALOG_TIME
    _CATALOG = {}
    _CATALOG_TIME = 0.0


async def _fetch_catalog() -> Dict[str, Any]:
    """Fetch and parse Kiwix catalog. Caches for 600s."""
    global _CATALOG, _CATALOG_TIME
    now = time.monotonic()
    if _CATALOG and (now - _CATALOG_TIME) < _CATALOG_TTL:
        return _CATALOG

    base = settings().kiwix_url
    if not base:
        return {}

    # httpx.HTTPError propagates: the tool says the server is unreachable
    resp = await http.client().get(f"{base}/catalog/v2/entries?count=-1", timeout=10)
    resp.raise_for_status()

    books = {}
    try:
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
    return books


# ── Family mapping ───────────────────────────────────────────────────────────
def resolve(fonte: Optional[str], catalog: Dict[str, Any]) -> List[str]:
    """Map a family name (Wikipedia, DevDocs, etc.) to book IDs in the catalog."""
    if not fonte:
        # Default: union of wikipedia + stackexchange + devdocs families
        books = []
        for family in ["wikipedia", "stackexchange", "devdocs"]:
            books.extend(resolve(family, catalog))
        return list(dict.fromkeys(books))  # Remove duplicates preserving order

    fonte_lower = fonte.lower()
    matches = []

    # Exact family mappings
    if fonte_lower in ("wikipedia",):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("wikipedia"):
                matches.append(bid)
    elif fonte_lower in ("stackoverflow",):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("stackoverflow.com"):
                matches.append(bid)
    elif fonte_lower in ("stackexchange", "stack exchange"):
        prefixes = ("stackoverflow.com", "serverfault.com", "superuser.com", "askubuntu.com",
                   "stackexchange.com")
        for bid, book in catalog.items():
            bname = book["name"].lower()
            if "stackexchange.com" in bname or any(bname.startswith(p) for p in prefixes):
                matches.append(bid)
    elif fonte_lower in ("devdocs", "docs", "documentazione"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("devdocs_"):
                matches.append(bid)
    elif fonte_lower in ("medicina", "medicine"):
        for bid, book in catalog.items():
            bname = book["name"].lower()
            if bname.startswith("mdwiki") or bname.startswith("wikem"):
                matches.append(bid)
    elif fonte_lower in ("viaggi", "travel"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("wikivoyage"):
                matches.append(bid)
    elif fonte_lower in ("dizionario", "dictionary"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("wiktionary"):
                matches.append(bid)
    elif fonte_lower in ("linux",):
        prefixes = ("archlinux", "unix.stackexchange.com", "askubuntu.com", "serverfault.com",
                   "superuser.com")
        for bid, book in catalog.items():
            bname = book["name"].lower()
            if any(bname.startswith(p) for p in prefixes):
                matches.append(bid)
    elif fonte_lower in ("riparazioni", "repair"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("ifixit"):
                matches.append(bid)
    elif fonte_lower in ("libri", "wikibooks"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("wikibooks"):
                matches.append(bid)
    elif fonte_lower in ("matematica", "math"):
        for bid, book in catalog.items():
            if book["name"].lower().startswith("math.stackexchange.com"):
                matches.append(bid)

    if matches:
        return matches

    # Exact match on id or name
    for bid, book in catalog.items():
        if bid.lower() == fonte_lower or book["name"].lower() == fonte_lower:
            matches.append(bid)

    if matches:
        return matches

    # Substring match in id, name, or title
    for bid, book in catalog.items():
        if (fonte_lower in bid.lower() or
            fonte_lower in book["name"].lower() or
            fonte_lower in book["title"].lower()):
            matches.append(bid)

    return matches


# ── HTML to text ─────────────────────────────────────────────────────────────
class _TextParser(HTMLParser):
    """Convert HTML to plain text, preserving headings and code blocks."""
    SKIP = {"script", "style", "noscript", "nav", "footer", "form", "svg", "button", "template"}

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
    """Convert HTML to plain text with headings and code blocks.
    Returns title and text (title may be empty if already in text as heading)."""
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
    # restore the <pre> blocks untouched
    text = re.sub(r"\x00(\d+)\x00",
                  lambda m: "```\n" + parser.pre_blocks[int(m.group(1))] + "\n```", text)

    title = parser.title.strip()
    # Build output: title first (if present), then text
    if title:
        # Check if text already starts with the title as a heading
        if not text.startswith(f"# {title}"):
            text = f"# {title}\n\n{text}"

    return text


def _unreachable(e: Exception) -> str:
    return f"Kiwix non raggiungibile ({type(e).__name__}): rispondi senza o usa web_search."


# ── Tools ────────────────────────────────────────────────────────────────────
async def _cerca_wiki(ctx: ToolContext, args: Dict[str, Any]) -> str:
    query = (args.get("query") or "").strip()
    fonte = (args.get("fonte") or "").strip()

    try:
        limite = max(1, min(int(args.get("limite") or 5), 10))
    except (TypeError, ValueError):
        limite = 5

    if not query:
        return "Serve una query."

    base = settings().kiwix_url
    if not base:
        report(err="kiwix_disabled")
        return "Kiwix non è configurato."

    try:
        catalog = await _fetch_catalog()
    except httpx.HTTPError as e:
        report(err=type(e).__name__)
        return _unreachable(e)
    if not catalog:
        report(err="catalog_unavailable")
        return "Nessun libro Kiwix disponibile."

    # Resolve books to search
    if fonte:
        books = resolve(fonte, catalog)
        if not books:
            available = ", ".join(sorted(set(book["name"] for book in catalog.values()))[:40])
            report(err="fonte_not_found")
            return f"Fonte '{fonte}' non trovata. Fonti disponibili: {available}"
    else:
        books = resolve(None, catalog)

    if not books:
        return "Nessun libro Kiwix disponibile."

    # Build search params: repeated (books.name, book_id) for each book
    params = [("pattern", query), ("pageLength", str(limite)), ("format", "xml")]
    for bid in books:
        params.append(("books.name", bid))

    try:
        resp = await http.client().get(f"{base}/search", params=params, timeout=timeout_s())
    except httpx.HTTPError as e:
        report(err=type(e).__name__)
        return _unreachable(e)

    # Check for error response (400, 404, etc.)
    if resp.status_code >= 400:
        try:
            detail_match = re.search(r"<detail>(.+?)</detail>", resp.text)
            if detail_match:
                detail = detail_match.group(1)
                report(err=f"kiwix_error_{resp.status_code}")
                return f"Kiwix: {detail}"
        except Exception:
            pass
        report(err=f"http_{resp.status_code}")
        return f"Kiwix ha risposto HTTP {resp.status_code}."

    # Parse RSS response
    out = []
    try:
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
                path = link[9:]  # Remove "/content/"
            else:
                path = link

            # Clean description: remove HTML tags, unescape, collapse whitespace
            desc_text = re.sub(r"<[^>]+>", "", desc)
            desc_text = html.unescape(desc_text)
            desc_text = re.sub(r"\s+", " ", desc_text).strip()
            desc_text = desc_text.strip(".").strip()
            if len(desc_text) > 250:
                desc_text = desc_text[:250]

            # Find book_id from path
            book_id = path.split("/")[0] if "/" in path else path

            out.append(f"{i}. {title} [{book_id}] — {path}\n   {desc_text}")
    except ET.ParseError:
        report(err="parse_error")
        return "Errore nel parsing della risposta Kiwix."

    if not out:
        report(results=0)
        return f"Nessun risultato in Kiwix per '{query}'."

    report(results=len(out), source="kiwix")
    result = "\n".join(out)
    result += "\nPer il testo completo: leggi_wiki(percorso)."
    return result


async def _leggi_wiki(ctx: ToolContext, args: Dict[str, Any]) -> str:
    percorso = (args.get("percorso") or "").strip()

    try:
        max_chars = max(500, min(int(args.get("max_chars") or 8000), 20000))
    except (TypeError, ValueError):
        max_chars = 8000

    base = settings().kiwix_url
    if not base:
        report(err="kiwix_disabled")
        return "Kiwix non è configurato."

    # Normalize percorso
    if percorso.startswith("http://") or percorso.startswith("https://"):
        # Extract path from URL
        parts = urlsplit(percorso)
        percorso = parts.path

    # Remove leading slashes and "/content/"
    percorso = percorso.lstrip("/")
    if percorso.startswith("content/"):
        percorso = percorso[8:]

    # Reject invalid paths
    if not percorso or ".." in percorso.split("/") or "://" in percorso:
        return "Percorso non valido: usa il percorso restituito da cerca_wiki."

    # Build URL
    url = f"{base}/content/{percorso}"

    try:
        resp = await http.client().get(url, follow_redirects=True, timeout=timeout_s())
    except httpx.HTTPError as e:
        report(err=type(e).__name__)
        return _unreachable(e)

    if resp.status_code == 404:
        return f"Articolo non trovato: {percorso}"
    elif resp.status_code >= 400:
        return f"Kiwix ha risposto HTTP {resp.status_code}."

    # Convert HTML to text
    try:
        text = html_to_text(resp.text)
    except Exception:
        text = resp.text

    # Truncate if needed
    if len(text) > max_chars:
        text = text[:max_chars] + "\n… (troncato)"

    report(source="kiwix")
    return text


# ── Registration ─────────────────────────────────────────────────────────────
CERCA = ServerTool(
    "cerca_wiki",
    "Search offline in Wikipedia, Stack Exchange, technical documentation (DevDocs), "
    "Arch Wiki, iFixit, medicine, travel, dictionary. Use BEFORE answering from memory about "
    "facts, dates, definitions, biographies, APIs and syntax, known errors, Linux commands, "
    "medical or travel context: for stable knowledge better than web_search; web_search remains for news, "
    "recent events, prices and hours. Returns title, source, path and excerpt: for full text use leggi_wiki. "
    "Sources mostly in English: write query in English with key terms.",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "search term"},
        "fonte": {"type": "string", "description": "optional: wikipedia, stackoverflow, "
                  "stackexchange, devdocs, linux, medicine, travel, dictionary, repair, "
                  "or a technology like python/docker"},
        "limite": {"type": "integer", "description": "max results, 1-10 (default 5)"}
    }, "required": ["query"]},
    _cerca_wiki, source="kiwix", feature="kiwix", untrusted="kiwix",
    ability="offline encyclopedia (Wikipedia and more, Kiwix)", idempotency="natural")

LEGGI = ServerTool(
    "leggi_wiki",
    "Read the full text of an article from the offline library (Wikipedia, Stack Exchange, DevDocs...) "
    "by the path returned by cerca_wiki: headings and code blocks preserved.",
    {"type": "object", "properties": {
        "percorso": {"type": "string", "description": "path from cerca_wiki"},
        "max_chars": {"type": "integer", "description": "max characters, 500-20000 (default 8000)"}
    }, "required": ["percorso"]},
    _leggi_wiki, source="kiwix", feature="kiwix", untrusted="kiwix", max_chars=20500, idempotency="natural")


def install() -> bool:
    """Optional add-on: register the tools only when `KIWIX_URL` is set, so an
    install without Kiwix never offers them. Idempotent; called at import."""
    on = bool((os.getenv("KIWIX_URL") or "").strip())
    for t in (CERCA, LEGGI):
        t.timeout_s = timeout_s() + 5      # the tool outlives its HTTP call
        if on:
            register(t)
        else:
            REGISTRY.pop(t.name, None)
    return on


install()
