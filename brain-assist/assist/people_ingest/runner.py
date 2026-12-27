# SPDX-License-Identifier: MPL-2.0
"""The job: `POST /v1/internal/jobs/people-ingest` (optional body `{users, dry_run}`).

For each person who turned it on: collect the day counts of each enabled source, replace an address the person already linked by
its contact, drop the ones the person dismissed, hand the rest to eri-brain-api (which matches exactly and writes), and keep what
could not be matched as a candidate to confirm. **Nothing is ever sent, and nothing is guessed.** Logs: counts and codes only.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List

from .. import brain
from ..errors import ApiError
from . import collect, prefs, rules, store

log = logging.getLogger(__name__)
BATCH = 500


async def post_batch(uid: str, source: str, items: List[Dict[str, Any]], dry_run: bool) -> Dict[str, Any]:
    return await brain._req("POST", brain._m("/v1/people/ingest"),
                            json={"user_id": uid, "source": source, "dry_run": dry_run, "items": items}, timeout=180)


def prepare(uid: str, raw: List[Dict[str, Any]]) -> tuple:
    """Tag every address item with its hash, apply the person's links and dismissals. Returns (items, labels by tag)."""
    linked, off = store.links(uid), store.dismissed(uid)
    out, labels = [], {}
    for it in raw:
        if "person_id" in it:
            out.append(dict(it))
            continue
        kind = "email" if it.get("email") else "phone"
        h = rules.key_hash(uid, kind, it[kind])
        if h in off:
            continue
        if h in linked:
            out.append({"person_id": linked[h], "day": it["day"], "n_in": it["n_in"], "n_out": it["n_out"], "tag": h})
            continue
        labels[h] = rules.mask(kind, it[kind])
        out.append({kind: it[kind], "day": it["day"], "n_in": it["n_in"], "n_out": it["n_out"], "tag": h})
    return out, labels


async def run_source(uid: str, source: str, raw: List[Dict[str, Any]], dry_run: bool) -> Dict[str, Any]:
    items, labels = prepare(uid, raw)
    counts: Dict[str, int] = {}
    for i in range(0, len(items), BATCH):
        res = await post_batch(uid, source, items[i:i + BATCH], dry_run)
        if res.get("inert"):
            return {"status": "inert", "reason": "pim_interactions_off"}
        for r in res.get("results") or []:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
            if r["status"] == "candidate" and not dry_run and r.get("tag") in labels:
                n = sum(int(x.get("n_in", 0)) + int(x.get("n_out", 0)) for x in items[i:i + BATCH] if x.get("tag") == r["tag"] and x["day"] == r["day"])
                store.upsert_candidate(uid, source, r["tag"], labels[r["tag"]], r.get("why", "many"), r.get("person_ids") or [], r["day"], n)
    return {"status": "ok", "items": len(items), "counts": counts}


async def run_user(uid: str, dry_run: bool = False) -> Dict[str, Any]:
    cfg = prefs.get(uid)
    if not cfg["enabled"]:
        return {"status": "off"}
    out: Dict[str, Any] = {"status": "ok", "sources": {}}
    for source, fn in (("messaging", collect.messaging_items), ("mail", collect.mail_items)):
        if not cfg["sources"].get(source):
            continue
        try:
            today = rules.day_of_ts(time.time())
            raw = await fn(uid, rules.window_for(store.cursor(uid, source), today, cfg["window_days"]))
            r = await run_source(uid, source, raw, dry_run)
            if r["status"] == "ok" and not dry_run:
                store.set_cursor(uid, source, today)         # only after the whole source went through
        except ApiError as e:
            code = getattr(e, "upstream_code", "") or e.code
            if code in ("people.ingest_off", "people.pim_required"):
                return {"status": "inert", "reason": code}
            r = {"status": "error", "code": e.code}
        out["sources"][source] = r
        if r["status"] == "inert":
            return {"status": "inert", "reason": r["reason"]}
        if r["status"] == "error":
            out["status"] = "error"
    return out


async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    users = [str(u).strip().lower() for u in params["users"]] if isinstance(params.get("users"), list) else prefs.users()
    out: Dict[str, Any] = {"status": "ok", "users": {}}
    for uid in users:
        r = await run_user(uid, bool(params.get("dry_run")))
        out["users"][uid] = r
        if r["status"] == "error":
            out["status"] = "error"
            log.error("people-ingest: a source of %s failed", uid)
    store.prune()
    return out
