# SPDX-License-Identifier: AGPL-3.0-only
"""Text of an EPUB (2 or 3), read with ``zipfile`` + BeautifulSoup.

Replaces ``ebooklib`` (AGPL-3.0). An EPUB is a zip: ``META-INF/container.xml``
names the OPF package document, whose ``<spine>`` lists the content documents
in reading order. We read them in that order (``ebooklib`` iterated the
manifest, whose order is arbitrary, and included the navigation document, so
the table of contents was indexed as if it were a chapter). Content documents
that are in the manifest but not in the spine (rare: footnote files some
generators forget to list) are appended at the end so no text is lost.

Block-level elements are separated by newlines: ``get_text()`` without a
separator glued «Capitolo 1» to the first sentence when the XHTML had no
whitespace between the tags.
"""
from __future__ import annotations

import io
import logging
import posixpath
import re
import zipfile
from urllib.parse import unquote
from xml.etree import ElementTree as ET

log = logging.getLogger("extractors.epub")

_DOC_TYPES = {"application/xhtml+xml", "text/html", "application/xml", "text/xml"}
# A real book is a few MB of XHTML; this only stops a zip bomb.
_MAX_UNCOMPRESSED = 256 * 1024 * 1024
_BLOCKS = ["p", "div", "section", "article", "aside", "header", "footer", "nav",
           "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "blockquote",
           "pre", "tr", "td", "th", "caption", "table", "figure", "figcaption", "br", "hr", "title"]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _opf_path(z: zipfile.ZipFile) -> str | None:
    try:
        root = ET.fromstring(z.read("META-INF/container.xml"))
        for el in root.iter():
            if _local(el.tag) == "rootfile" and el.get("full-path"):
                return el.get("full-path")
    except (KeyError, ET.ParseError):
        pass
    opfs = [n for n in z.namelist() if n.lower().endswith(".opf")]
    return opfs[0] if opfs else None


def reading_order(z: zipfile.ZipFile) -> list[str]:
    """Zip member names of the content documents, in reading order."""
    names = set(z.namelist())
    opf = _opf_path(z)
    if opf and opf in names:
        try:
            root = ET.fromstring(z.read(opf))
        except ET.ParseError:
            root = None
        if root is not None:
            base = posixpath.dirname(opf)
            manifest: dict[str, tuple[str, str, str]] = {}
            spine: list[tuple[str, bool]] = []
            for el in root.iter():
                name = _local(el.tag)
                if name == "item" and el.get("id") and el.get("href"):
                    href = posixpath.normpath(posixpath.join(base, unquote(el.get("href").split("#")[0])))
                    manifest[el.get("id")] = (href, (el.get("media-type") or "").lower(),
                                              el.get("properties") or "")
                elif name == "itemref" and el.get("idref"):
                    spine.append((el.get("idref"), (el.get("linear") or "yes").lower() != "no"))
            ordered: list[str] = []
            for want_linear in (True, False):          # non-linear items (notes) after the text
                for idref, linear in spine:
                    if linear == want_linear and idref in manifest:
                        href = manifest[idref][0]
                        if href in names and href not in ordered:
                            ordered.append(href)
            for href, mtype, props in manifest.values():
                if (mtype in _DOC_TYPES and "nav" not in props.split() and href in names
                        and href not in ordered and not href.lower().endswith((".ncx", ".opf"))):
                    ordered.append(href)
            if ordered:
                return ordered
    # No usable OPF: every (X)HTML file, in archive order.
    return [n for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))]


def html_text(data: bytes) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(data, "html.parser")
    # <title> stays: it is often the only place a chapter names its subject.
    for tag in soup(["script", "style"]):
        tag.decompose()
    for tag in soup.find_all(_BLOCKS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    text = soup.get_text()
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def epub_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > _MAX_UNCOMPRESSED:
            raise ValueError("epub: uncompressed size over limit")
        parts = []
        for name in reading_order(z):
            try:
                t = html_text(z.read(name))
            except Exception as e:  # one broken chapter must not lose the book
                log.warning(f"extractors.epub: skip {name}: {e}")
                continue
            if t:
                parts.append(t)
    return "\n\n".join(parts).strip()
