# SPDX-License-Identifier: MPL-2.0
"""Beliefs (SPEC 807 M4): list, confirm into a fact, reject with a tombstone. Off unless BRAIN_BELIEFS_ENABLED.

A belief is a memory with `kind: belief` (see `brain_core.facts.beliefs`). It is written by the reflect step of the
nightly insights job, never by this module. Here a person decides: «confirm» creates an ordinary, confirmed fact
(the existing provenance rules apply) and archives the belief; «reject» archives it with a tombstone tag so the
same key is not generated again.
"""

import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List

from brain_core.auth.deps import require_actor as any_actor
from brain_core.facts import beliefs as _b
from fastapi import APIRouter, Depends, HTTPException

from .safelog import safe_trace
from . import memories as _memories
from . import memory_review as _review
from .identity import _guard_memory, _guard_scope, clamp_in_request, merge_scopes, norm_user
from .models import AddRequest
from .store import get_pg_conn, memory

router = APIRouter()


def _belief_or_404(memory_id: str, act) -> Dict[str, Any]:
    m = memory.get(memory_id)
    if not m:
        raise HTTPException(404, "belief not found")
    _guard_memory(act, m, write=True)
    meta = m.get("metadata") or {}
    if meta.get("kind") != _b.KIND:
        raise HTTPException(404, "belief not found")
    return m


def _retire(memory_id: str, m: Dict[str, Any], *tags: str) -> None:
    have = list((m.get("metadata") or {}).get("tags") or [])
    _review.merge_payload(memory_id, {"tags": list(dict.fromkeys(have + ["archived", *tags]))})


@router.get("/v1/beliefs")
def list_beliefs(user_id: str = "", state: str = "live", act=Depends(any_actor)):
    """`state=live` (default): beliefs whose evidence still exists. `state=rejected`: the tombstones (keys only),
    which the reflect step reads so it never proposes them again."""
    if not _b.enabled():
        return {"status": "disabled", "items": []}
    user = _guard_scope(act, norm_user(user_id))
    rejected = state == "rejected"
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = ANY(%s) "
                        "AND payload->>'kind' = 'belief' AND " + ("" if rejected else "NOT ")
                        + "COALESCE(payload->'tags' ? 'belief-rejected', false) "
                        + ("" if rejected else "AND NOT COALESCE(payload->'tags' ?| array['archived','superseded'], false) ")
                        + "ORDER BY id LIMIT 500", (clamp_in_request(merge_scopes(user)),))
            rows = cur.fetchall()
            items: List[Dict[str, Any]] = []
            for mid, p in rows:
                ev = [str(e) for e in (p.get("evidence_ids") or [])]
                items.append({"id": mid, "belief_key": p.get("belief_key"), "text": p.get("data") or p.get("text") or "",
                              "confidence": p.get("confidence"), "evidence_ids": ev, "user_id": p.get("user_id")})
            if not rejected and items:
                allev = sorted({e for i in items for e in i["evidence_ids"]})
                cur.execute("SELECT id::text FROM mem0_memories WHERE id::text = ANY(%s)", (allev,))
                live = {r[0] for r in cur.fetchall()}
                # no evidence, no belief: resolved at read time too, as insights do
                items = [i for i in items if set(i["evidence_ids"]) & live]
                for i in items:
                    i["label"] = _b.label({"evidence_ids": i["evidence_ids"]})
    except HTTPException:
        raise
    except Exception:
        print(safe_trace())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    return {"status": "ok", "items": items}


@router.post("/v1/beliefs/{memory_id}/confirm")
def confirm_belief(memory_id: str, act=Depends(any_actor)):
    """The person says it is true: it becomes an ordinary fact, stated and confirmed by them."""
    m = _belief_or_404(memory_id, act)
    uid = (m.get("user_id") or (m.get("metadata") or {}).get("user_id") or "").strip().lower()
    text = (m.get("memory") or "").strip()
    meta = {"source": "belief-confirmed", "category": "personal", "tags": ["from-belief"]}
    res = _memories.add_memory(AddRequest(messages=[{"role": "user", "content": text}], user_id=uid,
                                          metadata=meta, infer=False))
    new_id = next((str(e.get("id")) for e in (res or {}).get("results", []) if e.get("id")), "")
    if not new_id:
        raise HTTPException(502, "the fact was not created")
    _review.merge_payload(new_id, {"confirmed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                   "confirmations": 1})
    _retire(memory_id, m, "belief-confirmed")
    return {"status": "confirmed", "id": memory_id, "memory_id": new_id}


@router.post("/v1/beliefs/{memory_id}/reject")
def reject_belief(memory_id: str, act=Depends(any_actor)):
    """«No»: archived, and the tombstone keeps the same key from being generated again."""
    m = _belief_or_404(memory_id, act)
    _retire(memory_id, m, _b.TOMBSTONE_TAG)
    return {"status": "rejected", "id": memory_id}
