# SPDX-License-Identifier: MPL-2.0
"""What the mail AI PROPOSED, for one mailbox, and what the person decided (M6, the agents page). Nothing here changes a mailbox.

Three things, all read from the sealed vault the triage already writes to:

  · triage suggestions: messages the model flagged `needs_reply`, `important` or `phishing_suspected`, most certain first;
  · screening proposals: senders that qualify under `triage.suggest_screens`, each with a ready rule the client posts to the EXISTING rules
    routes (created disabled, previewed before it can run);
  · decisions: the person's «accepted» / «dismissed» on one of the above. The audit trail is IDS ONLY: kind, target id (a message id or a
    hash of a sender, never an address or a subject), decision, time.

`refresh` scans up to 25 messages through `triage.run_batch` (background lane, cached, budgeted) and remembers each verdict next to the sender
so the screening proposals can be computed. Without the store key file nothing is kept: the answer says `kept: false`.
"""
from __future__ import annotations

import hashlib
import time
from typing import Any, Dict, List, Optional

from ...errors import ApiError
from . import triage as TR, vault

SEEN, DECISION = "seen", "decision"
ATTENTION = ("needs_reply", "important", "phishing_suspected")
DECISIONS = ("accepted", "dismissed")
KINDS = ("triage", "screen")
SEEN_TTL_S = 30 * 86400
DECISION_TTL_S = 365 * 86400


def screen_id(sender: str) -> str:
    return "s" + hashlib.sha1(str(sender).lower().encode()).hexdigest()[:16]


def _seen(uid: str, box: Any) -> List[Dict[str, Any]]:
    return [dict(v, ts=ts) for _, ts, v in vault.items(uid, box.id, SEEN, 500) if isinstance(v, dict)]


def _decided(uid: str, box: Any) -> Dict[str, Dict[str, Any]]:
    return {k: v for k, _, v in vault.items(uid, box.id, DECISION, 1000) if isinstance(v, dict)}


def remember(uid: str, box: Any, items: List[Dict[str, Any]], results: List[Dict[str, Any]]) -> int:
    by = {str(i["id"]): i for i in items}
    n = 0
    for r in results:
        it = by.get(str(r.get("id")))
        if not it:
            continue
        row = {"id": str(it["id"]), "from_addr": str(it.get("from_addr") or "").lower()[:200], "from_name": str(it.get("from_name") or "")[:60],
               "label": r["label"], "confidence": r["confidence"], "reason": r["reason"], "layer": r["layer"], "signals": list(r.get("signals") or []),
               "replied_before": bool(it.get("replied_before")), "is_contact": bool(it.get("is_contact"))}
        n += 1 if vault.put(uid, box.id, SEEN, row["id"], row, ttl_s=SEEN_TTL_S) else 0
    return n


async def refresh(uid: str, box: Any, items: List[Dict[str, Any]], *, chat: Any = None) -> Dict[str, Any]:
    res = await TR.run_batch(uid, box, items, max_items=25, chat=chat)
    kept = remember(uid, box, items, res.get("results") or [])
    return {"state": res["state"], "stopped": res.get("stopped", ""), "scanned": len(res.get("results") or []), "kept": kept, "fresh_calls": res.get("fresh_calls", 0)}


def _screens(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ids: Dict[str, List[str]] = {}
    for r in rows:
        ids.setdefault(str(r.get("from_addr") or ""), []).append(str(r["id"]))
    out = []
    for s in TR.suggest_screens(rows):
        out.append(dict(s, id=screen_id(s["sender"]), evidence=ids.get(s["sender"], [])[:10], relationship_known=False))
    return out


def proposals(uid: str, box: Any) -> Dict[str, Any]:
    rows = _seen(uid, box)
    done = _decided(uid, box)
    tri = [{"id": r["id"], "label": r["label"], "confidence": r["confidence"], "reason": r["reason"], "layer": r["layer"], "signals": r["signals"],
            "from_name": r["from_name"], "domain": r["from_addr"].rpartition("@")[2], "ts": r["ts"]}
           for r in sorted(rows, key=lambda r: -float(r.get("confidence") or 0)) if r["label"] in ATTENTION and f"triage:{r['id']}" not in done][:30]
    scr = [s for s in _screens(rows) if f"screen:{s['id']}" not in done]
    return {"triage": tri, "screens": scr, "kept": vault.available(), "scanned": len(rows),
            "note": "relationship signals (contacts, earlier replies) are not wired yet: every screening rule is previewed before it can run"}


def decide(uid: str, box: Any, kind: str, target: str, decision: str) -> Dict[str, Any]:
    if kind not in KINDS or decision not in DECISIONS:
        raise ApiError(422, "mail.ai_decision", "kind is triage or screen, decision is accepted or dismissed")
    rows = _seen(uid, box)
    known = {r["id"] for r in rows} if kind == "triage" else {s["id"] for s in _screens(rows)}
    if str(target) not in known:
        raise ApiError(404, "mail.not_found", "not found")
    row = {"kind": kind, "target": str(target), "decision": decision, "ts": round(time.time(), 3)}
    kept = vault.put(uid, box.id, DECISION, f"{kind}:{target}", row, ttl_s=DECISION_TTL_S)
    return dict(row, kept=kept)


def audit(uid: str, box: Any, limit: int = 100) -> Dict[str, Any]:
    rows = [{"kind": v.get("kind"), "target": v.get("target"), "decision": v.get("decision"), "ts": v.get("ts")}
            for _, _, v in vault.items(uid, box.id, DECISION, max(1, min(300, limit))) if isinstance(v, dict)]
    return {"items": rows, "kept": vault.available()}


def find_screen(uid: str, box: Any, sid: str) -> Optional[Dict[str, Any]]:
    return next((s for s in _screens(_seen(uid, box)) if s["id"] == sid), None)
