# SPDX-License-Identifier: AGPL-3.0-only
"""Page provenance of a PDF's text (SPEC §156).

Two jobs, one matcher:

* At ingestion: where each page starts inside the text that is indexed
  (`page_starts`), so eri-rag-api can give every chunk `page_start`/`page_end`.
  For a Nextcloud PDF the text IS the pages joined, so this is exact; for a
  Paperless document the indexed text is Paperless' own `content` and the
  pages come from its archived PDF, so it is a match, not an identity.
* In the backfill: which pages an EXISTING chunk covers, from its text alone,
  without re-embedding anything.

Both compare a normalised form: letters and digits only, case-folded. Line
breaks, hyphenation spaces and punctuation differ between extractors (PDFium,
pdftotext, OCR) and must not break the match; the words themselves do not.
Every search moves forward only (`cursor`): a header repeated on each page
then matches the occurrence of the page being looked for, not the first one.
"""
from __future__ import annotations

from bisect import bisect_right
from typing import Iterable, List, Optional, Sequence, Tuple

ANCHOR = 32          # normalised chars that must match to place a page or a chunk
MIN_ANCHOR = 12      # a shorter anchor would match by chance
ANCHOR_STEPS = (0, 48, 96, 192, 384)   # where in the page/chunk anchors are tried


def normalise(text: str) -> Tuple[str, List[int]]:
    """(letters and digits case-folded, index in `text` of each kept char)."""
    out: List[str] = []
    idx: List[int] = []
    for i, ch in enumerate(text or ""):
        if ch.isalnum():
            for c in ch.casefold():
                out.append(c)
                idx.append(i)
    return "".join(out), idx


def _find(hay: str, needle: str, cursor: int) -> Optional[int]:
    """Where `needle` starts in `hay` at or after `cursor`, trying anchors at
    a few offsets of it (the start of a page can be a damaged OCR line)."""
    for a in ANCHOR_STEPS:
        anchor = needle[a:a + ANCHOR]
        if len(anchor) < MIN_ANCHOR:
            break
        pos = hay.find(anchor, cursor + a if a else cursor)
        if pos >= 0:
            return max(cursor, pos - a)
    return None


def page_starts(text: str, pages: Iterable[Tuple[int, str]]) -> List[List[int]]:
    """[[offset in `text`, page number], …], increasing, for every page found.

    `pages` are (1-based number, text) in order. A page that cannot be placed
    (blank, or its words are not in `text`) is skipped: its chars then count
    for the page before it, never for a page invented here."""
    hay, idx = normalise(text)
    out: List[List[int]] = []
    cursor = 0
    for number, ptext in pages:
        needle, _ = normalise(ptext)
        if len(needle) < MIN_ANCHOR:
            continue
        pos = _find(hay, needle, cursor)
        if pos is None or pos >= len(idx):
            continue
        off = idx[pos]
        if out and off <= out[-1][0]:
            continue
        out.append([off, int(number)])
        cursor = pos + 1
    return out


def page_at(starts: Sequence[Sequence[int]], offset: int) -> Optional[int]:
    """The page holding char `offset`, or None before the first known page."""
    if not starts:
        return None
    i = bisect_right([s[0] for s in starts], offset) - 1
    return int(starts[i][1]) if i >= 0 else None


def slice_starts(starts: Sequence[Sequence[int]], begin: int, end: int) -> List[List[int]]:
    """The page starts of `text[begin:end]`, relative to `begin`. The page
    already running at `begin` is the first entry, at offset 0."""
    out: List[List[int]] = []
    running = page_at(starts, begin)
    if running is not None:
        out.append([0, running])
    for off, page in starts:
        if begin < off < end:
            out.append([off - begin, int(page)])
    return out


def locate_chunks(full_text: str, pages: Sequence[Tuple[int, str]],
                  chunks: Sequence[str]) -> List[Optional[Tuple[int, int]]]:
    """For each chunk (in document order) its (page_start, page_end), or None
    when its text is not found in `full_text`. Backfill only: chunks overlap
    by ~100 chars, so the next search starts where the previous chunk began."""
    hay, idx = normalise(full_text)
    starts = page_starts(full_text, pages)
    out: List[Optional[Tuple[int, int]]] = []
    cursor = 0
    for ch in chunks:
        needle, _ = normalise(ch)
        pos = _find(hay, needle, cursor) if len(needle) >= MIN_ANCHOR else None
        if pos is None or pos >= len(idx):
            out.append(None)
            continue
        last = min(pos + len(needle) - 1, len(idx) - 1)
        a, b = page_at(starts, idx[pos]), page_at(starts, idx[last])
        if a is None:
            out.append(None)
            continue
        out.append((a, max(a, b or a)))
        cursor = pos + 1
    return out
