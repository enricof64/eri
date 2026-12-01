# SPDX-License-Identifier: AGPL-3.0-only
"""Fact-key reassignment and the supersession sweep (/v1/memories/fact-key, /v1/memories/supersede-sweep)."""

import re
from brain_core.auth.deps import require_scope as require_scope_dep
from brain_core.facts import lineage as _lineage
from brain_core.facts import policy as _policy
from brain_core.facts import vincitore as _vincitore
from fastapi import APIRouter, Depends, HTTPException
from typing import Optional
from .store import get_pg_conn
from .identity import require_known_user, require_writable_user
from .models import RiassegnaRequest
from .memories import _log_supersession, _person_ids, _supersede_by_fact_key

router = APIRouter()

@router.post("/v1/memories/fact-key")
def riassegna_fact_key(req: RiassegnaRequest, user_id: str,
                       act = Depends(require_scope_dep())):
    """Moves memories under different fact keys, to separate them.

    It is the missing half of disambiguation. Supersession answers
    «these are the same fact, keep one»; here we answer «these are not
    the same fact», which as of 2026-08-01 concerns five groups out of ten:
    `bank_iban` covered three distinct accounts (QONTO business, payments to a
    supplier, the co-ownership account) and `payment_day_of_month` two different
    payments. Collapsing them would have deleted true information.

    Metadata only: the text does not change, so the embedding is not touched. And the
    retirement mark is removed, because a memory separated under its own key
    is again the only live value of its class — leaving it
    `superseded` would make it invisible to search, which is the opposite of
    what is wanted by separating it.
    """
    # `user_id` is a query parameter and not a body field because it is
    # what require_scope_dep decides authorization on: without it, the route
    # answered 422 «parametro user_id mancante» and could not be called at all.
    # But above all it binds the UPDATE to the owner: without that constraint
    # an id was enough to reassign anyone else's memory.
    utente = require_writable_user(user_id)
    slug = re.compile(r"[a-z0-9][a-z0-9._:-]{0,63}")
    for a in req.assegnazioni:
        if not slug.fullmatch(a.fact_key):
            raise HTTPException(422, f"fact_key '{a.fact_key}': lowercase slug (letters/digits/._:-)",
                                headers={"X-Error-Code": "fact_key.invalid"})
    fatte = []
    conn = get_pg_conn()
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            for a in req.assegnazioni:
                cur.execute(
                    "UPDATE mem0_memories SET payload = "
                    "  (payload || jsonb_build_object('fact_key', %s::text)) "
                    "  - 'superseded_by' - 'superseded_at' "
                    "  || jsonb_build_object('tags', COALESCE(("
                    "       SELECT jsonb_agg(t) FROM jsonb_array_elements(COALESCE(payload->'tags','[]'::jsonb)) t "
                    "       WHERE t <> '\"superseded\"'::jsonb), '[]'::jsonb)) "
                    "WHERE id::text = %s AND payload->>'user_id' = %s RETURNING id",
                    (a.fact_key, a.id, utente))
                riga = cur.fetchone()
                if not riga:
                    raise HTTPException(404, f"memory {a.id} not found for user {utente}",
                                        headers={"X-Error-Code": "memory.not_found_for_user"})
                fatte.append({"id": a.id, "fact_key": a.fact_key})
    finally:
        conn.close()
    return {"riassegnate": len(fatte), "dettaglio": fatte}

@router.post("/v1/memories/supersede-sweep")
def supersede_sweep(user_id: Optional[str] = None, dry_run: bool = True,
                    fact_key: Optional[str] = None, act = Depends(require_scope_dep())):
    """Collapses single-value facts that have more than one live value.

    WHY it is needed: `_supersede_by_fact_key` is invoked ONLY on write.
    Facts that received their fact_key from a backfill never went
    through a write, so they were never collapsed: more live values can
    remain for the same key (for example several contradictory salaries).
    It is exactly the problem fact_key was meant to
    close, still open because the pass was missing.

    WHY `dry_run=True` by default, and this is the important part: the winning rule
    is the maximum `valid_from`, right for payslips that arrive
    out of order and **wrong** when `valid_from` is the date of the fact instead
    of the date of the document. That is how a birth date with day and month
    swapped (2000-02-01 instead of 2000-01-02) can beat many correct
    memories. On badly extracted numeric values the same happens: between two
    amounts of different orders of magnitude the one with the latest date wins, not
    the one that is right.

    So we look first. The pass says what it would keep and what it would retire, and
    it is applied only after a person has read the list.
    """
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            q = ("SELECT payload->>'user_id', payload->>'fact_key', count(*) "
                 "FROM mem0_memories "
                 "WHERE payload ? 'fact_key' AND payload->>'fact_key' <> '' "
                 "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false) ")
            args: list = []
            if user_id:
                q += "AND payload->>'user_id' = %s "
                args.append(require_known_user(user_id) if dry_run
                            else require_writable_user(user_id))
            if fact_key:
                q += "AND payload->>'fact_key' = %s "; args.append(fact_key)
            q += "GROUP BY 1,2 HAVING count(*) > 1 ORDER BY 3 DESC"
            cur.execute(q, args)
            gruppi = cur.fetchall()

            esito = []
            for uid, fk, n in gruppi:
                if _lineage.mode() == _lineage.MODE_POLICY:
                    # policy mode: retire only within the same bucket of a class that competes (SPEC §287)
                    cur.execute("SELECT id, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                                "AND payload->>'fact_key' = ANY(%s) "
                                "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)",
                                (uid, _policy.variants(fk)))
                    its = [(str(i), pl if isinstance(pl, dict) else {}) for i, pl in cur.fetchall()]
                    pl_ = _policy.plan(its, _person_ids(its))
                    if not pl_.retire:
                        continue
                    pay = dict(its)
                    esito.append({
                        "user_id": uid, "fact_key": fk, "vivi": n, "policy": sorted({r[2] for r in pl_.retire}),
                        "regola": sorted({r[3] for r in pl_.retire}),
                        "ritirerebbe": [{"id": r[0], "testo": (pay[r[0]].get("data") or "")[:300],
                                         "valid_from": pay[r[0]].get("valid_from"), "sopravvive": r[1]} for r in pl_.retire],
                    })
                    continue
                # The id is for whoever wants to SEPARATE instead of collapse: it is what
                # is passed to /v1/memories/fact-key. Without it, the interface
                # could only say yes to supersession, i.e. offer
                # only one of the two possible answers.
                cur.execute(
                    "SELECT id, payload->>'data', payload->>'valid_from', payload->>'created_at' "
                    "FROM mem0_memories "
                    "WHERE payload->>'user_id' = %s AND payload->>'fact_key' = %s "
                    "AND NOT COALESCE(payload->'tags' ?| array['superseded','archived'], false)",
                    (uid, fk))
                righe = cur.fetchall()
                righe.sort(key=lambda r: ((r[2] or ""), (r[3] or "")))
                keep, regola = _vincitore(righe)
                def _voce(r):
                    return {"id": str(r[0]), "testo": (r[1] or "")[:300], "valid_from": r[2]}
                esito.append({
                    "user_id": uid, "fact_key": fk, "vivi": n,
                    "regola": regola,
                    "terrebbe": _voce(keep),
                    "ritirerebbe": [_voce(r) for r in righe if r[0] != keep[0]],
                })
    finally:
        conn.close()

    if dry_run:
        return {"dry_run": True, "gruppi": len(esito), "dettaglio": esito,
                "nota": "nessuna modifica applicata — rilancia con dry_run=false"}

    applicati = []
    for g in esito:
        righe = _supersede_by_fact_key(g["user_id"], g["fact_key"], sweep=True)
        if righe:
            _log_supersession(g["user_id"], righe)
            applicati.append({"user_id": g["user_id"], "fact_key": g["fact_key"],
                              "ritirate": len(righe)})
    return {"dry_run": False, "gruppi": len(applicati), "applicati": applicati}
