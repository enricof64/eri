# SPDX-License-Identifier: AGPL-3.0-only
"""Summaries and the life of a memory (SPEC: memories from documents, B4).

Two jobs, both read-mostly:

* the weekly hierarchy (`scripts/hierarchy.py`) reads its input and its existing summaries here, with the tag and
  state filters applied IN SQL. It used to read `GET /v1/memories/?limit=3000` and filter in Python: mem0 truncates to
  `top_k` BEFORE the superseded/archived filter, so on a person with ~6,800 rows the page missed the existing
  summaries and `upsert` created a new one every week (162 live copies, ~11 per category). The upsert here replaces.
* «is this still true?»: a fact with no `fact_key` is never replaced by a newer value, so it needs another signal.
  `last_evidence_at` (the newest of: a person's confirmation, a document that restated it, `valid_from`/creation)
  older than a per-category age puts it in a small daily card. Nothing is deleted or re-ranked.

Registered before `memories` (`/v1/memories/hierarchy`, `/stale` are not memory ids).
"""
from __future__ import annotations

import json
import os
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import memories as _memories
from . import memory_review as _review
from . import provenance as prov
from .identity import _guard_memory, _guard_scope, norm_user
from .models import AddRequest
from .store import get_pg_conn, memory

router = APIRouter()

HIER_TAGS = ("l2-scenario", "l3-persona")
# never summarised: the hierarchy itself, digests, trails, retired rows (same list as scripts/hierarchy.py)
SKIP_TAGS = HIER_TAGS + ("digest", "hygiene", "consolidation", "journal-digest", "health-insight", "supersession",
                         "archived-memory", "archived", "superseded", "full-consolidation")
# an unconfirmed fact read from a document in these categories is a proposal's business, never a summary's
SENSITIVE = ("preference", "health", "identity", "relationship")

# days after which a fact with no newer evidence is asked about («is this still true?»)
STALE_DAYS = {"preference": 365, "relationship": 730, "health": 540, "finance": 395, "commitment": 395, "work": 540,
              "personal": 540, "asset": 730}
# dated registers (balances, holdings, assets): after their age nobody is asked, they expire on their own (soft archive,
# `POST /v1/memories/{id}/unarchive` brings one back). Preferences, health and relationships are still asked about.
AUTO_EXPIRE = ("finance", "asset")
STILL_TRUE_DAILY = int(os.getenv("MEMORY_STILL_TRUE_DAILY", "1"))
SNOOZE_DAYS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(s: Any) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ── hierarchy: input and existing summaries ─────────────────────────────────

@router.get("/v1/memories/hierarchy")
def hierarchy(user_id: str = "", act=Depends(any_actor)):
    """The live L2/L3 summaries of a scope, straight from SQL (no page limit): id, level tag, category, updated."""
    uid = _guard_scope(act, norm_user(user_id, project_filtered=True))
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id, payload->'tags', payload->>'category', payload->>'updated_at', payload->>'created_at' "
                        "FROM mem0_memories WHERE payload->>'user_id'=%s AND payload->'tags' ?| %s "
                        "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false) "
                        "ORDER BY COALESCE(payload->>'updated_at', payload->>'created_at') DESC",
                        (uid, list(HIER_TAGS)))
            rows = cur.fetchall()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    out = [{"id": str(i), "level": "l2-scenario" if "l2-scenario" in (t or []) else "l3-persona", "category": c or "",
            "updated_at": u or created} for i, t, c, u, created in rows]
    return {"user_id": uid, "results": out}


@router.get("/v1/memories/summary-input")
def summary_input(user_id: str = "", limit: int = 10000, act=Depends(any_actor)):
    """The memories a summary may be built from: live, not a hierarchy/digest/trail row, not a conflict, and NOT an unconfirmed
    document fact of a sensitive category. Returns the kept ones (text, category, provenance kind, confirmed) and the counts of what was left out."""
    uid = _guard_scope(act, norm_user(user_id, project_filtered=True))
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id, payload FROM mem0_memories WHERE payload->>'user_id'=%s "
                        "AND COALESCE(payload->>'type','memory')='memory' AND NOT COALESCE(payload->'tags' ?| %s, false) "
                        "ORDER BY id LIMIT %s", (uid, list(SKIP_TAGS), max(1, min(int(limit), 20000))))
            rows = cur.fetchall()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    kept, left_out = [], {"unconfirmed_document_sensitive": 0, "conflict": 0, "empty": 0}
    for mid, payload in rows:
        m = prov.attach(_review._row_to_memory(mid, payload))
        p = m["provenance"]
        text = (m.get("memory") or "").strip()
        cat = (m["metadata"].get("category") or "altro")
        if not text:
            left_out["empty"] += 1
        elif p["status"] == "conflict":
            left_out["conflict"] += 1
        elif p["kind"] == "document" and p["status"] != "confirmed" and cat in SENSITIVE:
            left_out["unconfirmed_document_sensitive"] += 1
        else:
            kept.append({"id": str(mid), "memory": text, "category": cat, "kind": p["kind"], "confirmed": p["status"] == "confirmed"})
    return {"user_id": uid, "results": kept, "left_out": left_out}


class SummaryIn(BaseModel):
    user_id: str = Field(default="", max_length=80)
    level: str = Field(pattern="^(l2|l3)$")
    category: Optional[str] = Field(default=None, max_length=60)
    text: str = Field(min_length=10, max_length=60000)
    derived_from: Dict[str, Any] = Field(default_factory=dict)      # {total, by_kind, confirmed, source_ids (<=50), weakest}
    cleanup: bool = False          # also retire the older copies of the same summary (soft, `superseded`)
    dry_run: bool = False


def _find(cur, uid: str, tag: str, category: str) -> List[str]:
    cur.execute("SELECT id FROM mem0_memories WHERE payload->>'user_id'=%s AND payload->'tags' ? %s "
                "AND COALESCE(payload->>'category','')=%s "
                "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false) "
                "ORDER BY COALESCE(payload->>'updated_at', payload->>'created_at') DESC, id", (uid, tag, category))
    return [str(r[0]) for r in cur.fetchall()]


@router.post("/v1/memories/hierarchy")
def upsert_summary(req: SummaryIn, act=Depends(any_actor)):
    """Replace the summary of (scope, level, category) instead of adding a copy: the newest existing one is rewritten in place
    with the provenance of what it was built from; with `cleanup` the older copies are retired softly. `dry_run` only returns the plan."""
    uid = _guard_scope(act, norm_user(req.user_id, project_filtered=True))
    act.ensure_write(uid)
    tag = "l2-scenario" if req.level == "l2" else "l3-persona"
    cat = (req.category or "") if req.level == "l2" else ""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            ids = _find(cur, uid, tag, cat)
        plan = {"action": "update" if ids else "create", "id": ids[0] if ids else None, "copies": len(ids), "retire": max(0, len(ids) - 1) if req.cleanup else 0}
        if req.dry_run:
            return {**plan, "dry_run": True}
        derived = {k: v for k, v in req.derived_from.items() if k in ("total", "by_kind", "confirmed", "source_ids", "weakest", "left_out")}
        if isinstance(derived.get("source_ids"), list):
            derived["source_ids"] = [str(x) for x in derived["source_ids"][:50]]
        provenance = {"kind": "scenario", "via": "hierarchy", "derived_from": derived}
        stamp = _now().isoformat(timespec="seconds")
        if ids:
            memory.update(ids[0], data=req.text)
            _review.merge_payload(ids[0], {"provenance": provenance, "last_regenerated_at": stamp})
            mid = ids[0]
        else:
            res = _memories.add_memory(AddRequest(
                messages=[{"role": "user", "content": req.text}], user_id=uid, infer=False, tags=[tag],
                category=req.category if req.level == "l2" else None,
                metadata={"source_ui": "hierarchy-cron", "provenance": provenance, "last_regenerated_at": stamp}))
            mid = next((str(e.get("id")) for e in (res or {}).get("results", []) if e.get("id")), "")
        retired = 0
        if req.cleanup and len(ids) > 1 and mid:
            with conn, conn.cursor() as cur:
                for old in ids[1:]:
                    cur.execute("UPDATE mem0_memories SET payload = payload || %s::jsonb "
                                "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || '[\"superseded\"]'::jsonb) "
                                "WHERE id=%s AND NOT COALESCE(payload->'tags' ?| array['superseded'], false)",
                                (json.dumps({"superseded_by": mid, "superseded_at": stamp[:10], "outdated_at": stamp}), old))
                    retired += cur.rowcount
        return {**plan, "id": mid, "retired": retired}
    except HTTPException:
        raise
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()


# ── «is this still true?» ───────────────────────────────────────────────────

def last_evidence(payload: Dict[str, Any]) -> Optional[datetime]:
    """The newest sign that a fact is still true: a person's confirmation, a document that restated it, its own date."""
    cands = [_parse(payload.get(k)) for k in ("confirmed_at", "last_evidence_at", "valid_from", "created_at")]
    cands = [c for c in cands if c]
    return max(cands) if cands else None


def is_stale(payload: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    now = now or _now()
    if payload.get("fact_key"):
        return False                      # a newer value replaces it: another mechanism
    limit = STALE_DAYS.get(str(payload.get("category") or "").lower())
    le = last_evidence(payload)
    if not limit or not le:
        return False
    snooze = _parse(payload.get("still_true_snoozed_until"))
    if snooze and snooze > now:
        return False
    return (now - le) > timedelta(days=limit)


@router.get("/v1/memories/stale")
def stale(user_id: str = "", all: bool = False, act=Depends(any_actor)):
    """The «is this still true?» cards: live facts with no `fact_key` and no evidence newer than the age of their category,
    oldest first, at most MEMORY_STILL_TRUE_DAILY a day (answers given today count; `all=true` lifts it). Scenario rows never."""
    uid = _guard_scope(act, norm_user(user_id, project_filtered=True))
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM mem0_memories WHERE payload->>'user_id'=%s AND payload->>'still_true_at' >= %s",
                        (uid, _now().date().isoformat()))
            answered = int((cur.fetchone() or [0])[0] or 0)
            cur.execute("SELECT id, payload FROM mem0_memories WHERE payload->>'user_id'=%s "
                        "AND COALESCE(payload->>'type','memory')='memory' AND NOT COALESCE(payload->'tags' ?| %s, false) "
                        "AND payload->>'fact_key' IS NULL AND payload->>'category' = ANY(%s) "
                        "ORDER BY id LIMIT 20000", (uid, list(SKIP_TAGS), list(STALE_DAYS)))
            rows = cur.fetchall()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()
    now = _now()
    cards = []
    for mid, payload in rows:
        payload = payload if isinstance(payload, dict) else json.loads(payload or "{}")
        if not is_stale(payload, now):
            continue
        m = prov.attach(_review._row_to_memory(mid, payload))
        if m["provenance"]["kind"] in ("scenario", "unknown", "derived"):
            continue
        if str(payload.get("category") or "").lower() in AUTO_EXPIRE:
            continue                      # these expire by themselves (POST /v1/memories/stale/auto-expire), no card
        le = last_evidence(payload)
        cards.append({"id": str(mid), "memory": m["memory"], "category": payload.get("category"), "kind": m["provenance"]["kind"],
                      "title": m["provenance"].get("title"), "last_evidence_at": le.date().isoformat() if le else None})
    cards.sort(key=lambda c: c["last_evidence_at"] or "")
    remaining = len(cards) if all else max(0, STILL_TRUE_DAILY - answered)
    return {"user_id": uid, "budget": {"daily": STILL_TRUE_DAILY, "answered_today": answered, "remaining": remaining},
            "pending": len(cards), "results": cards[:remaining]}


@router.post("/v1/memories/stale/auto-expire")
def auto_expire(user_id: str = "", dry_run: bool = True, act=Depends(any_actor)):
    """Soft-archives the stale facts of the dated-register categories (`AUTO_EXPIRE`) that no one confirmed: same test as the
    cards (`is_stale`: no `fact_key`, no newer evidence than the category's age), never a summary. Dry run by default (counts only).
    Stamps `archived_at` and `archived_reason=expired_unconfirmed`; undo: `POST /v1/memories/{id}/unarchive`."""
    uid = _guard_scope(act, norm_user(user_id, project_filtered=True))
    if not dry_run:
        act.ensure_write(uid)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id, payload FROM mem0_memories WHERE payload->>'user_id'=%s "
                        "AND COALESCE(payload->>'type','memory')='memory' AND NOT COALESCE(payload->'tags' ?| %s, false) "
                        "AND payload->>'fact_key' IS NULL AND payload->>'category' = ANY(%s) AND payload->>'confirmed_at' IS NULL "
                        "ORDER BY id LIMIT 20000", (uid, list(SKIP_TAGS), list(AUTO_EXPIRE)))
            rows = cur.fetchall()
        now = _now()
        ids, by_cat = [], {}
        for mid, payload in rows:
            payload = payload if isinstance(payload, dict) else json.loads(payload or "{}")
            if is_stale(payload, now):
                ids.append(str(mid))
                c = str(payload.get("category") or "").lower()
                by_cat[c] = by_cat.get(c, 0) + 1
        out = {"user_id": uid, "dry_run": dry_run, "expired": len(ids), "by_category": by_cat}
        if dry_run or not ids:
            return out
        stamp = json.dumps({"archived_at": now.isoformat(timespec="seconds"), "archived_reason": "expired_unconfirmed"})
        with conn, conn.cursor() as cur:
            n = 0
            for i in ids:
                cur.execute("UPDATE mem0_memories SET payload = payload || %s::jsonb "
                            "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || '[\"archived\"]'::jsonb) "
                            "WHERE id::text=%s AND NOT COALESCE(payload->'tags' ?| array['archived'], false)", (stamp, i))
                n += cur.rowcount
        return {**out, "archived": n}
    except HTTPException:
        raise
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    finally:
        conn.close()


class StillTrue(BaseModel):
    answer: str = Field(pattern="^(yes|no|later)$")


@router.post("/v1/memories/{memory_id}/still-true")
def still_true(memory_id: str, req: StillTrue, act=Depends(any_actor)):
    """The answer to the card. yes: a person's confirmation (`confirmed_at` and `last_evidence_at` = now). no: retired like «Vecchio»
    (soft, never deleted). later: asked again in 30 days. Every answer counts against today's budget."""
    m = memory.get(memory_id)
    if not m:
        raise HTTPException(404, "memory not found")
    _guard_memory(act, m, write=True)
    meta = m.get("metadata") or {}
    stamp = _now().isoformat(timespec="seconds")
    patch: Dict[str, Any] = {"still_true_at": stamp}
    if req.answer == "yes":
        patch.update({"confirmed_at": stamp, "last_evidence_at": stamp, "confirmations": int(meta.get("confirmations") or 0) + 1})
    elif req.answer == "later":
        patch["still_true_snoozed_until"] = (_now() + timedelta(days=SNOOZE_DAYS)).isoformat(timespec="seconds")
    try:
        if req.answer == "no":
            conn = get_pg_conn()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("UPDATE mem0_memories SET payload = payload || %s::jsonb "
                                "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || '[\"superseded\"]'::jsonb) "
                                "WHERE id=%s AND NOT COALESCE(payload->'tags' ?| array['superseded'], false)",
                                (json.dumps({**patch, "outdated_at": stamp, "conflicts": []}), memory_id))
            finally:
                conn.close()
        else:
            _review.merge_payload(memory_id, patch)
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    return {"status": {"yes": "confirmed", "no": "outdated", "later": "snoozed"}[req.answer], "id": memory_id}
