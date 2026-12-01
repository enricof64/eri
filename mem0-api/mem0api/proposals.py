# SPDX-License-Identifier: AGPL-3.0-only
"""Memory proposals (SPEC: memories from documents): facts a document suggests that wait for a person's «yes».

A SEPARATE table (`memory_proposals`, migration 0021): nothing that reads memories reads it. The distiller writes proposals;
a person lists, confirms or rejects them; only a confirmation creates a memory, through the normal write path, with
`confirmed_at` set (a human act, never backfilled) and `provenance.via = proposal`. A proposal about another person confirms
into that contact's CRM note (never into a memory about the owner). Pending proposals expire after 60 days (marked
`expired`, never admitted by expiry). Registered before `memories`.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import memories as _memories
from . import memory_review as _review
from .identity import _guard_scope, norm_user, require_writable_user
from .models import AddRequest
from .store import get_pg_conn

router = APIRouter()

_COLS = ("id, user_id, fact, category, subject, subject_ref, speech_act, evidence, fact_key, valid_from, confidence, reason, source, "
         "doc_id, title, content_hash, distill_version, classification, status, created_at, expires_at, decided_at, decided_by, memory_id")
_KEYS = [c.strip() for c in _COLS.split(",")]


def fact_hash(fact: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", str(fact or "").casefold()).strip().encode()).hexdigest()[:32]


def _row(r) -> Dict[str, Any]:
    d = dict(zip(_KEYS, r))
    for k in ("id", "created_at", "expires_at", "decided_at"):
        if d.get(k) is not None:
            d[k] = str(d[k]) if k == "id" else d[k].isoformat(timespec="seconds")
    return d


def _expire(cur, uid: str) -> None:
    cur.execute("UPDATE memory_proposals SET status='expired', decided_at=now(), decided_by='system' "
                "WHERE user_id=%s AND status='pending' AND expires_at < now()", (uid,))


class ProposalIn(BaseModel):
    fact: str = Field(min_length=10, max_length=2000)
    category: Optional[str] = Field(default=None, max_length=40)
    subject: str = Field(default="owner", pattern="^(owner|household|third)$")
    subject_ref: Optional[str] = Field(default=None, max_length=120)
    speech_act: Optional[str] = Field(default="asserted", max_length=20)
    evidence: Optional[str] = Field(default=None, max_length=600)
    fact_key: Optional[str] = Field(default=None, max_length=120)
    valid_from: Optional[str] = Field(default=None, max_length=20)
    confidence: Optional[float] = None
    reason: str = Field(min_length=3, max_length=60)


class ProposalBatch(BaseModel):
    user_id: str = Field(default="", max_length=80)
    source: str = Field(default="", max_length=80)
    doc_id: str = Field(default="", max_length=2000)
    title: str = Field(default="", max_length=500)
    content_hash: str = Field(default="", max_length=128)
    distill_version: str = Field(default="", max_length=40)
    classification: Optional[dict] = None
    proposals: List[ProposalIn] = Field(min_length=1, max_length=20)


@router.post("/v1/memory-proposals")
def create(req: ProposalBatch, act=Depends(any_actor)):
    """The distiller's write: a document's proposals. Idempotent per (user, document version, fact)."""
    uid = require_writable_user(req.user_id)
    made = 0
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            for p in req.proposals:
                cur.execute(
                    "INSERT INTO memory_proposals (user_id, fact, category, subject, subject_ref, speech_act, evidence, fact_key, valid_from, "
                    "confidence, reason, source, doc_id, title, content_hash, distill_version, classification, fact_hash) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (user_id, COALESCE(doc_id, ''), COALESCE(content_hash, ''), fact_hash) DO NOTHING",
                    (uid, p.fact, p.category, p.subject, p.subject_ref, p.speech_act, p.evidence, p.fact_key, p.valid_from,
                     p.confidence, p.reason, req.source, req.doc_id or None, req.title, req.content_hash or None, req.distill_version,
                     json.dumps(req.classification) if req.classification else None, fact_hash(p.fact)))
                made += cur.rowcount
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    return {"created": made, "skipped": len(req.proposals) - made}


@router.get("/v1/memory-proposals")
def listing(user_id: str = "", status: str = "pending", doc_id: str = "", limit: int = 100, act=Depends(any_actor)):
    uid = _guard_scope(act, norm_user(user_id))
    if status not in ("pending", "confirmed", "rejected", "expired", "all"):
        raise HTTPException(422, "status")
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            _expire(cur, uid)
            cur.execute(f"SELECT {_COLS} FROM memory_proposals WHERE user_id=%s AND (%s='all' OR status=%s) "
                        "AND (%s='' OR doc_id=%s) ORDER BY created_at DESC LIMIT %s",
                        (uid, status, status, doc_id, doc_id, max(1, min(int(limit), 500))))
            rows = [_row(r) for r in cur.fetchall()]
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    return {"user_id": uid, "results": rows}


# the review budget: a person is shown a few DOCUMENTS a day, not a wall of facts (SPEC: memories from documents, B3)
DAILY_DOCS = int(os.getenv("MEMORY_PROPOSAL_DAILY_DOCS", "5"))


@router.get("/v1/memory-proposals/queue")
def queue(user_id: str = "", all: bool = False, act=Depends(any_actor)):
    """Today's review cards: the pending proposals grouped by document, oldest first, at most DAILY_DOCS documents a day
    (documents already decided today count against the budget; `all=true` lifts it on request, e.g. «show me more»).
    A proposal without a document is its own card."""
    uid = _guard_scope(act, norm_user(user_id))
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            _expire(cur, uid)
            cur.execute("SELECT count(DISTINCT COALESCE(doc_id, id::text)) FROM memory_proposals "
                        "WHERE user_id=%s AND status IN ('confirmed','rejected') AND decided_by <> 'system' "
                        "AND decided_at >= date_trunc('day', now())", (uid,))
            decided = int((cur.fetchone() or [0])[0] or 0)
            cur.execute(f"SELECT {_COLS} FROM memory_proposals WHERE user_id=%s AND status='pending' ORDER BY created_at, id", (uid,))
            rows = [_row(r) for r in cur.fetchall()]
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    groups: Dict[str, Dict[str, Any]] = {}
    for p in rows:
        k = p.get("doc_id") or p["id"]
        g = groups.setdefault(k, {"doc_id": p.get("doc_id"), "title": p.get("title"), "source": p.get("source"),
                                  "classification": p.get("classification"), "created_at": p["created_at"], "proposals": []})
        g["proposals"].append(p)
    docs = list(groups.values())
    remaining = len(docs) if all else max(0, DAILY_DOCS - decided)
    return {"user_id": uid, "budget": {"daily": DAILY_DOCS, "decided_today": decided, "remaining": remaining},
            "pending": {"documents": len(docs), "proposals": len(rows)}, "documents": docs[:remaining]}


@router.get("/v1/memory-proposals/count")
def count(user_id: str = "", act=Depends(any_actor)):
    uid = _guard_scope(act, norm_user(user_id))
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            _expire(cur, uid)
            cur.execute("SELECT status, count(*), count(DISTINCT doc_id) FROM memory_proposals WHERE user_id=%s GROUP BY status", (uid,))
            out = {s: {"proposals": n, "documents": d} for s, n, d in cur.fetchall()}
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    return {"user_id": uid, "counts": out}


def _load(cur, pid: str, act) -> Dict[str, Any]:
    cur.execute(f"SELECT {_COLS} FROM memory_proposals WHERE id::text=%s", (pid,))
    r = cur.fetchone()
    if not r:
        raise HTTPException(404, "proposal not found")
    d = _row(r)
    act.ensure_write(d["user_id"])
    return d


def _promote(p: Dict[str, Any], act) -> Dict[str, Any]:
    """Create the memory (or the contact note) a confirmed proposal stands for."""
    if p["subject"] == "third":
        from . import crm
        name = (p.get("subject_ref") or "").strip()
        if not name:
            raise HTTPException(409, "the proposal names no contact")
        found = asyncio.run(crm.crm_list_contacts(query=name, limit=5, user_id=p["user_id"], act=act)).get("contacts", [])
        if len(found) != 1:
            raise HTTPException(409, f"{len(found)} contacts match this name: add the note by hand")
        asyncio.run(crm.crm_add_note(crm.CrmNote(contact_id=found[0]["id"], body=p["fact"], user_id=p["user_id"]), act=act))
        return {"kind": "contact-note", "contact_id": found[0]["id"]}
    meta = {"source": p.get("source"), "source_doc_id": p.get("doc_id"), "title": p.get("title"), "content_hash": p.get("content_hash"),
            "distilled": True, "distill_version": p.get("distill_version"), "category": (p.get("category") or "personal"),
            "evidence": (p.get("evidence") or "")[:500], "tags": ["distilled", p.get("source") or "document", "from-proposal"]}
    if p.get("fact_key"):
        meta["fact_key"] = p["fact_key"]
    if p.get("valid_from"):
        meta["valid_from"] = p["valid_from"]
    res = _memories.add_memory(AddRequest(messages=[{"role": "user", "content": p["fact"]}], user_id=p["user_id"], metadata=meta, infer=False))
    mid = next((str(e.get("id")) for e in (res or {}).get("results", []) if e.get("id")), "")
    if not mid:
        raise HTTPException(502, "the memory was not created")
    _review.merge_payload(mid, {
        "provenance": {"kind": "document", "doc_id": p.get("doc_id"), "title": p.get("title"), "source": p.get("source"),
                       "via": "proposal", "quote": (p.get("evidence") or "")[:300]},
        "confirmed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "confirmations": 1})
    return {"kind": "memory", "memory_id": mid}


def _decide(cur, pid: str, status: str, act, memory_id: Optional[str] = None) -> None:
    cur.execute("UPDATE memory_proposals SET status=%s, decided_at=now(), decided_by=%s, memory_id=%s WHERE id::text=%s AND status='pending'",
                (status, getattr(act, "user_id", "") or "", memory_id, pid))


@router.post("/v1/memory-proposals/confirm-doc")
def confirm_document(req: Dict[str, Any], act=Depends(any_actor)):
    """«These are all right» for the proposals of ONE document: still an explicit act, one document at a time."""
    uid = _guard_scope(act, norm_user(str(req.get("user_id") or "")))
    act.ensure_write(uid)      # reading a scope is not enough to confirm what goes into it (same rule as the single confirm)
    doc_id = str(req.get("doc_id") or "")
    if not doc_id:
        raise HTTPException(422, "doc_id")
    conn = get_pg_conn()
    done: List[str] = []
    failed = 0
    try:
        with conn, conn.cursor() as cur:
            _expire(cur, uid)
            cur.execute(f"SELECT {_COLS} FROM memory_proposals WHERE user_id=%s AND doc_id=%s AND status='pending' ORDER BY created_at", (uid, doc_id))
            rows = [_row(r) for r in cur.fetchall()]
        for p in rows:
            try:
                out = _promote(p, act)
                with conn, conn.cursor() as cur:
                    _decide(cur, p["id"], "confirmed", act, out.get("memory_id"))
                done.append(p["id"])
            except HTTPException:
                failed += 1
    except HTTPException:
        raise
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    return {"confirmed": len(done), "failed": failed}


@router.post("/v1/memory-proposals/{pid}/confirm")
def confirm(pid: str, act=Depends(any_actor)):
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            p = _load(cur, pid, act)
            _expire(cur, p["user_id"])
        if p["status"] != "pending":
            raise HTTPException(409, f"the proposal is {p['status']}")
        out = _promote(p, act)
        with conn, conn.cursor() as cur:
            _decide(cur, pid, "confirmed", act, out.get("memory_id"))
    except HTTPException:
        raise
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    return {"status": "confirmed", "id": pid, **out}


@router.post("/v1/memory-proposals/{pid}/reject")
def reject(pid: str, act=Depends(any_actor)):
    """«No»: the proposal is closed and, because the unique key stays, the same fact of the same document version never comes back."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            p = _load(cur, pid, act)
            if p["status"] != "pending":
                raise HTTPException(409, f"the proposal is {p['status']}")
            _decide(cur, pid, "rejected", act)
    except HTTPException:
        raise
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    return {"status": "rejected", "id": pid}
