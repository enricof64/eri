# SPDX-License-Identifier: AGPL-3.0-only
"""History of a single-valued fact, and the housekeeping of its supersession links (SPEC §256).

Read-only, derived, never authoritative: every date says WHERE it comes from, a value that the brain recorded is
not claimed to have been true, and nothing here deletes or ranks.

  GET  /v1/memories/history?user_id=&fact_key=     all values of a `fact_key` of one person, oldest first
  GET  /v1/memories/{id}/history                   the chain a memory belongs to (predecessors and successors)
  GET  /v1/memories/supersession-report            counts per day and person (no text), with the daily alarm
  POST /v1/memories/flatten-chains                 re-point `superseded_by` at the live terminal (dry-run by default)

Registered BEFORE `memories` (`/v1/memories/history` is not a memory id), after `memory_review`.
Per-person isolation: every query is bound to ONE user_id that passed `norm_user`; a link to another person's row,
or to a row that no longer exists, is never followed (it is reported).
"""
from __future__ import annotations

import os
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from brain_core.auth.deps import require_actor as any_actor
from brain_core.auth.deps import require_scope as require_scope_dep
from brain_core.facts import classes as _cls
from brain_core.facts import policy as _pol
from fastapi import APIRouter, Depends, HTTPException

from . import provenance as _prov
from .identity import _actor, _guard_memory, norm_user, require_writable_user
from .memory_review import _row_to_memory
from .store import get_pg_conn, memory

router = APIRouter()

MAX_ENTRIES = 200
MAX_HOPS = 40
DAILY_ALARM = int(os.getenv("SUPERSESSION_DAILY_ALARM", "400") or 0)
NOTE = ("Derived from what the brain RECORDED: dates are labelled with their source and say when a value was written "
        "or retired, not when it was true. Values differ in wording as often as in substance.")


def _tags(p: Dict[str, Any]) -> set:
    return {str(t) for t in (p.get("tags") or []) if isinstance(t, str)}


def _day(s: Any) -> str:
    return str(s or "")[:10]


def _direct(p: Dict[str, Any]) -> Optional[str]:
    """The immediate successor: `superseded_via` survives a chain flattening, `superseded_by` is then the terminal.
    Only a row in the superseded state has one: a row put back alive (fact-key reassignment) keeps stale pointers."""
    if "superseded" not in _tags(p):
        return None
    v = p.get("superseded_via") or p.get("superseded_by")
    return str(v) if v else None


def _state(p: Dict[str, Any]) -> str:
    t = _tags(p)
    return "superseded" if "superseded" in t else ("archived" if "archived" in t else "live")


def _path(p: Dict[str, Any], succ: Optional[Dict[str, Any]]) -> Optional[str]:
    """How a value was retired, inferred from the row's own fields (trail text is never parsed)."""
    if _state(p) != "superseded":
        return None
    if p.get("outdated_at"):
        return "outdated-by-person"
    if p.get("fact_key") and succ is not None and succ.get("fact_key") == p.get("fact_key"):
        return "fact_key"
    return "consolidation-or-other"


def _entry(mid: str, p: Dict[str, Any]) -> Dict[str, Any]:
    vf = p.get("valid_from")
    created = _day(p.get("created_at"))
    src = "payload" if vf else "created_at"
    vf = _day(vf) if vf else created
    # an ingestion stamp (valid_from == the day the row was created, on a distilled row) is not the date of the fact
    reliable = not (p.get("distilled") and vf == created)
    prov = _prov.of(_row_to_memory(mid, p))
    return {
        "id": str(mid), "text": p.get("data") or "", "state": _state(p), "fact_key": p.get("fact_key"),
        "valid_from": vf or None, "valid_from_source": src, "valid_from_reliable": reliable,
        "valid_to": None, "valid_to_source": None,
        "recorded_at": created or None,
        "superseded_at": p.get("superseded_at"), "superseded_by": _direct(p),
        "superseded_by_terminal": p.get("superseded_by") if p.get("superseded_via") else None,
        "superseded_path": None, "same_text_as_previous": False,
        "provenance": {k: prov.get(k) for k in ("kind", "inferred", "confidence", "confirmed_at", "status")
                       if prov.get(k) is not None},
    }


def build_entries(rows: List[Tuple[str, Dict[str, Any]]], by_value: bool = False) -> List[Dict[str, Any]]:
    """Entries sorted oldest first, with the derived `valid_to` and the equal-text flag.

    `by_value` (the fact_key view): a value ends when the NEXT value in date order starts. The pointer cannot say it:
    a late-arriving old value is retired by the current winner, not by the value that followed it in time, and its
    interval would overlap the one in between. The chain view (`by_value=False`) follows the pointers."""
    payloads = {str(i): p for i, p in rows}
    out = [_entry(i, p) for i, p in payloads.items()]
    out.sort(key=lambda e: (e["valid_from"] or "", e["recorded_at"] or "", e["id"]))
    by_id = {e["id"]: e for e in out}
    for e in out:
        e["policy"] = _pol.resolve_payload(payloads[e["id"]]).policy
        e["class"] = _cls.class_label(e["fact_key"]) if e["fact_key"] else None
    ordered_live = [e for e in out if e["state"] != "archived"]
    # a value ends when the next value OF THE SAME BUCKET starts (SPEC §287): a single class has one value at a time, so its
    # intervals do not overlap; an account, a period or an entity of a per_period/per_entity class has its own timeline.
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    for e in ordered_live:
        r = _pol.resolve_payload(payloads[e["id"]])
        groups.setdefault(r.bucket if r.bucket is not None else ("",), []).append(e)
    nxt_by_date = {}
    for g in groups.values():
        nxt_by_date.update({a["id"]: b for a, b in zip(g, g[1:])})
    for e in out:
        p = payloads[e["id"]]
        succ = nxt_by_date.get(e["id"]) if by_value else by_id.get(e["superseded_by"] or "")
        e["superseded_path"] = _path(p, payloads.get(e["superseded_by"] or ""))
        if e["state"] == "live":
            continue
        if (succ is not None and succ["valid_from_reliable"] and e["valid_from_reliable"]
                and succ["valid_from"] and succ["valid_from"] > (e["valid_from"] or "")):
            e["valid_to"], e["valid_to_source"] = succ["valid_from"], "successor_valid_from"
        elif e["state"] == "superseded" and e["superseded_at"]:
            e["valid_to"], e["valid_to_source"] = e["superseded_at"], "superseded_at"
        elif e["state"] == "archived" and p.get("archived_at"):
            e["valid_to"], e["valid_to_source"] = _day(p["archived_at"]), "archived_at"
    for a, b in zip(out, out[1:]):
        b["same_text_as_previous"] = " ".join((a["text"] or "").lower().split()) == " ".join((b["text"] or "").lower().split())
    return out


def _fetch(sql: str, args: tuple) -> List[Tuple[str, Dict[str, Any]]]:
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return [(str(r[0]), r[1] if isinstance(r[1], dict) else {}) for r in cur.fetchall()]
    finally:
        conn.close()


@router.get("/v1/memories/history")
def fact_history(user_id: str = "", fact_key: str = ""):
    uid = norm_user(user_id, project_filtered=False)
    fk = (fact_key or "").strip().lower()
    if not fk:
        raise HTTPException(422, "fact_key is required", headers={"X-Error-Code": "history.fact_key_required"})
    try:
        rows = _fetch("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                      "AND payload->>'fact_key' = %s AND COALESCE(payload->>'type', 'memory') = 'memory' "
                      "ORDER BY payload->>'valid_from' LIMIT %s", (uid, fk, MAX_ENTRIES + 1))
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    truncated = len(rows) > MAX_ENTRIES
    return {"user_id": uid, "fact_key": fk, "entries": build_entries(rows[:MAX_ENTRIES], by_value=True),
            "truncated": truncated, "note": NOTE}


@router.get("/v1/memories/{memory_id}/history")
def memory_history(memory_id: str, act=Depends(any_actor)):
    m = memory.get(memory_id)
    if not m:
        raise HTTPException(404, "memory not found")
    _guard_memory(act, m)
    uid = str(m.get("user_id") or (m.get("metadata") or {}).get("user_id") or "").strip().lower()
    if not uid:
        raise HTTPException(404, "memory not found")
    seen: Dict[str, Dict[str, Any]] = {}
    expanded: set = set()                      # ids whose neighbours were already queried
    frontier = {str(memory_id)}
    truncated = False
    try:
        for _ in range(MAX_HOPS):
            want = sorted(frontier - expanded)
            if not want:
                break
            expanded.update(want)
            frontier = set()
            for i, p in _fetch("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                               "AND id::text = ANY(%s)", (uid, want)):
                seen[i] = p
                nxt = _direct(p)
                if nxt:
                    frontier.add(nxt)                           # successor (same person only: the query is bound to uid)
            for i, p in _fetch("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s "
                               "AND payload->'tags' ? 'superseded' "
                               "AND (payload->>'superseded_by' = ANY(%s) OR payload->>'superseded_via' = ANY(%s))",
                               (uid, want, want)):
                if _direct(p) in want:                           # a row that really points here (not a stale pointer)
                    seen.setdefault(i, p)
                    frontier.add(i)                              # predecessors, and theirs on the next round
            if len(seen) > MAX_ENTRIES:
                truncated = True
                break
        else:
            truncated = bool(frontier - expanded)
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    if str(memory_id) not in seen:
        raise HTTPException(404, "memory not found")
    ordered = list(seen.items())[:MAX_ENTRIES]
    return {"user_id": uid, "root_id": str(memory_id), "entries": build_entries(ordered),
            "truncated": truncated, "note": NOTE}


# ── report (counts only) ────────────────────────────────────────────────────────

@router.get("/v1/memories/supersession-report")
def supersession_report(user_id: str = "", days: int = 30, threshold: Optional[int] = None):
    """Supersessions per day and person, ALL paths, from `superseded_at` (counts, never text)."""
    days = max(1, min(int(days), 3650))
    thr = DAILY_ALARM if threshold is None else max(0, int(threshold))
    act = _actor()
    where, args = "", []
    if user_id or not act.unrestricted:
        where, args = "AND payload->>'user_id' = %s ", [norm_user(user_id)]
    since_day = (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute(
                "SELECT payload->>'superseded_at', payload->>'user_id', "
                "count(*), count(*) FILTER (WHERE payload ? 'fact_key'), "
                "count(*) FILTER (WHERE payload ? 'outdated_at') "
                "FROM mem0_memories WHERE payload->'tags' ? 'superseded' "
                "AND payload->>'superseded_at' >= %s " + where +
                "GROUP BY 1, 2 ORDER BY 1, 2", (since_day, *args))
            rows = cur.fetchall()
        conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    per_day: Dict[str, Dict[str, Any]] = {}
    for d, u, n, nk, no in rows:
        e = per_day.setdefault(d or "unknown", {"date": d, "total": 0, "with_fact_key": 0, "outdated_by_person": 0, "by_user": {}})
        e["total"] += n
        e["with_fact_key"] += nk
        e["outdated_by_person"] += no
        e["by_user"][u or "?"] = e["by_user"].get(u or "?", 0) + n
    over = [d for d, e in sorted(per_day.items()) if thr and e["total"] > thr]
    return {"since": since_day, "days": days, "daily": [per_day[d] for d in sorted(per_day)],
            "total": sum(e["total"] for e in per_day.values()),
            "alarm": {"threshold": thr, "days_over": over, "tripped": bool(over)}}


# ── chain flattening (dry-run by default) ────────────────────────────────────

Row = Tuple[str, Optional[str], bool, bool]       # user, pointer, superseded, archived


def plan_flatten(rows: Dict[str, Row], only_user: Optional[str] = None) -> Dict[str, Any]:
    """Pure: which superseded rows would be re-pointed at their live terminal, and why the others are left alone."""
    skipped = {"missing": [], "cross_person": [], "cycle": [], "depth_cap": [], "terminal_not_live": []}
    cand: List[Tuple[str, str, str, int]] = []
    direct = 0
    hist: Dict[int, int] = {}
    for rid, (user, ptr, sup, _arch) in sorted(rows.items()):
        if not sup or not ptr or (only_user and user != only_user):
            continue
        cur, hops, path, why = ptr, 1, {rid}, None
        while True:
            t = rows.get(cur)
            if t is None:
                why = "missing"
                break
            if t[0] != user:
                why = "cross_person"
                break
            if cur in path:
                why = "cycle"
                break
            if not t[2]:                       # not superseded: a live (or archived) terminal
                why = None if not t[3] else "terminal_not_live"
                break
            if hops >= MAX_HOPS or not t[1]:
                why = "depth_cap" if t[1] else "terminal_not_live"
                break
            path.add(cur)
            cur, hops = t[1], hops + 1
        if why:
            skipped[why].append(rid)
        elif hops == 1:
            direct += 1
        else:
            cand.append((rid, ptr, cur, hops))
            hist[hops] = hist.get(hops, 0) + 1
    return {"direct": direct, "candidates": cand, "hops": dict(sorted(hist.items())),
            "max_hops": max(hist) if hist else 0, "skipped": skipped}


@router.post("/v1/memories/flatten-chains")
def flatten_chains(user_id: str = "", dry_run: bool = True, max_apply: int = 500,
                   act=Depends(require_scope_dep())):
    """Point each chained `superseded_by` at the live terminal, KEEPING the old pointer in `superseded_via`
    (written once). Nothing is deleted; links to a missing row, to another person's row, cycles and non-live
    terminals are reported and left alone. `dry_run=true` (the default) writes nothing."""
    if not dry_run and not (user_id or "").strip():
        raise HTTPException(422, "user_id is required to apply: one person per call",
                            headers={"X-Error-Code": "history.user_required"})
    uid = norm_user(user_id) if dry_run else require_writable_user(user_id)
    if not user_id and not act.unrestricted:
        raise HTTPException(422, "user_id is required", headers={"X-Error-Code": "history.user_required"})
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id::text, payload->>'user_id', payload->>'superseded_by', "
                        "COALESCE(payload->'tags' ? 'superseded', false), COALESCE(payload->'tags' ? 'archived', false) "
                        "FROM mem0_memories WHERE COALESCE(payload->>'type', 'memory') = 'memory'")
            rows = {r[0]: (r[1], r[2], bool(r[3]), bool(r[4])) for r in cur.fetchall()}
        conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    plan = plan_flatten(rows, uid if (user_id or not act.unrestricted) else None)
    cands = plan["candidates"]
    out: Dict[str, Any] = {
        "dry_run": dry_run, "user_id": uid if (user_id or not act.unrestricted) else "(all)",
        "superseded_direct": plan["direct"], "chained": len(cands), "hops": plan["hops"], "max_hops": plan["max_hops"],
        "skipped": {k: len(v) for k, v in plan["skipped"].items()},
        "skipped_ids": {k: v[:20] for k, v in plan["skipped"].items() if v},
        "sample": [{"id": a, "from": b, "to": c, "hops": h} for a, b, c, h in cands[:20]],
    }
    if dry_run:
        out["note"] = "nothing written; rerun with dry_run=false to apply (at most max_apply rows per call)"
        return out
    todo = cands[:max(0, min(int(max_apply), 5000))]
    stamp = datetime.now(timezone.utc).date().isoformat()
    applied = 0
    try:
        conn = get_pg_conn()
        with conn, conn.cursor() as cur:
            for rid, old, term, _h in todo:
                cur.execute(
                    "UPDATE mem0_memories SET payload = payload || jsonb_build_object("
                    "'superseded_via', COALESCE(payload->'superseded_via', payload->'superseded_by'), "
                    "'superseded_by', %s::text, 'flattened_at', %s::text) "
                    "WHERE id::text = %s AND payload->>'user_id' = %s AND payload->>'superseded_by' = %s",
                    (term, stamp, rid, uid, old))
                applied += max(cur.rowcount, 0) if isinstance(cur.rowcount, int) else 1
        conn.close()
    except Exception:
        print(traceback.format_exc())
        raise HTTPException(500, "internal server error")
    out.update(applied=applied, remaining=len(cands) - len(todo))
    return out
