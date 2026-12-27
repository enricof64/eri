# SPDX-License-Identifier: MPL-2.0
"""The mail AI section of the daily brief (M6): COUNTS of what is waiting for the person's decision, read from the sealed vault only.
No model is called and no mail is read. Behind `MAIL_AI_BRIEF` (off) and the brief's own `mail` section; a mailbox contributes only if its
AI settings are on. Nothing here names a sender or quotes a subject: the brief says how many, the mail screen shows which."""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

from . import vault


def enabled() -> bool:
    return os.getenv("MAIL_AI_BRIEF", "").strip().lower() in ("1", "true", "yes", "on")


def counts_for(uid: str, box_id: str) -> Dict[str, int]:
    pr = vault.prefs(uid, box_id)
    out = {"needs_reply": 0, "extract": 0}
    if not pr["enabled"]:
        return out
    from . import agentsview as AV
    if pr.get("triage_live"):
        box = type("B", (), {"id": box_id})()
        done = AV._decided(uid, box)
        out["needs_reply"] = sum(1 for r in AV._seen(uid, box) if r.get("label") == "needs_reply" and f"triage:{r['id']}" not in done)
    if pr["extraction"] != "off":
        for _, _, v in vault.items(uid, box_id, "extract", 200):
            out["extract"] += sum(1 for p in (v or {}).get("proposals", []) if p.get("status") == "proposed")
    return out


async def facts(uid: str) -> Optional[Dict[str, Any]]:
    if not enabled() or not vault.available():
        return None
    from .. import service as V
    tot = {"needs_reply": 0, "extract": 0}
    for b in await V.boxes_of(uid):
        for k, n in counts_for(uid, b.id).items():
            tot[k] += n
    return tot if any(tot.values()) else None
