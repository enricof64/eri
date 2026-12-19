# SPDX-License-Identifier: MPL-2.0
"""The pure parts of eri-rag-api: chunker, page spans, ingest job keys, rank fusion.

No database, no HTTP, no FastAPI: server.py imports them, and shared/rag-golden/gen.py turns them
into vectors that a second implementation must reproduce byte for byte (rust-plan-data-plane §5:
code points not bytes, Python's `str.strip()`, the order of ties, banker's rounding).
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Sequence

CHUNK_SIZE, CHUNK_OVER, CHUNK_MIN = 800, 100, 40

# Room reserved for the chunk indexes of one part. A part is capped by RAG_PART_MAX_CHARS in
# eri-brain-ingest (400k) and by the 2M-character cap of the request model: 2M / CHUNK_MIN =
# 50,000 chunks in the absurd case, so 100,000 cannot be exceeded and parts never overlap.
CHUNK_INDEX_STRIDE = 100_000

#: k of Reciprocal Rank Fusion
RRF_K = 60


def chunk_text(text: str):
    """Split into ~CHUNK_SIZE chunks, preferring paragraph then sentence
    boundaries so chunks stay semantically coherent for embedding."""
    return [c for c, _a, _b in chunk_spans(text)]


def chunk_spans(text: str):
    """`chunk_text` with where each chunk is: [(chunk, start, end), …], with
    `text[start:end].strip() == chunk` (SPEC §156: the pages of a chunk).
    Offsets are in code points (Python string indexes)."""
    chunks, start, n = [], 0, len(text)
    while start < n:
        end = min(start + CHUNK_SIZE, n)
        if end < n:
            window = text[start:end]
            cut = window.rfind("\n\n")
            if cut < CHUNK_SIZE // 2:
                cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "), window.rfind("\n"))
            if cut >= CHUNK_SIZE // 2:
                end = start + cut + 1
        raw = text[start:end]
        c = raw.strip()
        if len(c) > CHUNK_MIN:
            lead = len(raw) - len(raw.lstrip())
            chunks.append((c, start + lead, start + lead + len(c)))
        if end >= n:
            break
        start = max(end - CHUNK_OVER, start + 1)
    return chunks


def normalize_page_starts(v) -> Optional[List[List[int]]]:
    """Well-formed pairs only (offset >= 0, page >= 1), offsets increasing;
    anything else is dropped, never repaired into a page that is not there."""
    out: List[List[int]] = []
    for pair in v or []:
        if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                or any(isinstance(x, bool) or not isinstance(x, int) for x in pair)):
            continue
        off, page = pair
        if off < 0 or not 1 <= page <= 100_000 or (out and off <= out[-1][0]):
            continue
        out.append([off, page])
    return out or None


def chunk_pages(page_starts: Optional[List[List[int]]], start: int, end: int):
    """(page_start, page_end) of the chars [start, end), or None."""
    if not page_starts:
        return None
    first = last = None
    for off, page in page_starts:
        if off <= start:
            first = page
        if off < end:
            last = page
        else:
            break
    if first is None:
        return None
    return first, max(first, last or first)


def logical_job_key(user: str, source: str, doc_id: str, part_index: int) -> str:
    """One document part, whatever its version: a newer version supersedes the queued older one.
    The part is in the key: without it, queueing part 2 would supersede part 1 of the same document."""
    return hashlib.sha256("\0".join([user, source, doc_id, str(part_index)]).encode()).hexdigest()


def job_key(user: str, source: str, doc_id: str, pipeline_version: str, content_hash: str,
            text: str, part_index: int) -> str:
    """One version of one document part: queued only once, including after a restart. Without a
    content_hash the text's own SHA-256 stands in for it."""
    raw = "\0".join([user, source, doc_id, pipeline_version,
                     content_hash or hashlib.sha256(text.encode()).hexdigest(), str(part_index)])
    return hashlib.sha256(raw.encode()).hexdigest()


def rrf_fuse(vec_rows: Sequence[Dict[str, Any]], fts_rows: Sequence[Dict[str, Any]],
             k: int = RRF_K) -> List[Dict[str, Any]]:
    """Reciprocal Rank Fusion of the vector leg and the full-text leg.

    [{"row", "rrf", "vec_score"}] best first. Insertion order is vector rows first, then the
    full-text rows not already there; the sort is stable, so equal scores keep that order."""
    fused: Dict[Any, Dict[str, Any]] = {}
    for rank, r in enumerate(vec_rows):
        fused[r["id"]] = {"row": r, "rrf": 1 / (k + rank + 1), "vec_score": float(r["score"])}
    for rank, r in enumerate(fts_rows):
        if r["id"] in fused:
            fused[r["id"]]["rrf"] += 1 / (k + rank + 1)
        else:
            fused[r["id"]] = {"row": r, "rrf": 1 / (k + rank + 1), "vec_score": None}
    return sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)


def hit_score(m: Dict[str, Any], k: int = RRF_K) -> float:
    """The score a hit shows: its cosine when the vector leg found it, else rrf*k rounded to 4
    places (Python's round: half to even)."""
    return m["vec_score"] if m["vec_score"] is not None else round(m["rrf"] * k, 4)
