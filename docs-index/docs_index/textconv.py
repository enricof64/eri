# SPDX-License-Identifier: AGPL-3.0-only
"""HTML -> plain text with code fences, and a chunker that never splits code."""
from __future__ import annotations

import re
from typing import Iterable, Iterator

from bs4 import BeautifulSoup, NavigableString, Tag

_SKIP = {"script", "style", "nav", "header", "footer", "svg", "button", "form", "aside", "noscript"}
_BLOCK = {"p", "div", "li", "ul", "ol", "tr", "table", "section", "article", "blockquote", "dl", "dt", "dd",
          "h1", "h2", "h3", "h4", "h5", "h6", "br", "hr"}
_WS = re.compile(r"[ \t\r\f\v]+")


def _lang_of(pre: Tag) -> str:
    for el in [pre] + list(pre.find_all(True, limit=2)):
        for c in el.get("class") or []:
            m = re.match(r"(?:language|lang|highlight-source|brush:)-?([\w+#-]+)", c)
            if m:
                return m.group(1)
    return ""


def node_to_text(node: Tag) -> str:
    """Convert a bs4 subtree to text. <pre> becomes a fenced block, <code> inline backticks."""
    out: list[str] = []

    def walk(n) -> None:
        if isinstance(n, NavigableString):
            s = str(n)
            if s.strip() or " " in s:
                out.append(_WS.sub(" ", s.replace("\n", " ")))
            return
        if not isinstance(n, Tag) or n.name in _SKIP:
            return
        if n.name == "pre":
            code = n.get_text()
            out.append("\n```" + _lang_of(n) + "\n" + code.strip("\n") + "\n```\n")
            return
        if n.name == "code":
            t = n.get_text()
            out.append("`" + t.replace("`", "'") + "`" if t.strip() else "")
            return
        if n.name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            out.append("\n\n" + "#" * int(n.name[1]) + " ")
            for c in n.children:
                walk(c)
            out.append("\n")
            return
        if n.name == "li":
            out.append("\n- ")
        elif n.name in _BLOCK:
            out.append("\n")
        for c in n.children:
            walk(c)
        if n.name in _BLOCK and n.name != "li":
            out.append("\n")

    walk(node)
    text = "".join(out)
    # tidy: strip trailing spaces per line, collapse blank runs, keep fenced code verbatim
    parts = re.split(r"(```.*?```)", text, flags=re.S)
    res = []
    for p in parts:
        if p.startswith("```"):
            res.append(p)
        else:
            p = "\n".join(l.strip() for l in p.split("\n"))
            res.append(re.sub(r"\n{3,}", "\n\n", p))
    return re.sub(r"\n{3,}", "\n\n", "".join(res)).strip()


def html_to_text(html: str | bytes, selector: str | None = None) -> tuple[str, str]:
    """Return (title, text) of an HTML page; `selector` picks the main container."""
    soup = BeautifulSoup(html, "lxml")
    title = (soup.title.get_text(strip=True) if soup.title else "") or ""
    h1 = soup.find("h1")
    if h1 is not None and h1.get_text(strip=True):
        title = h1.get_text(" ", strip=True)
    root = None
    if selector:
        root = soup.select_one(selector)
    root = root or soup.find("main") or soup.find("article") or soup.body or soup
    return title, node_to_text(root)


def truncate_keep_code(text: str, limit: int) -> str:
    """Cut at `limit` chars on a paragraph/line boundary; close an open code fence."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    nl = max(cut.rfind("\n\n"), cut.rfind("\n"), cut.rfind(". "))
    if nl > limit * 0.6:
        cut = cut[: nl + 1]
    cut = cut.rstrip()
    if cut.count("```") % 2 == 1:
        i = cut.rfind("```")
        if len(cut[i:].strip("`\n ")) < 12:      # a fence opened but nothing inside: drop it
            cut = cut[:i].rstrip()
        else:
            cut += "\n```"
    return cut + " ..."


_FENCE = re.compile(r"(```.*?```)", re.S)


def _atoms(text: str) -> Iterator[str]:
    """Paragraph-sized pieces; a fenced block is one atom however long it is."""
    for part in _FENCE.split(text):
        if part.startswith("```"):
            yield part
        else:
            for para in re.split(r"\n{2,}", part):
                if para.strip():
                    yield para.strip()


def chunk_text(text: str, target: int = 800, overlap: int = 100) -> list[str]:
    """~`target` chars per chunk with `overlap` chars carried over; code blocks are never split."""
    chunks: list[str] = []
    cur = ""
    for atom in _atoms(text):
        if cur and len(cur) + len(atom) + 2 > target:
            chunks.append(cur)
            tail = cur[-overlap:] if overlap and "```" not in cur[-overlap:] else ""
            if tail:
                sp = tail.find(" ")
                tail = tail[sp + 1:] if 0 <= sp < len(tail) - 1 else tail
            cur = (tail + "\n\n" + atom).strip() if tail else atom
        else:
            cur = (cur + "\n\n" + atom) if cur else atom
        while len(cur) > target * 3 and "```" not in cur:   # one huge prose atom
            chunks.append(cur[:target])
            cur = cur[target - overlap:]
    if cur.strip():
        chunks.append(cur)
    return chunks


def split_markdown_sections(md: str) -> Iterator[tuple[list[str], str]]:
    """Yield (heading path, body) for a markdown/mdx document; fenced code is respected."""
    path: list[tuple[int, str]] = []
    buf: list[str] = []
    in_code = False
    for line in md.split("\n"):
        if line.strip().startswith("```") or line.strip().startswith("~~~"):
            in_code = not in_code
        m = None if in_code else re.match(r"^(#{1,6})\s+(.*\S)\s*$", line)
        if m:
            if buf and "".join(buf).strip():
                yield [h for _, h in path], "\n".join(buf).strip()
            buf = []
            lvl = len(m.group(1))
            while path and path[-1][0] >= lvl:
                path.pop()
            path.append((lvl, m.group(2).strip()))
        else:
            buf.append(line)
    if buf and "".join(buf).strip():
        yield [h for _, h in path], "\n".join(buf).strip()


def clean_md_for_index(md: str) -> str:
    """Drop front matter, HTML comments and import lines from MDX/Markdown sources."""
    md = re.sub(r"\A---\n.*?\n---\n", "", md, flags=re.S)
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
    md = re.sub(r"^\s*(import|export)\s+.*$", "", md, flags=re.M)
    return md


def best_window(text: str, query_terms: Iterable[str], limit: int = 550) -> str:
    """Pick the excerpt of at most `limit` chars with the best overlap with the query terms.

    Code fences are kept whole when they fit and counted only up to 8 lines (SPEC 781.3).
    """
    terms = {t.lower() for t in query_terms if len(t) > 2}
    text = text.strip()
    if len(text) <= limit:
        return _cap_code(text, limit)
    # candidate windows start at atom boundaries
    atoms = list(_atoms(text))
    best, best_score = atoms[0] if atoms else text[:limit], -1.0
    for i in range(len(atoms)):
        win = ""
        for j in range(i, len(atoms)):
            nxt = (win + "\n\n" + atoms[j]) if win else atoms[j]
            if len(nxt) > limit and win:
                break
            win = nxt
            if len(win) >= limit:
                break
        low = win.lower()
        score = sum(1 for t in terms if t in low) - (0.001 * i)
        if score > best_score:
            best, best_score = win, score
    return _cap_code(truncate_keep_code(best, limit) if len(best) > limit else best, limit)


def _cap_code(text: str, limit: int) -> str:
    def shrink(m: re.Match) -> str:
        lines = m.group(0).split("\n")
        if len(lines) > 10:   # fence + 8 lines + fence
            lines = lines[:9] + ["...", "```"]
        return "\n".join(lines)
    text = _FENCE.sub(shrink, text)
    return text if len(text) <= limit else truncate_keep_code(text, limit)
