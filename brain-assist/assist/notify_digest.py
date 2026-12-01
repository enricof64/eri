# SPDX-License-Identifier: AGPL-3.0-only
"""The digest: what `notify_policy` held, summed up in one push at the day's slots (SPEC §775)."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from . import inbox, notify, notify_policy

log = logging.getLogger("brain-assist.digest")
MAX_LINES = 8


def _local(now: float, tz: str) -> datetime:
    try:
        return datetime.fromtimestamp(now, ZoneInfo(tz))
    except Exception:  # noqa: BLE001 - an unknown zone must not stop the digest
        return datetime.fromtimestamp(now, ZoneInfo(notify_policy.DEFAULT_TZ))


def last_slot(now: float, cfg: Dict[str, Any]) -> float:
    """Epoch of the latest slot at or before `now` (today's, else yesterday's last)."""
    loc = _local(now, cfg["tz"])
    best = None
    for day_back in (0, 1):
        base = (loc - timedelta(days=day_back)).replace(hour=0, minute=0, second=0, microsecond=0)
        for t in cfg["times"]:
            at = base + timedelta(minutes=notify_policy.minutes(t))
            if at <= loc and (best is None or at > best):
                best = at
        if best is not None:
            break
    return best.timestamp() if best is not None else 0.0


def compose(rows) -> Dict[str, str]:
    lines = []
    for r in rows[:MAX_LINES]:
        lines.append("• " + (r["title"] or "").strip()[:100])
    if len(rows) > MAX_LINES:
        lines.append(f"…e altri {len(rows) - MAX_LINES}")
    n = len(rows)
    return {"title": "Riepilogo: 1 avviso" if n == 1 else f"Riepilogo: {n} avvisi",
            "body": "\n".join(lines), "deep_link": "brain://notifications"}


async def flush_due(now: Optional[float] = None) -> Dict[str, Any]:
    """Sends the digest of every person whose slot has come and who is not in quiet hours.
    Idempotent: the last flush is remembered per person (`notify` section `digest_state`)."""
    now = time.time() if now is None else now
    out: Dict[str, Any] = {}
    for uid in inbox.users_with_queued():
        cfg = notify_policy.settings(notify.user_section(uid, "digest"))
        loc = _local(now, cfg["tz"])
        slot = last_slot(now, cfg)
        if notify_policy.in_quiet(loc.hour * 60 + loc.minute, cfg["quiet"]):
            out[uid] = {"held": "quiet"}
            continue
        st = notify.user_section(uid, "digest_state")
        if float(st.get("last_flush") or 0) >= slot or now - float(st.get("last_try") or 0) < 600:
            continue
        await notify.set_user_section(uid, "digest_state", {"last_try": now})
        # only what was held BEFORE the slot: a note that arrived after it waits for the next one
        rows = [r for r in inbox.queued(uid) if r["created_at"] <= slot]
        if not rows:
            continue
        note = compose(rows)
        res = await notify.notify(uid, note, category="job", source="digest:notify", immediate=True)
        if res.delivered and res.notification_id:
            inbox.mark_digested([r["id"] for r in rows], res.notification_id, now)
            await notify.set_user_section(uid, "digest_state", {"last_flush": now})
            out[uid] = {"sent": len(rows), "notification_id": res.notification_id}
        else:
            out[uid] = {"error": res.error or "not delivered"}
            log.error("digest per %s non consegnato: %s", uid, res.error)
    return out
