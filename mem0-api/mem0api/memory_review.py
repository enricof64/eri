# SPDX-License-Identifier: AGPL-3.0-only
"""Memory review (SPEC §166): «Da rivedere», «Cosa so di te su X», Conferma /
«usa il documento», and the on-access conflict check /v1/ask calls.

Registered BEFORE `memories` so `/v1/memories/review` is not read as a
memory id by `GET /v1/memories/{memory_id}`.
"""

from __future__ import annotations

import asyncio
import json
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import conflicts as cf
from . import provenance as prov
from .config import RAG_API, _REST_H
from .identity import _clamp_users, _guard_memory, _project_visible, merge_scopes, norm_user
from .store import get_pg_conn, memory

router = APIRouter()

_SCARTA = {"superseded", "archived", "supersession", "full-consolidation"}
_PAYLOAD_SKIP = {"data", "hash", "text_lemmatized", "created_at", "updated_at", "user_id"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def merge_payload(memory_id: str, patch: Dict[str, Any]) -> None:
    """Shallow-merge `patch` into the memory's payload (no re-embedding)."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE mem0_memories SET payload = payload || %s::jsonb WHERE id = %s",
                        (json.dumps(patch, ensure_ascii=False), memory_id))
    finally:
        conn.close()


def persist_conflicts(memory_id: str, new: List[Dict[str, Any]]) -> None:
    """Add conflicts to a memory (deduplicated, at most a few)."""
    m = memory.get(memory_id) or {}
    meta = m.get("metadata") or {}
    merged = cf.merge(meta.get("conflicts") or [], new)
    if merged != (meta.get("conflicts") or []):
        merge_payload(memory_id, {"conflicts": merged})


def on_access(mem_items: List[Dict[str, Any]], doc_items: List[Dict[str, Any]]) -> int:
    """The /v1/ask check: the memories and documents of ONE retrieval, compared.
    `mem_items` are ask items carrying `provenance`; updated in place. Returns
    how many new conflicts were found. Never raises."""
    if not cf.ENABLED or not mem_items or not doc_items:
        return 0
    try:
        mems = [{"id": it.get("id"), "text": it.get("text") or "",
                 "conflicts_dismissed": (it.get("provenance") or {}).get("conflicts_dismissed") or []}
                for it in mem_items]
        docs = [{"doc_id": (it.get("meta") or {}).get("doc_id") or it.get("id"),
                 "title": (it.get("meta") or {}).get("title"), "source": (it.get("meta") or {}).get("source"),
                 "page": (it.get("meta") or {}).get("page"), "chunk": (it.get("meta") or {}).get("chunk_index"),
                 "text": it.get("text") or "", "user_id": it.get("user_id")} for it in doc_items]
        found, unsure = cf.check(mems, docs)
        cf.STATS["deterministic"] += len(found)
        by_mem: Dict[str, List[Dict[str, Any]]] = {}
        for c in found:
            by_mem.setdefault(str(c["memory_id"]), []).append(cf.stored(c, "numbers"))
        for it in mem_items:
            new = by_mem.get(str(it.get("id")))
            if not new:
                continue
            p = it.setdefault("provenance", {})
            p["conflicts"] = cf.merge(p.get("conflicts") or [], new)
            p["status"], p["needs_review"] = "conflict", True
            p["label"] = prov.label(p)
        loop = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            pass
        for mid, new in by_mem.items():
            if loop is not None:
                loop.run_in_executor(None, _safe_persist, mid, new)
            else:
                _safe_persist(mid, new)
        cf.enqueue(unsure, _safe_persist)
        return len(found)
    except Exception:
        print("memory conflict check failed:\n" + traceback.format_exc())
        return 0


def _safe_persist(mid: str, new: List[Dict[str, Any]]) -> None:
    try:
        persist_conflicts(mid, new)
    except Exception:
        print(traceback.format_exc())


def _row_to_memory(mid: Any, payload: Dict[str, Any]) -> Dict[str, Any]:
    payload = payload if isinstance(payload, dict) else json.loads(payload or "{}")
    return {"id": str(mid), "memory": payload.get("data") or "", "user_id": payload.get("user_id"),
            "metadata": {k: v for k, v in payload.items() if k not in _PAYLOAD_SKIP},
            "created_at": payload.get("created_at"), "updated_at": payload.get("updated_at")}


# ── «Da rivedere» ────────────────────────────────────────────────────────────

_REVIEW_SQL = (
    "SELECT id, payload FROM mem0_memories "
    "WHERE payload->>'user_id' = %s AND COALESCE(payload->>'type', 'memory') = 'memory' "
    "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false) "
    "AND (jsonb_array_length(COALESCE(payload->'conflicts', '[]'::jsonb)) > 0 "
    "  OR (payload->>'confirmed_at' IS NULL AND ("
    "        payload->'provenance'->>'kind' = 'conversation' "
    "     OR COALESCE(payload->'tags' ?| array['fine-conversazione', 'assist-chat', 'hermes-chat'], false) "
    "     OR payload->'provenance'->>'via' = ANY(%s) "
    "     OR payload->>'source_ui' = ANY(%s)))) "
    "ORDER BY payload->>'updated_at' DESC NULLS LAST LIMIT %s")


@router.get("/v1/memories/review")
def review(user_id: str = "", limit: int = 100):
    """Memories to look at: conflicts with a document first, then facts from a
    chat (the assistant's or an unknown speaker's) nobody has confirmed."""
    uid = norm_user(user_id, project_filtered=True)
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(_REVIEW_SQL, (uid, list(prov.REVIEW_VIA), sorted(prov._CHAT_UI), max(1, min(int(limit), 500))))
                rows = cur.fetchall()
        finally:
            conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    out = []
    for mid, payload in rows:
        m = prov.attach(_row_to_memory(mid, payload))
        if m["provenance"]["needs_review"]:
            out.append(m)
    out = _project_visible(out)
    out.sort(key=lambda m: (0 if m["provenance"]["conflicts"] else 1))
    return {"user_id": uid, "results": out,
            "counts": {"conflicts": sum(1 for m in out if m["provenance"]["conflicts"]),
                       "unconfirmed": sum(1 for m in out if not m["provenance"]["conflicts"])}}


# ── «Cosa so di te su X» ────────────────────────────────────────────────────

class AboutRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    user_id: str = Field(default="", max_length=80)
    limit: int = Field(default=20, ge=1, le=50)
    check: bool = True          # compare with the documents on the same topic


@router.post("/v1/memories/about")
async def about(req: AboutRequest):
    """What the Brain remembers about a topic, each fact with its provenance;
    with `check`, the documents on the same topic are searched and numbers
    that disagree are flagged (and stored). On demand only."""
    uid = norm_user(req.user_id, project_filtered=True)
    res = await asyncio.to_thread(memory.search, req.query, filters={"user_id": uid}, limit=req.limit * 2)
    mems = [m for m in _project_visible(res.get("results", []))
            if not (_SCARTA & set((m.get("metadata") or {}).get("tags") or []))
            and (m.get("metadata") or {}).get("type") in (None, "", "memory")]
    for m in mems:
        prov.attach(m)
    docs: List[Dict[str, Any]] = []
    if req.check and mems:
        try:
            async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
                r = await c.post(f"{RAG_API}/v1/search", json={
                    "query": req.query, "user_ids": _clamp_users(merge_scopes(uid)), "limit": 8})
                r.raise_for_status()
                hits = r.json().get("results", [])
        except Exception:
            print("memories/about: document search failed:\n" + traceback.format_exc())
            hits = []
        for h in hits:
            page = h.get("page") if isinstance(h.get("page"), int) and not isinstance(h.get("page"), bool) else None
            docs.append({"layer": "document", "id": str(h.get("doc_id") or ""), "user_id": h.get("user_id"),
                         "text": h.get("text") or "",
                         "meta": {"doc_id": h.get("doc_id"), "title": h.get("title"), "source": h.get("source"),
                                  "page": page, "chunk_index": h.get("chunk_index")}})
        items = [{"id": m.get("id"), "text": m.get("memory") or "", "provenance": m["provenance"]}
                 for m in mems[:req.limit]]
        on_access(items, docs)
    for m in mems:
        m["score_weighted"] = round((m.get("score") or 0) * prov.weight(m["provenance"]), 6)
    mems.sort(key=lambda m: -m["score_weighted"])
    return {"user_id": uid, "query": req.query, "results": mems[:req.limit],
            "documents": [{"doc_id": d["meta"]["doc_id"], "title": d["meta"]["title"], "source": d["meta"]["source"],
                           "page": d["meta"]["page"], "user_id": d["user_id"]} for d in docs]}


# ── actions ─────────────────────────────────────────────────────────────────

def _owned(memory_id: str, act) -> Dict[str, Any]:
    m = memory.get(memory_id)
    if not m:
        raise HTTPException(404, "memory not found")
    _guard_memory(act, m, write=True)
    return m


@router.post("/v1/memories/{memory_id}/confirm")
def confirm(memory_id: str, act=Depends(any_actor)):
    """«Conferma»: the person says the fact is right. Its open conflicts are
    dismissed (those documents are not raised again for it)."""
    m = _owned(memory_id, act)
    meta = m.get("metadata") or {}
    dismissed = sorted({str(x) for x in (meta.get("conflicts_dismissed") or [])}
                       | {str(c.get("doc_id")) for c in (meta.get("conflicts") or []) if c.get("doc_id")})
    patch = {"confirmed_at": _now(), "confirmations": int(meta.get("confirmations") or 0) + 1,
             "conflicts": [], "conflicts_dismissed": dismissed}
    try:
        merge_payload(memory_id, patch)
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    meta.update(patch)
    return {"status": "confirmed", "id": memory_id, "provenance": prov.of({**m, "metadata": meta})}


@router.post("/v1/memories/{memory_id}/outdated")
def outdated(memory_id: str, act=Depends(any_actor)):
    """«Vecchio» (SPEC §220): it was true once. The memory is retired, never
    deleted: it leaves search and «Da rivedere», and stays in the database with
    the date (same soft-retire as a superseded value)."""
    _owned(memory_id, act)
    try:
        # the tag is APPENDED in SQL (the way a supersession does): the tags the
        # memory already has (`onboarding`, `imported`…) stay, whatever `memory.get` returns
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE mem0_memories SET payload = payload || %s::jsonb "
                    "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || %s::jsonb) "
                    "WHERE id = %s AND NOT COALESCE(payload->'tags' ?| array['superseded'], false)",
                    (json.dumps({"outdated_at": _now(), "conflicts": []}), json.dumps(["superseded"]), memory_id))
        finally:
            conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    return {"status": "outdated", "id": memory_id}


class ArchiveRequest(BaseModel):
    reason: str = Field(default="decay", max_length=120)


@router.post("/v1/memories/{memory_id}/archive")
def archive(memory_id: str, req: Optional[ArchiveRequest] = None, act=Depends(any_actor)):
    """Soft archive (the monthly hygiene decay pass): the memory leaves search,
    `ask` and «Da rivedere» exactly like a superseded one, but the row, its text
    and its embedding stay. Stamps `archived_at` + `archived_reason` (a short
    code, never memory text). Idempotent. Undo: POST .../unarchive."""
    _owned(memory_id, act)
    reason = (req.reason if req else "decay").strip()[:120] or "decay"
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE mem0_memories SET payload = payload || %s::jsonb "
                    "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || %s::jsonb) "
                    "WHERE id = %s AND NOT COALESCE(payload->'tags' ?| array['archived'], false)",
                    (json.dumps({"archived_at": _now(), "archived_reason": reason}),
                     json.dumps(["archived"]), memory_id))
        finally:
            conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    return {"status": "archived", "id": memory_id}


@router.post("/v1/memories/{memory_id}/unarchive")
def unarchive(memory_id: str, act=Depends(any_actor)):
    """Undo an archive: the `archived` tag and its stamps go, `unarchived_at`
    stays so the decay pass never re-archives what a person restored."""
    _owned(memory_id, act)
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE mem0_memories SET payload = "
                    "(payload || %s::jsonb) - 'archived_at' - 'archived_reason' "
                    "|| jsonb_build_object('tags', COALESCE(("
                    "     SELECT jsonb_agg(t) FROM jsonb_array_elements(COALESCE(payload->'tags','[]'::jsonb)) t "
                    "     WHERE t <> '\"archived\"'::jsonb), '[]'::jsonb)) "
                    "WHERE id = %s",
                    (json.dumps({"unarchived_at": _now()}), memory_id))
        finally:
            conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    return {"status": "unarchived", "id": memory_id}


@router.get("/v1/memories/archived")
def archived_list(user_id: str = "", limit: int = 100):
    """The archived memories of a scope (to find what to unarchive)."""
    uid = norm_user(user_id, project_filtered=True)
    try:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT id, payload FROM mem0_memories "
                    "WHERE payload->>'user_id' = %s AND COALESCE(payload->>'type', 'memory') = 'memory' "
                    "AND COALESCE(payload->'tags' ?| array['archived'], false) "
                    "ORDER BY payload->>'archived_at' DESC NULLS LAST LIMIT %s",
                    (uid, max(1, min(int(limit), 500))))
                rows = cur.fetchall()
        finally:
            conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    return {"user_id": uid, "results": _project_visible([_row_to_memory(i, p) for i, p in rows])}


class UseDocumentRequest(BaseModel):
    doc_id: Optional[str] = Field(default=None, max_length=2000)   # default: the first conflict


@router.post("/v1/memories/{memory_id}/use-document")
def use_document(memory_id: str, req: UseDocumentRequest, act=Depends(any_actor)):
    """«Usa il documento»: the memory takes the document's value in place of
    its own; from now on it is a fact quoted from that document."""
    m = _owned(memory_id, act)
    meta = m.get("metadata") or {}
    open_ = [c for c in (meta.get("conflicts") or []) if isinstance(c, dict)]
    pick = next((c for c in open_ if not req.doc_id or str(c.get("doc_id")) == req.doc_id), None)
    if pick is None:
        raise HTTPException(404, "no conflict with that document")
    text = cf.replace_value(m.get("memory") or "", pick)
    if text is None:
        raise HTTPException(409, "the memory no longer holds that value: edit it instead")
    old_prov = prov.of(m)
    try:
        memory.update(memory_id, data=text)
        merge_payload(memory_id, {
            "provenance": {"kind": "document", "doc_id": pick.get("doc_id"), "title": pick.get("title"),
                           "source": pick.get("source"), "page": pick.get("page"), "via": "use-document",
                           "replaced": {"value": pick.get("memory_value"), "kind": old_prov.get("kind")}},
            "confirmed_at": _now(), "confirmations": int(meta.get("confirmations") or 0) + 1,
            "conflicts": [c for c in open_ if c is not pick],
            "valid_from": datetime.now(timezone.utc).date().isoformat()})
    except HTTPException:
        raise
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    return {"status": "updated", "id": memory_id, "memory": text}


def mark_corrected(memory_id: str, old: Dict[str, Any]) -> None:
    """«Correggi» from the review UI: the person wrote the text, so it is now
    stated by them and confirmed; open conflicts are moot."""
    meta = old.get("metadata") or {}
    merge_payload(memory_id, {
        "provenance": {"kind": "stated", "via": "correction",
                       "corrected_from": prov.of(old).get("kind")},
        "confirmed_at": _now(), "confirmations": int(meta.get("confirmations") or 0) + 1,
        "conflicts": []})
