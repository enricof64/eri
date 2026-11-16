"""What the `lineage` fact_key rule would have left alive, and a soft way to put it back (SPEC: fact-key lineage guard).

  POST /v1/memories/fact-key-restore?user_id=&dry_run=true   counts per bucket / class / day (never text)

Dry-run by default and ONE person per call. Applying removes the `superseded` tag from the rows in bucket
`restore_candidate` with a compare-and-set on the pointer, and KEEPS the trail (`superseded_by` / `superseded_at` stay,
`restored_at` and `restored_from` are added). Nothing is deleted or rewritten. A row's text is only compared inside this
process (equality and a hash of its digits); it is never returned, logged or counted by content. Class names are shown
only when they are in the ingest prompt vocabulary; any other key is an `other_<hash>`.
"""
from __future__ import annotations

import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from brain_core.auth.deps import require_scope as require_scope_dep
from brain_core.facts import lineage as L
from fastapi import APIRouter, Depends, HTTPException

from .identity import norm_user, require_writable_user
from .store import get_pg_conn

router = APIRouter()
SAMPLE = 20


def _tags(p: Dict[str, Any]) -> set:
    return {t for t in (p.get("tags") or []) if isinstance(t, str)}


def plan(losers: List[tuple], survivors: Dict[str, tuple], uid: str, classes=None) -> List[Dict[str, Any]]:
    """Pure. losers: (id, payload); survivors: id -> (user_id, payload)."""
    out = []
    for rid, p in losers:
        fk = (p.get("fact_key") or "").strip().lower()
        s = survivors.get(str(p.get("superseded_by")))
        sp = s[1] if s else None
        b = L.restore_bucket(p.get("data") or "", (sp.get("data") or "") if sp else None,
                             L.lineage_of(p.get("source"), p.get("source_doc_id")),
                             L.lineage_of(sp.get("source"), sp.get("source_doc_id")) if sp else None,
                             fk, same_person=bool(s) and s[0] == uid, classes=classes,
                             surv_fact_key=(sp.get("fact_key") or "") if sp else None)
        out.append({"id": rid, "bucket": b, "class": L.class_label(fk), "day": str(p.get("superseded_at") or "")[:10],
                    "chained": bool(sp and "superseded" in _tags(sp)), "pointer": p.get("superseded_by")})
    return out


@router.post("/v1/memories/fact-key-restore")
def fact_key_restore(user_id: str = "", dry_run: bool = True, max_apply: int = 200, since: str = "", until: str = "",
                     act=Depends(require_scope_dep())):
    if not (user_id or "").strip():
        raise HTTPException(422, "user_id is required: one person per call", headers={"X-Error-Code": "history.user_required"})
    uid = norm_user(user_id) if dry_run else require_writable_user(user_id)
    if not dry_run and L.mode() != L.MODE_LINEAGE:
        # restored rows would be retired again by the next write or sweep with the same key
        raise HTTPException(409, "set FACT_KEY_SUPERSEDE_MODE=lineage on the server before applying a restore",
                            headers={"X-Error-Code": "fact_key.restore_needs_lineage_mode"})
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                        "AND COALESCE(payload->>'type', 'memory') = 'memory' AND payload->'tags' ? 'superseded' "
                        "AND COALESCE(payload->>'fact_key', '') <> '' AND NOT payload ? 'outdated_at'", (uid,))
            losers = [(i, p) for i, p in cur.fetchall()
                      if (not since or str(p.get("superseded_at") or "") >= since)
                      and (not until or str(p.get("superseded_at") or "") <= until)]
            ptrs = sorted({str(p.get("superseded_by")) for _, p in losers if p.get("superseded_by")})
            surv: Dict[str, tuple] = {}
            if ptrs:
                cur.execute("SELECT id::text, payload->>'user_id', payload FROM mem0_memories WHERE id::text = ANY(%s)", (ptrs,))
                surv = {i: (u, p) for i, u, p in cur.fetchall()}
        conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    items = plan(losers, surv, uid)
    by_bucket: Dict[str, int] = {}
    by_day: Dict[str, Dict[str, int]] = {}
    for it in items:
        by_bucket[it["bucket"]] = by_bucket.get(it["bucket"], 0) + 1
        if it["bucket"] == "restore_candidate":
            by_day[it["day"] or "unknown"] = by_day.get(it["day"] or "unknown", {})
            by_day[it["day"] or "unknown"]["n"] = by_day[it["day"] or "unknown"].get("n", 0) + 1
    cands = [it for it in items if it["bucket"] == "restore_candidate"]
    out: Dict[str, Any] = {
        "dry_run": dry_run, "user_id": uid, "mode": L.mode(), "superseded_with_key": len(items),
        "by_bucket": dict(sorted(by_bucket.items())), "by_bucket_and_class": L.summarize(items),
        "restore_candidates_by_day": {d: v["n"] for d, v in sorted(by_day.items())},
        "restore_candidates_chained": sum(1 for c in cands if c["chained"]),
        "sample_ids": [c["id"] for c in cands[:SAMPLE]],
    }
    if dry_run:
        out["note"] = "nothing written; rerun with dry_run=false to put restore_candidate rows back alive (soft, trail kept)"
        return out
    todo = cands[:max(0, min(int(max_apply), 2000))]
    stamp = datetime.now(timezone.utc).date().isoformat()
    applied = 0
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            for c in todo:
                cur.execute(
                    "UPDATE mem0_memories SET payload = payload || jsonb_build_object("
                    "'tags', COALESCE(payload->'tags', '[]'::jsonb) - 'superseded', 'restored_at', %s::text, "
                    "'restored_from', payload->>'superseded_by') "
                    "WHERE id::text = %s AND payload->>'user_id' = %s AND payload->'tags' ? 'superseded' "
                    "AND payload->>'superseded_by' = %s",
                    (stamp, c["id"], uid, c["pointer"]))
                applied += max(cur.rowcount, 0) if isinstance(cur.rowcount, int) else 1
        conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    out.update(applied=applied, remaining=len(cands) - len(todo))
    return out
