# SPDX-License-Identifier: MPL-2.0
"""leggi_documento (SPEC §163): read INSIDE one known Brain document.

ask_brain returns 400-character snippets of chunks ranked over the whole
Brain; estrai_da_documenti runs an extraction model over every document it
selects (~90-130 s for one long contract). Neither reads a table row or a
clause in a document the model already knows. This tool finds the chunks of
ONE document that match a query (the RAG's own search restricted to that
document, plus a verbatim/word match for numbers and codes the embedding
misses), or a page, or a chunk number, and returns them WITH their
neighbours (the previous and next chunk), joined without the 100-character
overlap: a table split across two chunks is read together. No re-embedding,
no new index: `GET /v1/document` and `POST /v1/search` as they are.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .. import brain, sources
from ..errors import ApiError
from ..untrusted import wrap_untrusted
from ..tool_core import ServerTool, ToolContext, register, report
from .brain_tools import _doc_scopes

NAME = "leggi_documento"
MAX_CHARS = 8000          # text of the document returned per call
NEIGHBOURS = 1            # chunks before and after each match
MAX_MATCHES = 4           # matching chunks expanded per call
# SPEC §163: OCR'd amount columns lose the decimal separator («292307» for
# 2923,07): read raw, the model once wrote 29.230,70. Same rule as extract.py.
OCR_CENTS_NOTE = ("Note: this text looks OCR'd and its amounts may have lost the decimal "
                  "separator — «292307» or «2923 07» next to amounts with cents is 2923.07, "
                  "«24359» is 243.59 (the last two digits are the cents); check that totals add up.")
_BARE = re.compile(r"(?<![\d.,])\d{4,7}(?![\d.,])")
_YEAR = re.compile(r"^(?:19|20)\d\d$")


def ocr_cents_suspect(text: str) -> bool:
    """At least three bare 4-7 digit numbers that are not years: an amount
    column without its decimal separator."""
    return sum(1 for m in _BARE.finditer(text or "") if not _YEAR.match(m.group(0))) >= 3


_WORD = re.compile(r"[0-9a-zà-ÿ]+(?:[.,/'-][0-9a-zà-ÿ]+)*", re.I)


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def lexical_rank(chunks: List[Dict[str, Any]], query: str) -> List[int]:
    """Positions in `chunks` by a plain text match of `query`: the whole
    query verbatim first (spacing and case aside), then by how many of its
    words (numbers and codes included) the chunk contains. Chunks with no
    word of the query are left out."""
    q = _norm(query)
    words = {w.lower() for w in _WORD.findall(query or "") if len(w) >= 2}
    scored: List[Tuple[float, int]] = []
    for i, c in enumerate(chunks):
        t = _norm(str(c.get("text") or ""))
        if not t:
            continue
        hit = sum(1 for w in words if w in t)
        if q and q in t:
            scored.append((1000.0 + hit, i))
        elif hit:
            scored.append((hit / max(1, len(words)), i))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [i for _s, i in scored]


def _windows(centres: List[int], n: int, budget: int, lengths: List[int]) -> List[List[int]]:
    """Ranges of chunk positions around each centre (± NEIGHBOURS), in the
    centres' order of relevance until `budget` characters, then merged and
    sorted by position."""
    keep: List[int] = []
    used = 0
    for c in centres:
        win = [j for j in range(c - NEIGHBOURS, c + NEIGHBOURS + 1) if 0 <= j < n and j not in keep]
        cost = sum(lengths[j] for j in win)
        if keep and used + cost > budget:
            # the match alone, if it still fits
            if c not in keep and used + lengths[c] <= budget:
                keep.append(c)
                used += lengths[c]
            continue
        keep.extend(win)
        used += cost
    keep.sort()
    out: List[List[int]] = []
    for j in keep:
        if out and j == out[-1][-1] + 1:
            out[-1].append(j)
        else:
            out.append([j])
    return out


def _pages(chunks: List[Dict[str, Any]]) -> str:
    a = [c.get("page_start") for c in chunks if isinstance(c.get("page_start"), int)]
    b = [c.get("page_end") or c.get("page_start") for c in chunks if isinstance(c.get("page_start"), int)]
    if not a:
        return ""
    lo, hi = min(a), max(b)
    return f"p. {lo}" if lo == hi else f"p. {lo}-{hi}"


async def _load(ctx: ToolContext, doc_id: str, args: Dict[str, Any]) -> Tuple[Optional[dict], str]:
    """(document, owner) from the first readable scope that has it."""
    source = str(args.get("source") or "").strip() or None
    last: Optional[ApiError] = None
    for u in await _doc_scopes(ctx, args):
        try:
            d = await brain.document(doc_id, u, source)
            if d.get("chunks"):
                return d, u
        except ApiError as e:
            last = e
            if e.status_code == 409:
                raise
    if last is not None and last.status_code not in (404, None):
        raise last
    return None, ""


async def _search_centres(doc: dict, owner: str, query: str) -> List[int]:
    """Chunk indexes of the RAG's hybrid search restricted to this document."""
    did = str(doc.get("doc_id") or "")
    try:
        res = await brain.documents_search_in(query, [owner], MAX_MATCHES,
                                              str(doc.get("source") or ""), [did], timeout=15)
    except ApiError:
        return []
    out = []
    for r in res.get("results") or []:
        if str(r.get("doc_id") or "") == did and isinstance(r.get("chunk_index"), int):
            out.append(r["chunk_index"])
    return out


async def _leggi(ctx: ToolContext, args: Dict[str, Any]) -> str:
    doc_id = str(args.get("doc_id") or "").strip()
    if not doc_id:
        return "doc_id is required (from ask_brain or elenca_documenti)."
    query = str(args.get("query") or "").strip()[:300]
    try:
        page = int(args["page"]) if args.get("page") not in (None, "") else None
        chunk = int(args["chunk"]) if args.get("chunk") not in (None, "") else None
    except (TypeError, ValueError):
        return "'page' and 'chunk' must be numbers."
    try:
        doc, owner = await _load(ctx, doc_id, args)
    except ApiError as e:
        if e.status_code == 409:
            return "This doc_id exists in several sources: call again with source."
        return f"Could not read the document ({e.message})."
    if doc is None:
        return f"No readable document with doc_id {doc_id}: take the doc_id from ask_brain or elenca_documenti."
    chunks = doc.get("chunks") or []
    n = len(chunks)
    pos_of = {int(c.get("index", i)): i for i, c in enumerate(chunks)}
    centres: List[int] = []
    how = ""
    if chunk is not None:
        if chunk in pos_of:
            centres = [pos_of[chunk]]
        elif 0 <= chunk < n:
            centres = [chunk]
        how = f"chunk {chunk}"
    elif page is not None:
        centres = [i for i, c in enumerate(chunks)
                   if isinstance(c.get("page_start"), int)
                   and c["page_start"] <= page <= (c.get("page_end") or c["page_start"])]
        how = f"page {page}"
        if not centres and not any(isinstance(c.get("page_start"), int) for c in chunks):
            how += " (this document has no page numbers: use query or chunk)"
    elif query:
        lex = lexical_rank(chunks, query)
        verbatim = [i for i in lex if _norm(query) in _norm(str(chunks[i].get("text") or ""))]
        sem = [pos_of[x] for x in await _search_centres(doc, owner, query) if x in pos_of]
        for i in verbatim + sem + lex:
            if i not in centres:
                centres.append(i)
        centres = centres[:MAX_MATCHES]
        how = f"matches for «{query}»"
    else:
        centres = list(range(min(n, 3)))
        how = "start of the document"
    if not centres:
        report(source="rag", results=0)
        return (f"«{doc.get('title') or doc_id}» has {n} chunks (0-{n - 1}); nothing found for {how}. "
                "Try other words (as the document writes them, e.g. in its language), or a chunk number.")
    lengths = [len(str(c.get("text") or "")) for c in chunks]
    wins = _windows(centres, n, MAX_CHARS, lengths)
    from ..project_folders import join_chunks   # lazy: project_folders imports tools
    parts = []
    for w in wins:
        sel = [chunks[j] for j in w]
        idx = [int(c.get("index", j)) for c, j in zip(sel, w)]
        pg = _pages(sel)
        head = f"[chunks {idx[0]}-{idx[-1]}{', ' + pg if pg else ''}]" if len(idx) > 1 \
            else f"[chunk {idx[0]}{', ' + pg if pg else ''}]"
        parts.append(head + "\n" + join_chunks([str(c.get("text") or "") for c in sel]))
    body = "\n\n".join(parts)
    report(source="rag", results=sum(len(w) for w in wins))
    title = doc.get("title") or doc_id
    num = None
    if ctx.sources is not None:
        from ..brain_app import source_link
        try:
            link = source_link(str(doc.get("source") or ""), str(doc.get("doc_id") or doc_id))
        except Exception:  # noqa: BLE001 — a link is optional
            link = None
        first = chunks[wins[0][0]]
        num = ctx.sources.add_brain(str(doc.get("doc_id") or doc_id), title, str(doc.get("source") or ""),
                                    owner, link, chunk=first.get("index"), page=first.get("page_start"),
                                    page_end=first.get("page_end"))
    head = (f"{'[' + str(num) + '] ' if num else ''}«{title}» ({doc.get('source') or ''}), {n} chunks "
            f"(0-{n - 1}); showing {how} with the chunks around them. Next/previous: call again with "
            "chunk=<number>.")
    if ocr_cents_suspect(body):
        head += "\n" + OCR_CENTS_NOTE
    out = head + "\n" + (wrap_untrusted(f"ERI Brain (document {title[:60]})", body) or body)
    return out + ("\n" + sources.TOOL_HINT if num else "")


register(ServerTool(
    NAME,
    "Read inside ONE indexed Brain document you already know (doc_id from ask_brain or "
    "elenca_documenti): the passages matching `query` (words as the document writes them, "
    "numbers and codes included), or a `page`, or a `chunk` number, each with the chunk before "
    "and after it, so a table or clause split across chunks is read whole. Fast (about a second): "
    "prefer it to estrai_da_documenti for one document.",
    {"type": "object", "properties": {
        "doc_id": {"type": "string", "description": "the document's doc_id"},
        "query": {"type": "string", "description": "what to find inside the document"},
        "page": {"type": "integer", "description": "a page of the document (when it has pages)"},
        "chunk": {"type": "integer", "description": "a chunk number, to read on from a previous call"},
        "source": {"type": "string", "description": "only if the doc_id exists in several sources"},
        "user_id": {"type": "string", "description": "default: every readable personal scope"}},
     "required": ["doc_id"]},
    _leggi, source="rag", timeout_s=30, max_chars=MAX_CHARS + 1500,
    ability="reading inside a document",
    hint="Memories can be outdated or wrong: a number, date or clause of a document comes from the "
         "document — read it with leggi_documento (doc_id + query, page or chunk); if it contradicts "
         "a memory, the document wins.", idempotency="natural"))
