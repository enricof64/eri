# SPDX-License-Identifier: AGPL-3.0-only
"""Suggestions from the owner's feedback (SPEC §226.13). Nothing here changes a
setting by itself: `compute` only READS the feedback the owner gave on the log
page and proposes; `apply` runs only from the owner's explicit accept.

Two kinds, both about one sender (taken from the event the owner labelled):
- `add_important` after two «Era urgente» (an automated sender goes to
  `sensitive_senders`, so it may be promoted to urgent; a person to `vip_senders`);
- `to_digest` after three «Non urgente» (`digest_senders`: the digest, never a
  drop; dropping stays the hand-edited deny list).
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from . import prefs as prefs_mod
from . import rules, store

WAS_URGENT_MIN = 2
NOT_URGENT_MIN = 3
WINDOW_S = 30 * 86400


def _sid(kind: str, sender: str) -> str:
    return hashlib.sha1(f"{kind}|{sender}".encode("utf-8")).hexdigest()[:32]


def compute(uid: str, p: Dict[str, Any], now: float) -> List[Dict[str, Any]]:
    by: Dict[str, Dict[str, Any]] = {}
    for e in store.feedback_rows(uid, now - WINDOW_S):
        frm = str((e.get("data") or {}).get("from") or "").lower()
        if not frm or e["source"] != "mail":
            continue                               # shadow rows hold no sender: they only feed the golden set
        slot = by.setdefault(frm, {"was_urgent": 0, "not_urgent": 0, "auto": False})
        slot[e["feedback"]] = slot.get(e["feedback"], 0) + 1
        slot["auto"] = slot["auto"] or str(e.get("sender_class") or "").startswith("automated")
    out: List[Dict[str, Any]] = []
    for frm, c in sorted(by.items()):
        cands = []
        if c["was_urgent"] >= WAS_URGENT_MIN:
            lst = "sensitive_senders" if c["auto"] else "vip_senders"
            cands.append(("add_important", lst, c["was_urgent"]))
        if c["not_urgent"] >= NOT_URGENT_MIN:
            cands.append(("to_digest", "digest_senders", c["not_urgent"]))
        for kind, lst, n in cands:
            sid = _sid(kind, frm)
            if rules._matches(frm, p.get(lst) or []) or store.cursor(uid, f"sugg_dismissed:{sid}"):
                continue
            out.append({"id": sid, "kind": kind, "sender": frm, "list": lst, "count": n})
    return out


async def apply(uid: str, sid: str, now: float) -> Optional[Dict[str, Any]]:
    """The owner's accept: add the sender to the list the suggestion named."""
    p = prefs_mod.get(uid)
    s = next((x for x in compute(uid, p, now) if x["id"] == sid), None)
    if s is None:
        return None
    await prefs_mod.put(uid, {s["list"]: [*(p.get(s["list"]) or []), s["sender"]]})
    return s


def dismiss(uid: str, sid: str, now: float) -> None:
    store.set_cursor(uid, f"sugg_dismissed:{sid}", str(now))
