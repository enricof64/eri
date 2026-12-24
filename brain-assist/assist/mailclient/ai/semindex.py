# SPDX-License-Identifier: MPL-2.0
"""The opt-in semantic index of a mailbox (M6): meaning-based search over the person's own mail, local embeddings only.

Two switches, both off by default: the operator's `MAIL_AI_SEMANTIC` and the mailbox's own `semantic_index` setting. What is indexed is the
subject, the sender's name and the snippet the mail store already keeps, one vector per message, sealed in the AI vault exactly like the
other mail-derived values (AES-256-GCM, key from the mail store's key file: without it nothing is kept). The embedding model must be LOCAL
(`MAIL_AI_EMBED_MODEL`, default the local bge-m3 alias): a cloud alias is refused, whatever the mailbox allows. A query is embedded the
same way and matched by cosine against that mailbox's vectors only: it answers message ids and scores, never text.

Indexing is incremental (after a sync, new mail only, a few messages at a time, a high-water mark) and never part of a failing sync.
`forget` drops the vectors; switching the setting off does it too. Logs carry counts only.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import math
import os
import struct
from typing import Any, Dict, List, Optional

from ... import http
from ...config import settings
from ...errors import ApiError
from . import core, vault

log = logging.getLogger("brain-assist.mailclient.ai")

KIND = "semvec"
MAX_PER_SYNC = 10
MAX_INDEXED = 1000                              # per mailbox: the newest messages (the vault lists at most 1000 rows)
TTL_S = 365 * 86400


def enabled() -> bool:
    return os.getenv("MAIL_AI_SEMANTIC", "").strip().lower() in ("1", "true", "yes", "on")


def model() -> str:
    return (os.getenv("MAIL_AI_EMBED_MODEL") or "jarvis-embed").strip()


def on(uid: str, box: Any) -> bool:
    pr = vault.prefs(uid, box.id)
    return enabled() and bool(pr["semantic_index"]) and bool(pr["enabled"])


def _pack(v: List[float]) -> str:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return base64.b64encode(struct.pack(f"<{len(v)}e", *[x / n for x in v])).decode()


def _unpack(s: str) -> List[float]:
    raw = base64.b64decode(s)
    return list(struct.unpack(f"<{len(raw) // 2}e", raw))


async def embed(texts: List[str]) -> List[List[float]]:
    """Vectors from the LOCAL embedding model, or ApiError. A cloud alias never gets mail text."""
    m = model()
    core.gate(m, {"ai_cloud": False})
    s = settings()
    try:
        r = await http.client().post(f"{s.litellm_base}/embeddings", json={"model": m, "input": texts},
                                     headers={"Authorization": f"Bearer {s.litellm_key}"} if s.litellm_key else {}, timeout=30)
        r.raise_for_status()
        data = sorted(r.json().get("data") or [], key=lambda d: d.get("index", 0))
        vecs = [d.get("embedding") for d in data]
        if len(vecs) != len(texts) or not all(isinstance(v, list) and v for v in vecs):
            raise ValueError("count")
        return vecs
    except Exception as e:  # noqa: BLE001
        log.info("mail ai semantic: embeddings unavailable (%s)", type(e).__name__)
        raise ApiError(503, "mail.ai_unavailable", "ERI cannot answer right now: try again in a moment") from None


def _text_of(it: Dict[str, Any]) -> str:
    f = it.get("from") or {}
    return core.clean(f"{it.get('subject', '')}\n{f.get('name', '')}\n{it.get('snippet', '')}", 1200)


async def index_items(uid: str, box: Any, items: List[Dict[str, Any]], *, embedder: Any = None) -> int:
    """Embed and keep `items` (stored messages). Returns how many were kept."""
    if not on(uid, box) or not vault.available():
        return 0
    items = [i for i in items if i.get("id") and _text_of(i).strip()][:MAX_PER_SYNC]
    if not items:
        return 0
    vecs = await (embedder or embed)([_text_of(i) for i in items])
    n = 0
    for it, v in zip(items, vecs):
        if vault.put(uid, box.id, KIND, str(it["id"]), {"v": _pack(v), "m": model()}, ttl_s=TTL_S):
            n += 1
    return n


async def scan_new(box: Any, st: Any, *, embedder: Any = None) -> int:
    """After a sync: index mail that arrived since the last pass (a high-water row mark). The first call only sets the mark: the backlog is
    indexed on request (`backfill`). Never raises."""
    uid = box.user
    try:
        if not on(uid, box):
            return 0
        mark = st.get_state("sem_row")
        if not mark:
            top = st.meta.execute("SELECT COALESCE(MAX(row), 0) FROM message").fetchone()[0]
            st.set_state(sem_row=str(top))
            return 0
        rows = await asyncio.to_thread(lambda: [dict(r) for r in st.meta.execute(
            "SELECT row, mid FROM message WHERE row > ? ORDER BY row LIMIT ?", (int(mark), MAX_PER_SYNC))])
        if not rows:
            return 0
        got = await asyncio.to_thread(lambda: [(r["row"], st.get(r["mid"])) for r in rows])
        n = await index_items(uid, box, [m for _, m in got if m], embedder=embedder)
        await asyncio.to_thread(st.set_state, sem_row=str(max(r for r, _ in got)))
        return n
    except Exception as e:  # noqa: BLE001 - a sync never fails because of the index
        log.info("mail ai semantic: index skipped (%s)", type(e).__name__)
        return 0


async def backfill(uid: str, box: Any, st: Any, *, limit: int = 50, embedder: Any = None) -> Dict[str, Any]:
    """The person asks to index the newest mail that has no vector yet (`limit` per call, at most 100)."""
    if not on(uid, box):
        raise ApiError(409, "mail.semantic_off", "the semantic index is not switched on for this mailbox")
    if st is None:
        raise ApiError(409, "mail.needs_store", "the index reads ERI's own copy of this mailbox: switch the copy mode on first")
    have = {k for k, _, _ in vault.items(uid, box.id, KIND, MAX_INDEXED)}
    limit = max(1, min(100, int(limit)))
    rows = await asyncio.to_thread(lambda: [dict(r) for r in st.meta.execute("SELECT mid FROM message ORDER BY row DESC LIMIT ?", (MAX_INDEXED,))])
    todo = [r["mid"] for r in rows if r["mid"] not in have][:limit]
    done = 0
    for i in range(0, len(todo), MAX_PER_SYNC):
        got = await asyncio.to_thread(lambda ch=todo[i:i + MAX_PER_SYNC]: [st.get(m) for m in ch])
        done += await index_items(uid, box, [m for m in got if m], embedder=embedder)
    return {"indexed": done, "total": len(have) + done, "remaining_estimate": max(0, len(rows) - len(have) - done)}


async def search(uid: str, box: Any, text: str, limit: int = 20, *, embedder: Any = None) -> Dict[str, Any]:
    if not on(uid, box):
        raise ApiError(409, "mail.semantic_off", "the semantic index is not switched on for this mailbox")
    text = core.clean(text, 300)
    if not text:
        raise ApiError(422, "mail.query", "write what you are looking for")
    rows = vault.items(uid, box.id, KIND, MAX_INDEXED)
    if not rows:
        return {"hits": [], "indexed": 0}
    q = (await (embedder or embed)([text]))[0]
    qn = math.sqrt(sum(x * x for x in q)) or 1.0
    q = [x / qn for x in q]
    scored = []
    for mid, _, v in rows:
        if not isinstance(v, dict) or v.get("m") != model():
            continue                                                     # a vector of another model is not comparable
        vec = _unpack(v["v"])
        if len(vec) == len(q):
            scored.append((sum(a * b for a, b in zip(q, vec)), mid))
    scored.sort(reverse=True)
    return {"hits": [{"message_id": m, "score": round(float(s), 4)} for s, m in scored[:max(1, min(50, int(limit)))]], "indexed": len(rows)}


def forget(uid: str, box: Any) -> int:
    return vault.drop(uid, box.id, KIND)


def status(uid: str, box: Any) -> Dict[str, Any]:
    return {"enabled": enabled(), "on": on(uid, box), "indexed": vault.count(uid, box.id, KIND) if vault.available() else 0, "local_model": True}


class Index:
    """The `semantic.SemanticIndex` hook: available when any mailbox of the person opted in. The search itself is async and lives behind the
    mail AI route (the synchronous hook cannot embed a query), so `search` answers nothing here."""

    def available(self, person: str) -> bool:
        return enabled() and vault.available()

    def search(self, person: str, text: str, limit: int):
        return []
