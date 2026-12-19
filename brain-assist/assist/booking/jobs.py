# SPDX-License-Identifier: MPL-2.0
"""Housekeeping of ERI Booking, run by one in-process worker every 10 minutes (and callable from tests):

- **expire** requests the owner never answered (`BOOKING_PENDING_TTL_DAYS`) and requests whose time has passed;
- **reconcile** a booking left `confirming` by a crash or a timeout: the event is there -> `confirmed`, it is not -> `failed`;
- **purge** the visitor's name, email, note and answers once retention is over (and make the calendar event title generic);
- drop address hashes after 7 days, spent proof-of-work challenges and old audit rows.

Nothing here talks to a visitor.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from .. import brain, workers
from ..errors import ApiError
from . import antibot, service, store

log = logging.getLogger("brain-assist.booking")
IP_DAYS = 7
AUDIT_DAYS = 400
_LOOP: Optional[asyncio.Task] = None


async def run_once(now: Optional[int] = None) -> Dict[str, Any]:
    now = now or store.now()
    out: Dict[str, Any] = {"expired": 0, "reconciled": 0, "failed": 0, "purged": 0}
    ttl = _ttl_days() * 86400
    for b in store.rows("SELECT * FROM booking WHERE status='pending' AND (created < ? OR end_utc < ?)", (now - ttl, now)):
        store.run("UPDATE booking SET status='expired', decided=? WHERE id=? AND status='pending'", (now, b["id"]))
        store.audit(b["owner"], b["id"], "expired")
        out["expired"] += 1
    for b in store.rows("SELECT * FROM booking WHERE status='confirming' AND created < ?", (now - 120,)):
        try:
            await brain.calendar_get(b["owner"], b["caldav_uid"])
            store.run("UPDATE booking SET status='confirmed', decided=? WHERE id=? AND status='confirming'", (now, b["id"]))
            store.audit(b["owner"], b["id"], "reconciled_confirmed")
            out["reconciled"] += 1
        except ApiError as e:
            if e.code == "not_found":
                store.run("UPDATE booking SET status='failed', decided=?, idem_key=NULL WHERE id=? AND status='confirming'", (now, b["id"]))
                store.audit(b["owner"], b["id"], "reconciled_failed")
                out["failed"] += 1
    for b in store.rows("SELECT * FROM booking WHERE purge_after_utc IS NOT NULL AND purge_after_utc <= ? AND "
                        "(visitor_email IS NOT NULL OR visitor_name IS NOT NULL OR manage_token IS NOT NULL) "
                        "AND status NOT IN ('pending','confirming') LIMIT 200", (now,)):
        await service.purge_booking(b)
        out["purged"] += 1
    store.run("UPDATE booking SET manage_token=NULL WHERE manage_token IS NOT NULL AND created < ?", (now - 900,))
    store.run("UPDATE booking SET ip_hash=NULL WHERE ip_hash IS NOT NULL AND created < ?", (now - IP_DAYS * 86400,))
    antibot.purge(now)
    store.run("DELETE FROM audit WHERE ts < ?", (now - AUDIT_DAYS * 86400,))
    store.run("DELETE FROM mail_log WHERE ts < ?", (now - 30 * 86400,))
    store.run("DELETE FROM hold WHERE end_utc < ?", (now - 86400,))
    return out


def _ttl_days() -> int:
    from . import settings
    return settings.pending_ttl_days()


async def _loop_fn() -> None:
    await asyncio.sleep(120.0)
    while True:
        workers.beat("booking")
        try:
            await run_once()
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("booking housekeeping failed")
        await asyncio.sleep(600.0)


def start_worker() -> None:
    global _LOOP
    if _LOOP is not None and not _LOOP.done():
        return
    try:
        _LOOP = workers.supervise("booking", _loop_fn, stale_after=3600.0, critical=False)
    except RuntimeError:
        return
