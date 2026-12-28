# SPDX-License-Identifier: MPL-2.0
"""The live smart inbox (M6): triage verdicts become LOCAL labels and priorities in ERI's own store. Two switches, both off by default:
the operator's `MAIL_AI_TRIAGE_LIVE` and the mailbox's own `triage_live` setting. Both must be on.

What «live» means here, and what it never does:

  · After a sync, the NEW mail (never the backlog) is triaged in the background lane, budgeted and without retries, and each verdict is
    kept as a proposal (`agentsview.remember`).
  · A proposal becomes a label (`ai:<label>`) and a priority (`prio:high|low`) only when the person ACCEPTS it, or when a rule the person
    created, previewed and enabled says so (the rule condition `ai_label`; the rule engine's own preview and enable gates apply).
  · Labels and priorities are tags that only ERI knows (`MailStore.tag`): nothing is written to the provider, no message is moved,
    archived, deleted, marked read or answered. The `ai:` and `prio:` namespaces are ours alone, so a rollback removes exactly what this
    layer added and never a label the person made.
  · Rollback: `rollback` removes every tag this layer added (kept in a ledger of ids and tag names), `disable` also forgets the proposals.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from ...errors import ApiError
from . import agentsview as AV, core, triage as TR, vault

log = logging.getLogger("brain-assist.mailclient.ai")

APPLIED = "applied"
TAG, PRIO = "ai:", "prio:"
MAX_NEW = 10                                   # fresh verdicts per sync (it runs inside the sync): more than that waits for the next one, never scanned in one go
MIN_CONF = 0.7                                 # under this a verdict is shown as a proposal but no rule may act on it
APPLIED_TTL_S = 365 * 86400

# label -> (name the screens show, priority tag or None)
MAPPING: Dict[str, Any] = {
    "needs_reply": ("Needs reply", "high"),
    "important": ("Important", "high"),
    "phishing_suspected": ("Suspected phishing", "high"),
    "newsletter": ("Newsletters", "low"),
    "updates": ("Updates", "low"),
    "promotions": ("Promotions", "low"),
    "fyi": ("FYI", None),
}
assert set(MAPPING) == set(TR.LABELS)


def tags_for(label: str) -> List[str]:
    """The tags an accepted verdict adds: the label, and the priority when the mapping has one."""
    name = MAPPING.get(label)
    if not name:
        return []
    return [TAG + label] + ([PRIO + name[1]] if name[1] else [])


def live(uid: str, box: Any) -> bool:
    from . import flags
    pr = vault.prefs(uid, box.id)
    return flags.triage_live() and pr["triage_live"] and pr["enabled"] and pr["triage"] != "off"


def _item_of(it: Dict[str, Any]) -> Dict[str, Any]:
    """A stored message as the triage takes it. The store keeps a short snippet, no headers beyond the list id: the relationship and
    authentication signals the full message would give are not known here, so the CODE's header rules (which need them) see `none`."""
    f = it.get("from") or {}
    return {"id": it["id"], "from_name": f.get("name", ""), "from_addr": f.get("addr", ""), "subject": it.get("subject", ""),
            "text": it.get("snippet", ""), "list_id": it.get("list_id", ""), "list_unsubscribe": "", "auth": {}, "reply_to": "",
            "is_contact": False, "replied_before": False}


async def scan_items(uid: str, box: Any, items: List[Dict[str, Any]], *, chat: Any = None) -> Dict[str, Any]:
    """Triage `items` and remember the verdicts as proposals. Nothing is applied here."""
    if not live(uid, box):
        return {"state": "skipped", "reason": "off", "results": []}
    from ..filtering import runtime as _filter                  # the mail filter's header facts and layers 0-4 (a no-op while it is off)
    _filter.enrich(uid, box, items)
    res = await TR.run_batch(uid, box, items, max_items=MAX_NEW, chat=chat)
    AV.remember(uid, box, items, res.get("results") or [])
    _filter.record_results(uid, box, [r for r in res.get("results") or [] if r.get("layer") == 2])
    return res


async def scan_new(box: Any, st: Any, *, chat: Any = None) -> int:
    """After a sync: triage the mail that arrived since the last pass (a high-water row mark in the store). The first call only sets the
    mark, so the backlog is never scanned. Never raises: a problem here must not break a sync."""
    uid = box.user
    try:
        if not live(uid, box):
            return 0
        mark = st.get_state("ai_row")
        if not mark:
            top = st.meta.execute("SELECT COALESCE(MAX(row), 0) FROM message").fetchone()[0]
            st.set_state(ai_row=str(top))
            return 0
        rows = await asyncio.to_thread(lambda: [dict(r) for r in st.meta.execute(
            "SELECT row, mid FROM message WHERE row > ? AND own=0 ORDER BY row LIMIT ?", (int(mark), MAX_NEW))])
        if not rows:
            return 0
        got = await asyncio.to_thread(lambda: [(r["row"], st.get(r["mid"])) for r in rows])
        pairs = [(row, _item_of(m)) for row, m in got if m]
        res = await scan_items(uid, box, [i for _, i in pairs], chat=chat)
        done = {str(r["id"]) for r in res.get("results") or []}
        last = max((row for row, i in pairs if i["id"] in done), default=0)
        if last:
            await asyncio.to_thread(st.set_state, ai_row=str(last))
        return len(done)
    except Exception as e:  # noqa: BLE001 - a sync never fails because of the smart inbox
        log.info("mail ai smart inbox: scan skipped (%s)", type(e).__name__)
        return 0


def annotate(uid: str, box: Any, items: List[Dict[str, Any]]) -> None:
    """Give each message the verdict the rule condition `ai_label` reads (only confident ones, only while the smart inbox is live)."""
    if not items or not live(uid, box):
        return
    seen = {r["id"]: r for r in AV._seen(uid, box)}
    for it in items:
        r = seen.get(str(it.get("id")))
        if r and float(r.get("confidence") or 0) >= MIN_CONF:
            it["ai"] = {"label": r["label"], "confidence": r["confidence"]}


def _applied(uid: str, box: Any) -> Dict[str, List[str]]:
    return {k: list(v.get("tags") or []) for k, _, v in vault.items(uid, box.id, APPLIED, 1000) if isinstance(v, dict)}


def proposals(uid: str, box: Any) -> Dict[str, Any]:
    """Every verdict not yet decided, with the label and priority accepting it would add. Reads the vault only."""
    done = AV._decided(uid, box)
    applied = _applied(uid, box)
    out = []
    for r in sorted(AV._seen(uid, box), key=lambda r: -float(r.get("confidence") or 0)):
        if f"triage:{r['id']}" in done or r["id"] in applied or r["label"] not in MAPPING:
            continue
        name, prio = MAPPING[r["label"]]
        out.append({"id": r["id"], "label": r["label"], "name": name, "priority": prio or "", "tags": tags_for(r["label"]),
                    "confidence": r["confidence"], "reason": r["reason"], "layer": r["layer"], "from_name": r["from_name"],
                    "domain": r["from_addr"].rpartition("@")[2], "ts": r["ts"]})
    return {"live": live(uid, box), "proposals": out[:100], "applied": len(applied), "kept": vault.available(), "nothing_written_to_the_provider": True}


def accept(uid: str, box: Any, st: Any, ids: List[str], dismiss: Optional[List[str]] = None) -> Dict[str, Any]:
    """The person's answer: `ids` get their label and priority, `dismiss` are set aside. Only tags that were not there are recorded as
    ours, so a rollback can never remove one the person already had."""
    if st is None:
        raise ApiError(409, "mail.needs_store", "labels live in ERI's own copy of this mailbox: switch the copy mode on first")
    seen = {r["id"]: r for r in AV._seen(uid, box)}
    ok, unknown, missing = [], [], []
    for mid in dict.fromkeys(str(i) for i in ids[:100]):
        r = seen.get(mid)
        if r is None or r["label"] not in MAPPING:
            unknown.append(mid)
            continue
        cur = st.get(mid)
        if cur is None:
            missing.append(mid)
            continue
        have = set(cur.get("tags") or [])
        added = [t for t in tags_for(r["label"]) if t not in have]
        for t in added:
            st.tag(mid, t, True)
        vault.put(uid, box.id, APPLIED, mid, {"tags": added, "label": r["label"]}, ttl_s=APPLIED_TTL_S)
        AV.decide(uid, box, "triage", mid, "accepted")
        ok.append(mid)
    set_aside = []
    for mid in dict.fromkeys(str(i) for i in (dismiss or [])[:100]):
        if mid in seen:
            AV.decide(uid, box, "triage", mid, "dismissed")
            set_aside.append(mid)
    return {"applied": len(ok), "dismissed": len(set_aside), "unknown": unknown, "not_in_the_copy": missing, "ids": ok}


def rollback(uid: str, box: Any, st: Any) -> Dict[str, Any]:
    """Remove every tag this layer added, and nothing else. The proposals stay (they can be accepted again)."""
    if st is None:
        raise ApiError(409, "mail.needs_store", "labels live in ERI's own copy of this mailbox")
    removed = 0
    rows = [(k, list(v.get("tags") or [])) for k, _, v in vault.items(uid, box.id, APPLIED, 1000) if isinstance(v, dict)]
    for mid, tags in rows:
        for t in tags:
            if t.startswith((TAG, PRIO)):
                removed += 1 if st.tag(mid, t, False) else 0
        vault.drop(uid, box.id, APPLIED, mid)
        vault.drop(uid, box.id, AV.DECISION, f"triage:{mid}")
    return {"messages": len(rows), "tags_removed": removed}


def disable(uid: str, box: Any, st: Any) -> Dict[str, Any]:
    """Switching the smart inbox off: the tags go, and so do the proposals and decisions (no verdict outlives the switch)."""
    out = rollback(uid, box, st) if st is not None else {"messages": 0, "tags_removed": 0}
    forgot = vault.drop(uid, box.id, AV.SEEN) + vault.drop(uid, box.id, AV.DECISION)
    return dict(out, proposals_forgotten=forgot)
