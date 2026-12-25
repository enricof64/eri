# SPDX-License-Identifier: MPL-2.0
"""The daily line of the filing assistant (SPEC §999.5): ONE push at `digest.time` (18:30), counts only, push only, nothing on days with nothing.

«3 documenti archiviati, 1 da confermare». No file name, no folder name, never WhatsApp (a lock screen or a chat with others must not show
«referto…»): the channel is `push` with no fallback, whatever the person's notification preferences say for the category. At most
`digest.max_cards_per_day` (3) cards are ever `open` for a day, so the line never counts a backlog; the rest waits for the weekly session.

Off unless `FILING_DIGEST=1` (and the filer itself is on). Idempotent: one line a day per person (a stored day plus the notification's own
`dedupe_key`), so a cron that fires every 15 minutes sends it once.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, Optional

from ..server_texts import t
from .cards import CardStore
from .log import DAY

log = logging.getLogger("brain-assist.filing")
DEEP_LINK = "brain://files/organisation"
Notifier = Callable[..., Awaitable[Any]]


def _ok(res: Any) -> bool:
    """Delivered, held for the notification digest, or already sent (same dedupe key): the day is done either way."""
    return res is None or bool(getattr(res, "delivered", False) or getattr(res, "queued", False) or getattr(res, "deduped", False))


def enabled() -> bool:
    return os.getenv("FILING_DIGEST", "").strip().lower() in ("1", "true", "yes", "on")


def counts(store: CardStore, person: str, now: float) -> Dict[str, int]:
    """`filed`: what the filer put away by itself in the last 24 hours and the person did not undo; `confirm`: cards waiting."""
    done = store.log.done_since(person, now - DAY, auto_only=True)
    return {"filed": len(done), "confirm": len(store.list(person, ("open",), 50))}


def text(filed: int, confirm: int, lang: str) -> Optional[str]:
    """None when there is nothing to say. Counts only: the words never come from a document, a folder or a sender."""
    parts = []
    if filed:
        parts.append(t("filing_digest_filed_one", lang) if filed == 1 else t("filing_digest_filed", lang, n=filed))
    if confirm:
        parts.append(t("filing_digest_confirm", lang, n=confirm))
    return ", ".join(parts) or None


def due(settings: Dict[str, Any], local: datetime) -> bool:
    return local.strftime("%H:%M") >= settings["digest"]["time"]


async def run(person: str, settings: Dict[str, Any], store: CardStore, local: datetime, now: float, *, notifier: Optional[Notifier] = None,
              lang: str = "en") -> Dict[str, Any]:
    """`{status, sent, filed, confirm}`. `local` is the person's wall clock (their time zone), `now` the epoch."""
    if not enabled():
        return {"status": "off", "sent": False}
    if not due(settings, local):
        return {"status": "early", "sent": False}
    day = local.date().isoformat()
    if store.kv_get(person, "digest_day") == day:
        return {"status": "done_today", "sent": False}
    c = counts(store, person, now)
    body = text(c["filed"], c["confirm"], lang)
    if body is None:
        store.kv_set(person, "digest_day", day)                         # nothing to say today: stay silent, and do not look again
        return {"status": "nothing", "sent": False, **c}
    if notifier is None:
        from .. import notify
        notifier = notify.notify
    res = await notifier(person, {"title": t("filing_digest_title", lang), "body": body, "deep_link": DEEP_LINK}, "push", category="job",
                         source="job:filing-digest", fallback=False, dedupe_key=f"filing:digest:{person}:{day}")
    ok = _ok(res)
    if ok:
        store.kv_set(person, "digest_day", day)
    return {"status": "ok" if ok else "undelivered", "sent": ok, **c}


async def offer_session(person: str, settings: Dict[str, Any], store: CardStore, local: datetime, *, notifier: Optional[Notifier] = None,
                        lang: str = "en") -> Dict[str, Any]:
    """The weekly «sistemiamo» invitation, once a week on the person's day and time, only when something waits for it."""
    if not enabled():
        return {"status": "off", "sent": False}
    w = settings["weekly_session"]
    from .store import DAYS
    if DAYS[local.weekday()] != w["day"] or local.strftime("%H:%M") < w["time"]:
        return {"status": "not_now", "sent": False}
    week = local.strftime("%G-W%V")
    if store.kv_get(person, "offer_week") == week:
        return {"status": "done_this_week", "sent": False}
    if not store.counts(person).get("later") and not store.counts(person).get("open") and not store.rule_candidates(person, 1) \
            and not store.audit_open(person):
        store.kv_set(person, "offer_week", week)
        return {"status": "nothing", "sent": False}
    if notifier is None:
        from .. import notify
        notifier = notify.notify
    res = await notifier(person, {"title": t("filing_offer_title", lang), "body": t("filing_offer_body", lang, m=w["minutes"]), "deep_link": DEEP_LINK + "?session=1"},
                         "push", category="job", source="job:filing-session-offer", fallback=False, dedupe_key=f"filing:offer:{person}:{week}")
    ok = _ok(res)
    if ok:
        store.kv_set(person, "offer_week", week)
    return {"status": "ok" if ok else "undelivered", "sent": ok}
