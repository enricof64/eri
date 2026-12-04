# SPDX-License-Identifier: AGPL-3.0-only
"""Fact classes in use and the explicit way to retire a fact (SPEC §287).

  GET  /v1/memories/fact-key-policies?user_id=      live rows per policy and class, and the keys the registry does not know
  POST /v1/memories/fact-key-retire?user_id=        «this is over» (account closed, car sold): soft archive of one bucket

Counts and hashed labels only: a class outside the registry is shown as `other_<hash>` and a discriminator never appears.
The retire route is the only way to remove a `per_entity` or `explicit_only` value without a newer value of the same
entity: absence from a document is never closure. It reuses the soft archive of `memory_review` (`archived` tag,
`archived_reason`), so `POST /v1/memories/{id}/unarchive` undoes it. Dry-run by default.
"""
from __future__ import annotations

import json
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from brain_core.auth.deps import require_scope as require_scope_dep
from brain_core.facts import classes as C
from brain_core.facts import lineage as L
from brain_core.facts import policy as P
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .safelog import safe_trace
from .identity import norm_user, require_writable_user
from .store import get_pg_conn

router = APIRouter()


@router.get("/v1/memories/fact-key-policies")
def fact_key_policies(user_id: str = "", act=Depends(require_scope_dep())):
    """Live rows with a fact_key of one person: per policy, per class, and the UNKNOWN keys (the registry must grow)."""
    uid = norm_user(user_id, project_filtered=False)
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                        "AND COALESCE(payload->>'type', 'memory') = 'memory' AND COALESCE(payload->>'fact_key', '') <> '' "
                        "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)", (uid,))
            rows = [(i, p if isinstance(p, dict) else {}) for i, p in cur.fetchall()]
        conn.close()
    except Exception:
        print(safe_trace())
        raise HTTPException(500, "internal server error")
    by_policy: Dict[str, int] = {}
    by_class: Dict[str, Dict[str, int]] = {}
    unresolved: Dict[str, int] = {}
    unknown: Dict[str, int] = {}
    for _, p in rows:
        r = P.resolve_payload(p)
        lab = C.class_label(p.get("fact_key") or "")
        by_policy[r.policy] = by_policy.get(r.policy, 0) + 1
        d = by_class.setdefault(r.policy, {})
        d[lab] = d.get(lab, 0) + 1
        if r.policy == C.UNKNOWN:
            unknown[lab] = unknown.get(lab, 0) + 1
        elif r.bucket is None:
            unresolved[lab] = unresolved.get(lab, 0) + 1
    return {"user_id": uid, "mode": L.mode(), "live_with_fact_key": len(rows), "by_policy": dict(sorted(by_policy.items())),
            "by_policy_and_class": {k: dict(sorted(v.items())) for k, v in sorted(by_class.items())},
            "unknown_keys": {"distinct": len(unknown), "rows": sum(unknown.values()), "by_label": dict(sorted(unknown.items()))},
            "unresolved_known_class": {"rows": sum(unresolved.values()), "by_label": dict(sorted(unresolved.items()))}}


class RetireRequest(BaseModel):
    fact_key: str = Field(min_length=1, max_length=64)          # class, or class:period / class:name
    identifier: Optional[str] = Field(default=None, max_length=64)   # IBAN, plate, mandate id: hashed here, never stored or echoed
    reason: str = Field(default="explicit_closure", max_length=60)
    dry_run: bool = True


@router.post("/v1/memories/fact-key-retire")
def fact_key_retire(req: RetireRequest, user_id: str = "", act=Depends(require_scope_dep())):
    """Archive every live value of ONE bucket because the person said it is over. The bucket must be fully identified:
    a per_entity class needs the entity (`identifier` for an IBAN/plate/mandate, `class:name` otherwise), a per_period
    class needs the period. Returns ids and counts, never text."""
    if not (user_id or "").strip():
        raise HTTPException(422, "user_id is required: one person per call", headers={"X-Error-Code": "history.user_required"})
    uid = norm_user(user_id) if req.dry_run else require_writable_user(user_id)
    k = P.normalize_key(req.fact_key)
    base, _, disc = k.partition(":")
    c = C.lookup(base)
    if c is None:
        raise HTTPException(422, "unknown fact class: nothing to retire by class", headers={"X-Error-Code": "fact_key.unknown_class"})
    if c.policy in (C.PER_ENTITY, C.EXPLICIT_ONLY, C.PER_PERIOD):
        e = _entity(c, disc, req.identifier)
        if e is None:
            raise HTTPException(422, "this class needs the entity or the period to be identified",
                                headers={"X-Error-Code": "fact_key.entity_required"})
        bucket = (c.name, e)
    else:
        bucket = (c.name, "stated") if c.split_by_document else (c.name,)
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                        "AND payload->>'fact_key' = ANY(%s) AND COALESCE(payload->>'type', 'memory') = 'memory' "
                        "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)",
                        (uid, list(dict.fromkeys(P.variants(c.name) + [k] + ([f"{c.name}:{bucket[1]}"] if len(bucket) > 1 else [])))))
            hit = []
            for i, p in cur.fetchall():
                p = p if isinstance(p, dict) else {}
                r = P.resolve_payload(p)
                if r.cls == c.name and r.bucket == bucket:
                    hit.append(i)
            out: Dict[str, Any] = {"dry_run": req.dry_run, "user_id": uid, "class": c.name, "policy": c.policy, "matched": len(hit),
                                   "ids": hit[:50]}
            if req.dry_run:
                out["note"] = "nothing written; rerun with dry_run=false to archive them (undo: POST /v1/memories/{id}/unarchive)"
                return out
            stamp = json.dumps({"archived_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "archived_reason": ("explicit:" + (req.reason or "explicit_closure"))[:120]})
            n = 0
            for i in hit:
                cur.execute(
                    "UPDATE mem0_memories SET payload = payload || %s::jsonb "
                    "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || %s::jsonb) "
                    "WHERE id::text = %s AND payload->>'user_id' = %s AND NOT COALESCE(payload->'tags' ?| array['archived'], false)",
                    (stamp, json.dumps(["archived"]), i, uid))
                n += 1
            out["archived"] = n
        conn.close()
        return out
    except HTTPException:
        raise
    except Exception:
        print(safe_trace())
        raise HTTPException(500, "internal server error")


def _entity(c: C.FactClass, disc: str, identifier: Optional[str]) -> Optional[str]:
    """The entity of the bucket from what the caller said. Secret identifiers are hashed here and go no further."""
    if c.policy == C.PER_PERIOD:
        return P._period(disc)
    if c.disc in ("iban", "id"):
        if P._HASHED.match(disc or ""):
            return disc
        raw = identifier or ""
        ident = P._alnum(raw)
        if c.disc == "iban":
            return P.entity_hash(c.name, ident) if P._iban_ok(ident) else None
        return P.entity_hash(c.name, ident) if len(ident) >= P.MIN_ID_LEN else None
    return P.plain_entity(c, disc)
