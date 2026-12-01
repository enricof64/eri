# SPDX-License-Identifier: AGPL-3.0-only
"""PDF text and page images for ingest, on permissively licensed engines.

Default engine: PDFium through ``pypdfium2`` (Apache-2.0 / BSD-3-Clause), the
renderer Chrome uses. Pages whose PDFium text shows the one failure mode we
measured on the real corpus (TrueType fonts without an /Encoding decoded as
Mac Roman: «dÈtails», «rËglement») are re-read with ``pdfminer.six`` (MIT),
which decodes those fonts the way Acrobat does.

``pymupdf`` (AGPL-3.0) is NOT a dependency. If an operator installs it (build
arg ``INGEST_EXTRAS=pymupdf``) and sets ``PDF_TEXT_ENGINE=pymupdf`` it is used
instead. On the benchmark it was not better than this module, so nothing picks
it automatically: docs/benchmarks/pdf-epub-msg.md.

Text post-processing, identical for every engine:
  * line breaks normalised to ``\\n``;
  * typographic ligatures (U+FB00..U+FB06) expanded: «ﬁnanza» -> «finanza»,
    otherwise keyword search and the embedder see a different word;
  * words hyphenated across a line break are re-joined when both halves are
    lower-case letters («rendi-\\nconto» -> «rendiconto\\n»). A fragment that
    already contains a hyphen («Saint-Vallier-\\nde-Thiey») is left alone.
"""
from __future__ import annotations

import collections
import ctypes
import functools
import io
import logging
import os
import re

log = logging.getLogger("extractors.pdf")

ENGINE = (os.getenv("PDF_TEXT_ENGINE") or "auto").strip().lower()

_LIGATURES = {
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
    "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st",
}
_LIG_RE = re.compile("[\ufb00-\ufb06]")
# Letter classes: Latin letters incl. accented ones (Latin-1 + Latin Extended-A).
_LOW = "a-zß-öø-ÿœšžłđčćęąńśźż"
_HYPHEN_RE = re.compile(rf"(?<![\w-])((?:[A-ZÀ-ÖØ-Þ])?[{_LOW}]+)-\n([{_LOW}]+)([^\S\n]*)")
# An upper-case accented capital between two lower-case letters never occurs
# in real words; it is the signature of a Mac Roman / WinAnsi mix-up.
_MOJIBAKE_RE = re.compile(rf"(?<=[{_LOW}])[ÀÈÉÌÒÙÄËÏÖÜÂÊÎÔÛÇ](?=[{_LOW}])")


def _dehyphenate(text: str) -> str:
    def join(m: re.Match) -> str:
        return f"{m.group(1)}{m.group(2)}\n"
    return _HYPHEN_RE.sub(join, text)


def clean(text: str) -> str:
    """Post-processing shared by every engine (see module docstring)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _LIG_RE.sub(lambda m: _LIGATURES[m.group(0)], text)
    return _dehyphenate(text)


# ── PDFium ────────────────────────────────────────────────────────────────

def _pdfium_page_text(textpage) -> str:
    """Text of one page from PDFium's character stream.

    PDFium already emits spaces and line breaks where it sees them. It does not
    separate two text objects that sit next to each other without a space glyph
    (a numbered badge and its label, adjacent table cells, chart labels), so
    «1» + «Plan» came out as «1Plan». We walk the characters and add a space
    when a new text object starts after a visible gap, or a newline when the
    baseline moves. Rotated characters keep PDFium's own separators.
    """
    import pypdfium2.raw as R

    raw = textpage.raw
    n = R.FPDFText_CountChars(raw)
    if n <= 0:
        return ""
    # The whole page in one call: one UTF-16 unit per char index. A page with
    # characters outside the BMP breaks that 1:1 mapping and takes the slow
    # path (one call per char).
    text = textpage.get_text_range(0, n)
    if len(text) != n:
        text = "".join(chr(u) if 0 < (u := R.FPDFText_GetUnicode(raw, i)) <= 0x10FFFF else "\0"
                       for i in range(n))
    # Text object of every char, as an address: ctypes pointers to the same
    # object do not compare equal, their addresses do.
    objs = [ctypes.cast(R.FPDFText_GetTextObject(raw, i), ctypes.c_void_p).value for i in range(n)]
    size = collections.Counter(objs)
    rect = R.FS_RECTF()

    def box(i):
        if R.FPDFText_GetCharAngle(raw, i) != 0:
            return None
        R.FPDFText_GetLooseCharBox(raw, i, rect)
        return (rect.left, rect.right, rect.bottom, rect.top)

    out: list[str] = []
    prev_i = None        # index of the previous visible char, None after a separator
    for i, ch in enumerate(text):
        if ch in "\r\n":
            if out and out[-1] != "\n":
                out.append("\n")
            prev_i = None
            continue
        if ch in "\x02\ufffe":
            # PDFium marks a hyphen at a line break as U+0002 (U+FFFE in
            # FPDFText_GetText). Put the hyphen and the line break back;
            # clean() then re-joins the word with the same rule used for the
            # other engines.
            out.extend(("-", "\n"))
            prev_i = None
            continue
        if ch == "\0":
            continue
        if ch.isspace():
            if out and out[-1] not in " \n":
                out.append(" ")
            prev_i = None
            continue
        if prev_i is not None and objs[i] != objs[prev_i]:
            # Geometry only where two text objects touch: that is the one
            # place PDFium may have left out a separator.
            cur, prv = box(i), box(prev_i)
            if cur and prv and cur[3] > cur[2] and prv[3] > prv[2]:
                h, ph = cur[3] - cur[2], prv[3] - prv[2]
                overlap = min(cur[3], prv[3]) - max(cur[2], prv[2])
                if overlap < 0.3 * min(h, ph):
                    out.append("\n")
                elif cur[1] < prv[0]:
                    out.append(" ")
                elif cur[0] - prv[1] > 0.05 * max(h, ph) and (size[objs[i]] > 1 or size[objs[prev_i]] > 1):
                    # Letter-spaced headings («a r t i c l e») put every glyph
                    # in its own object: two one-char objects are never split.
                    out.append(" ")
        out.append(ch)
        prev_i = i
    return "".join(out)


def _pdfium_doc(data: bytes):
    import pypdfium2 as pdfium
    return pdfium.PdfDocument(data)


def _pdfium_pages(data: bytes) -> list[str]:
    pdf = _pdfium_doc(data)
    try:
        pages = []
        for i in range(len(pdf)):
            # One damaged page costs that page, not the document.
            try:
                page = pdf[i]
            except Exception as e:
                log.warning(f"extractors.pdf: page {i + 1} unreadable: {e}")
                pages.append("")
                continue
            try:
                tp = page.get_textpage()
                try:
                    pages.append(_pdfium_page_text(tp))
                finally:
                    tp.close()
            except Exception as e:
                log.warning(f"extractors.pdf: page {i + 1} text unreadable: {e}")
                pages.append("")
            finally:
                page.close()
        return pages
    finally:
        pdf.close()


def _pdfminer_pages(data: bytes, page_numbers: list[int]) -> dict[int, str]:
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextContainer

    wanted = sorted(set(page_numbers))
    got: dict[int, str] = {}
    layouts = extract_pages(io.BytesIO(data), page_numbers=wanted, laparams=LAParams())
    for idx, layout in zip(wanted, layouts):
        got[idx] = "".join(el.get_text() for el in layout if isinstance(el, LTTextContainer))
    return got


def _repair_mojibake(data: bytes, pages: list[str]) -> list[str]:
    suspect = [i for i, t in enumerate(pages) if len(_MOJIBAKE_RE.findall(t)) >= 2]
    if not suspect:
        return pages
    try:
        alt = _pdfminer_pages(data, suspect)
    except Exception as e:  # pdfminer is the fallback, never the reason to fail
        log.warning(f"extractors.pdf: pdfminer fallback failed: {e}")
        return pages
    out = list(pages)
    for i in suspect:
        a = alt.get(i, "")
        if len(_MOJIBAKE_RE.findall(a)) < len(_MOJIBAKE_RE.findall(pages[i])) \
                and len(a.split()) >= 0.8 * len(pages[i].split()):
            out[i] = a
    return out


# ── optional pymupdf (AGPL, not shipped) ───────────────────────────────────

def _pymupdf_pages(data: bytes) -> list[str]:
    import pymupdf  # optional, AGPL-3.0, not in the image: docs/benchmarks/pdf-epub-msg.md
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        return [p.get_text() for p in doc]
    finally:
        doc.close()


@functools.lru_cache(maxsize=1)
def _use_pymupdf() -> bool:
    if ENGINE != "pymupdf":
        return False
    try:
        import pymupdf  # noqa: F401
        return True
    except ImportError:
        log.warning("extractors.pdf: PDF_TEXT_ENGINE=pymupdf but pymupdf is not installed; using pdfium")
        return False


# ── public API ─────────────────────────────────────────────────────────────

def engine_name() -> str:
    """For the ingest log: which engine produced the text."""
    return "pymupdf" if _use_pymupdf() else "pdfium"


def page_texts(data: bytes) -> list[str]:
    """One string per page, cleaned. Raises on an unreadable PDF."""
    if _use_pymupdf():
        pages = _pymupdf_pages(data)
    else:
        pages = _repair_mojibake(data, _pdfium_pages(data))
    # Every non-empty page ends with a line break, as pymupdf's did: joined
    # with "\n" by the caller, page boundaries become blank lines, which is
    # where the RAG chunker prefers to cut (measured: docs/benchmarks/).
    return [_end_line(clean(p)) for p in pages]


def _end_line(text: str) -> str:
    text = text.rstrip(" ")
    return text if not text or text.endswith("\n") else text + "\n"


class PdfPages:
    """An open PDF for page rendering (the OCR fallback for scanned PDFs)."""

    def __init__(self, data: bytes):
        self._pdf = _pdfium_doc(data)

    def __len__(self) -> int:
        return len(self._pdf)

    def render_png(self, index: int, dpi: int = 150) -> bytes:
        page = self._pdf[index]
        try:
            image = page.render(scale=dpi / 72).to_pil()
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()
        finally:
            page.close()

    def close(self) -> None:
        self._pdf.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
