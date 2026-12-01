# SPDX-License-Identifier: AGPL-3.0-only
"""Source loaders: ZIM archives, markdown/adoc trees, tldr-pages -> unit dicts.

Every loader yields `(cursor, unit)`; a cursor is an opaque string the builder stores at each checkpoint and
hands back to resume. Loaders never touch the network.
"""
from __future__ import annotations

import os
import re
import zipfile
from pathlib import Path
from typing import Iterator, Optional

from . import so as so_mod
from .licence import so_licence
from .textconv import chunk_text, clean_md_for_index, html_to_text, split_markdown_sections

# Upstream licence of each DevDocs book (the ZIM carries none). Anything missing -> "unknown" -> copy:no.
DEVDOCS_LICENCE = {
    "python": "PSF-2.0", "typescript": "Apache-2.0", "kotlin": "Apache-2.0", "docker": "Apache-2.0",
    "react": "CC BY 4.0", "nginx": "BSD-2-Clause", "postgresql": "PostgreSQL licence", "git": "GPL-2.0 (docs)",
    "bash": "GFDL-1.3 (docs)", "node": "MIT", "go": "BSD-3-Clause", "rust": "MIT OR Apache-2.0",
    "javascript": "CC BY-SA 2.5", "html": "CC BY-SA 2.5", "css": "CC BY-SA 2.5", "dom": "CC BY-SA 2.5",
    "http": "CC BY-SA 2.5", "kubernetes": "CC BY 4.0", "vite": "MIT", "vitest": "MIT", "jest": "MIT",
    "eslint": "MIT", "sqlite": "Public domain", "redis": "BSD-3-Clause", "fastapi": "MIT", "django": "BSD-3-Clause",
    "flask": "BSD-3-Clause", "pytest": "MIT", "numpy": "BSD-3-Clause", "pandas": "BSD-3-Clause",
    "tailwindcss": "MIT", "cmake": "BSD-3-Clause", "terraform": "MPL-2.0 / BUSL (docs)",
}
_HTML_SELECTORS = {"mdn": "main, article", "man": "#content, main, article", "pep": "article, main, #content"}


def _prefix(title: str, path: list[str]) -> str:
    crumbs = [title] + [h for h in path if h and h != title]
    return " > ".join(crumbs[:4])


def text_to_units(shard: str, book: str, doc: str, title: str, text: str, *, licence: str, url_path: str,
                  kind: str = "ref", author: str = "", target: int = 800, overlap: int = 100) -> Iterator[dict]:
    """Split a document by headings, then into ~800-char chunks (100 overlap); code blocks stay whole."""
    n = 0
    # Merge neighbouring short sections: a man page has a dozen headings of two lines each, and a unit per
    # heading would make 10x more vectors with no better answers. A merged unit keeps the heading lines.
    merged: list[tuple[list[str], str]] = []
    for hpath, body in split_markdown_sections(text):
        body = re.sub(r"lit-(part|node)[^\n]*", "", body)           # web-component markers in zimit crawls
        if merged and len(merged[-1][1]) + len(body) < target and len(hpath) >= 1:
            prev_path, prev_body = merged[-1]
            merged[-1] = (prev_path, prev_body + "\n\n" + ("#" * max(len(hpath), 1) + " " + hpath[-1]) + "\n" + body)
        else:
            merged.append((hpath, body))
    for hpath, body in merged:
        head = _prefix(title, hpath)
        for ch in chunk_text(body, target, overlap):
            n += 1
            anchor = re.sub(r"[^a-z0-9]+", "-", (hpath[-1] if hpath else "").lower()).strip("-")
            yield {
                "id": f"{shard}:{book}/{doc}#{n}", "doc": f"{book}/{doc}", "book": book, "title": head,
                "kind": kind, "text": ch, "tags": book, "licence": licence, "author": author,
                "url_path": url_path + (f"#{anchor}" if anchor else ""),
            }


def _book_licence(shard: str, book: str, zim_licence: Optional[str]) -> str:
    if shard == "mdn":
        return "CC BY-SA 2.5"
    if shard == "pep":
        return "CC0 / Public domain"
    if shard == "man":
        return "per page (GPL/BSD docs)"
    return DEVDOCS_LICENCE.get(book) or zim_licence or "unknown"


# ── ZIM -----------------------------------------------------------------------------------
def zim_ranges(zim_path: str, step: int = 2000) -> list[tuple[int, int]]:
    from libzim.reader import Archive
    n = Archive(zim_path).all_entry_count
    return [(i, min(i + step, n)) for i in range(0, n, step)]


def parse_zim_clusters(args: tuple) -> list[dict]:
    """Worker for Stack Exchange ZIMs: clusters [start, stop) read in file order, pages recognised by content."""
    from .zimscan import ZimClusters, is_html
    zim_path, start, stop, cfg = args
    z = ZimClusters(zim_path)
    out: list[dict] = []
    try:
        for ci, _k, blob in z.blobs(start, stop):
            if not is_html(blob) or b'id="question"' not in blob[:200_000] and b"class=\"question" not in blob[:200_000]:
                continue
            try:
                u = so_unit(blob, "", cfg)
            except Exception:
                continue
            if u:
                out.append(u)
    finally:
        z.close()
    return out


def parse_zim_range(args: tuple) -> list[dict]:
    """Worker: parse entries [start, stop) of one ZIM into units. Pure function of its arguments."""
    from libzim.reader import Archive
    zim_path, start, stop, cfg = args
    arc = Archive(zim_path)
    out: list[dict] = []
    kind = cfg["type"]
    for i in range(start, stop):
        try:
            e = arc.get_entry_by_id(i)
            if e.is_redirect:
                continue
            path = e.path
            if kind in ("so", "se"):
                if not path.startswith("questions/") or "/tagged" in path:
                    continue
                item = e.get_item()
                if item.mimetype != "text/html":
                    continue
                raw = bytes(item.content)
                u = so_unit(raw, path, cfg)
                if u:
                    out.append(u)
            else:
                item = e.get_item()
                if item.mimetype != "text/html" or path.startswith(("assets/", "static/")):
                    continue
                if cfg.get("skip") and re.search(cfg["skip"], path):
                    continue
                title, text = html_to_text(bytes(item.content), _HTML_SELECTORS.get(cfg["shard"]) if cfg.get("selector", True) else None)
                if len(text) < 80:
                    continue
                lic = _book_licence(cfg["shard"], cfg["book"], cfg.get("licence"))
                out.extend(text_to_units(cfg["shard"], cfg["book"], path, title or path, text, licence=lic,
                                         url_path=path, kind=cfg.get("kind", "ref")))
        except Exception:   # a broken page must not stop a night of work
            continue
    return out


_TAG_RE = re.compile(rb'rel="tag"[^>]*>([^<]+)<')
_SCORE_RE = re.compile(rb'class="answer[^"]*"[^>]*data-score="(-?\d+)"|data-score="(-?\d+)"[^>]*class="answer')


def so_unit(raw: bytes, path: str, cfg: dict) -> Optional[dict]:
    """Cheap byte-level prefilter first (tags, accepted/score), then the full parse of the few candidates."""
    wanted = cfg.get("tag_filter", True)
    if wanted:
        tags = [t.decode("utf-8", "ignore") for t in _TAG_RE.findall(raw)]
        if not any(so_mod.tag_language(t) for t in tags):
            return None
    min_score = cfg.get("min_score", 5)
    if b"accepted-answer" not in raw and not any(
            int(a or b) >= min_score for a, b in _SCORE_RE.findall(raw)):
        return None
    page = so_mod.parse_so_page(raw, path)
    if page is None or not page.passes(min_score):
        return None
    u = so_mod.page_to_unit(page, site=cfg.get("site", cfg["shard"]))
    if u is None:
        return None
    u["id"] = u["doc"]
    u["book"] = cfg.get("site", cfg["shard"])
    return u


# ── Trees -----------------------------------------------------------------------------------
def _adoc_to_md(s: str) -> str:
    s = re.sub(r"^(={1,6}) ", lambda m: "#" * len(m.group(1)) + " ", s, flags=re.M)
    s = re.sub(r"^\[source,?\s*([\w+#-]*)[^\]]*\]\n-{4,}\n", lambda m: f"```{m.group(1)}\n", s, flags=re.M)
    s = re.sub(r"^-{4,}\n", "```\n", s, flags=re.M)
    s = re.sub(r"^include::.*$", "", s, flags=re.M)
    return s


def iter_tree(root: str, *, shard: str, book: str, licence: str, url_base: str,
              exts=(".md", ".mdx", ".adoc"), start: int = 0) -> Iterator[tuple[str, list[dict]]]:
    """One (cursor, units) per file, in sorted path order; `start` = index of the first file to read."""
    files = sorted(p for p in Path(root).rglob("*") if p.suffix in exts and ".git" not in p.parts)
    for i, p in enumerate(files):
        if i < start:
            continue
        rel = str(p.relative_to(root))
        try:
            text = p.read_text("utf-8", "replace")
        except OSError:
            continue
        if p.suffix == ".adoc":
            text = _adoc_to_md(text)
        text = clean_md_for_index(text)
        title = next((h for lvl, h in re.findall(r"^(#)\s+(.*\S)", text, flags=re.M)), p.stem.replace("-", " "))
        units = list(text_to_units(shard, book, rel, title, text, licence=licence,
                                   url_path=f"{url_base.rstrip('/')}/{rel}"))
        yield str(i + 1), units


def iter_tldr(zip_path: str, *, licence: str = "CC BY 4.0", start: int = 0) -> Iterator[tuple[str, list[dict]]]:
    """tldr-pages: one unit per command page (they are tiny)."""
    with zipfile.ZipFile(zip_path) as z:
        names = sorted(n for n in z.namelist() if re.match(r"pages/[^/]+/[^/]+\.md$", n))
        for i, n in enumerate(names):
            if i < start:
                continue
            platform, cmd = n.split("/")[1], Path(n).stem
            text = z.read(n).decode("utf-8", "replace")
            yield str(i + 1), [{
                "id": f"tldr:{platform}/{cmd}", "doc": f"{platform}/{cmd}", "book": "tldr", "title": f"{cmd} ({platform})",
                "kind": "ref", "text": text.strip(), "tags": f"{cmd} {platform}", "licence": licence,
                "author": "tldr-pages contributors", "url_path": f"https://github.com/tldr-pages/tldr/blob/main/{n}"}]
