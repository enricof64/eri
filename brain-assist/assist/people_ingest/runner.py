# SPDX-License-Identifier: MPL-2.0
"""The job: `POST /v1/internal/jobs/people-ingest` (optional body `{users, dry_run}`).

For each person who turned it on: collect the day counts of each enabled source, replace an address the person already linked by
its contact, drop the ones the person dismissed, hand the rest to eri-brain-api (which matches exactly and writes), and keep what
could not be matched as a candidate to confirm. **Nothing is ever sent, and nothing is guessed.** Logs: counts and codes only.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import brain
from ..errors import ApiError
from . import collect, prefs, rules, store, summarize

log = logging.getLogger(__name__)
BATCH = 500
SUMMARY_BATCH = 100


def summaries_allowed() -> bool:
    """The install's switch for writing summaries (default off); the person's own `summaries` opt-in is separate."""
    return os.getenv("PEOPLE_SUMMARIES", "off").strip().lower() in ("on", "1", "true", "yes")


def summaries_cap() -> int:
    """Summaries written per person and run (newest days first); the rest wait for the next run."""
    try:
        return max(1, min(200, int(os.getenv("PEOPLE_SUMMARIES_MAX", "40"))))
    except ValueError:
        return 40


async def post_batch(uid: str, source: str, items: List[Dict[str, Any]], dry_run: bool) -> Dict[str, Any]:
    return await brain._req("POST", brain._m("/v1/people/ingest"),
                            json={"user_id": uid, "source": source, "dry_run": dry_run, "items": items}, timeout=180)


def prepare(uid: str, raw: List[Dict[str, Any]]) -> tuple:
    """Tag every address item with its hash, apply the person's links and dismissals. Returns (items, labels by tag)."""
    out, labels, _ = prepare_keys(uid, raw)
    return out, labels


def prepare_keys(uid: str, raw: List[Dict[str, Any]]) -> tuple:
    """`prepare` plus, for each (tag, day), the key its messages are kept under while a summary is made (`p<id>` or `e:<address>`)."""
    linked, off = store.links(uid), store.dismissed(uid)
    out, labels, tkeys = [], {}, {}
    for it in raw:
        if "person_id" in it:
            tag = it.get("tag") or f"p{it['person_id']}"
            out.append({**it, "tag": tag})
            tkeys[(tag, it["day"])] = f"p{it['person_id']}"
            continue
        kind = "email" if it.get("email") else "phone"
        h = rules.key_hash(uid, kind, it[kind])
        if h in off:
            continue
        if h in linked:
            out.append({"person_id": linked[h], "day": it["day"], "n_in": it["n_in"], "n_out": it["n_out"], "tag": h})
            tkeys[(h, it["day"])] = "e:" + it[kind]
            continue
        labels[h] = rules.mask(kind, it[kind])
        out.append({kind: it[kind], "day": it["day"], "n_in": it["n_in"], "n_out": it["n_out"], "tag": h})
        tkeys[(h, it["day"])] = "e:" + it[kind]
    return out, labels, tkeys


async def summarise(uid: str, source: str, items: List[Dict[str, Any]], matched: set, tkeys: Dict[Tuple[str, str], str],
                    texts: Dict[Tuple[str, str], list], today: str, dry_run: bool) -> Dict[str, int]:
    """The second pass: for the entries the server matched to a contact, make the day's short summary (only when its inputs changed
    and the day is not frozen) and hand it over with the same item, so it lands on the SAME row as the counts. Counts of what
    happened, nothing else. A model that cannot be reached leaves the entry for the next run."""
    todo: List[Tuple[Dict[str, Any], str, str, Optional[Dict[str, Any]], List[Any]]] = []
    for it in sorted(items, key=lambda x: x["day"], reverse=True):
        k = (it.get("tag", ""), it["day"])
        entries = texts.get((tkeys.get(k, ""), it["day"])) or []
        if k not in matched or not entries:
            continue
        skey = f"{source}:{it['day']}:{k[0]}"
        ih = rules.inputs_hash(it["n_in"], it["n_out"], entries)
        rec = store.summary(uid, skey)
        if rules.should_summarize(rec, it["day"], today, ih):
            todo.append((it, skey, ih, rec, entries))
    out = {"due": len(todo), "written": 0, "updated": 0, "unchanged": 0, "pinned": 0, "empty": 0, "failed": 0}
    if dry_run:
        return {"due": len(todo)}
    ready: List[Tuple[Dict[str, Any], str, str, Optional[Dict[str, Any]]]] = []
    for it, skey, ih, rec, entries in todo[:summaries_cap()]:
        text = await summarize.summarize(uid, entries, "mail" if source == "mail" else "messages")
        if text is None:
            out["failed"] += 1
            continue
        if not text:
            store.set_summary(uid, skey, it["day"], ih, "", "empty")
            out["empty"] += 1
            continue
        ready.append(({**it, "note": text, **({"prev_note_hash": rec["note_hash"]} if rec else {})}, skey, ih, rec))
    for i in range(0, len(ready), SUMMARY_BATCH):
        chunk = ready[i:i + SUMMARY_BATCH]
        res = await post_batch(uid, source, [c[0] for c in chunk], False)
        by = {(r.get("tag", ""), r["day"]): r for r in res.get("results") or []}
        for it, skey, ih, _ in chunk:
            r = by.get((it.get("tag", ""), it["day"])) or {}
            st = r.get("note")
            if st in ("written", "updated", "unchanged"):
                store.set_summary(uid, skey, it["day"], ih, str(r.get("note_hash") or ""), "ok")
            elif st == "pinned":
                store.set_summary(uid, skey, it["day"], ih, str(r.get("note_hash") or ""), "pinned")
            else:
                st = "failed"          # the server's switch is off, or the entry was not written: nothing is recorded, a later run tries again
            out[st] += 1
    return out


async def run_source(uid: str, source: str, raw: List[Dict[str, Any]], dry_run: bool,
                     texts: Optional[Dict[Tuple[str, str], list]] = None, today: str = "") -> Dict[str, Any]:
    items, labels, tkeys = prepare_keys(uid, raw)
    counts: Dict[str, int] = {}
    matched: set = set()
    for i in range(0, len(items), BATCH):
        res = await post_batch(uid, source, items[i:i + BATCH], dry_run)
        if res.get("inert"):
            return {"status": "inert", "reason": "pim_interactions_off"}
        for r in res.get("results") or []:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
            if r["status"] in ("written", "existing", "updated", "would_write"):
                matched.add((r.get("tag", ""), r["day"]))
            if r["status"] == "candidate" and not dry_run and r.get("tag") in labels:
                n = sum(int(x.get("n_in", 0)) + int(x.get("n_out", 0)) for x in items[i:i + BATCH] if x.get("tag") == r["tag"] and x["day"] == r["day"])
                store.upsert_candidate(uid, source, r["tag"], labels[r["tag"]], r.get("why", "many"), r.get("person_ids") or [], r["day"], n)
    out: Dict[str, Any] = {"status": "ok", "items": len(items), "counts": counts}
    if texts is not None:
        out["summaries"] = await summarise(uid, source, items, matched, tkeys, texts, today, dry_run)
    return out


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
            window = rules.window_for(store.cursor(uid, source), today, cfg["window_days"])
            texts: Optional[Dict[Tuple[str, str], list]] = {} if (cfg["summaries"] and summaries_allowed()) else None
            raw = await (fn(uid, window) if texts is None else fn(uid, window, texts))
            r = await run_source(uid, source, raw, dry_run, texts, today)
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
