# SPDX-License-Identifier: MPL-2.0
"""The durable scheduler of the composer cards (ERI Mail M5, contract §3 «send later», §3 retry and `unknown` resolution).

The queue is the card table itself (`mail_card`, SQLite, survives a restart): a `scheduled` row has `due_utc`; a `failed` row
that may come back has `retry_at`; an `unknown` row is looked at again through the provider's own sent index. `tick()` is one
pass with an injectable clock; `start_scheduler()` runs it every few seconds under `workers.supervise`.

What this module can NOT do: mint the proof of a person's click. It only moves a row to `sending` (the atomic claim: two workers
cannot both win) and calls `mail_card.dispatch`, which mints the proof itself for a row that reached `scheduled` through the
nonce-checked, person-session-only `mail_card.send`. An agent can create a draft card and nothing else.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import himalaya, idempotency, mail_card, workers
from .errors import ApiError
from .mailclient.send import factory as _senders
from .mailclient.send import message_id_for
from .mailclient.send import switch as _switch

log = logging.getLogger("brain-assist.mail_outbox")
EVERY_S = 5.0
PRESETS = ("later_today", "tomorrow", "weekend", "next_week")


def resolve_when(when: Dict[str, Any], now: float) -> Tuple[float, str]:
    """(due epoch seconds UTC, tz name). `when`: `{at: epoch s, tz?}` or `{preset, tz}`. Presets are resolved in the person's
    zone now, DST-correct: an ambiguous local time takes its first occurrence, a non-existent one shifts forward."""
    tzn = str(when.get("tz") or "UTC")[:64]
    try:
        tz = ZoneInfo(tzn)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ApiError(422, "mail.bad_time", "unknown time zone")
    preset = str(when.get("preset") or "")
    if preset:
        due = _preset(preset, now, tz)
    else:
        at = when.get("at")
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            raise ApiError(422, "mail.bad_time", "give `at` (seconds since 1970, UTC) or a preset")
        due = float(at)
    if due <= now + 1:
        raise ApiError(422, "mail.bad_time", "that time is already past")
    if due > now + mail_card.MAX_HORIZON_S:
        raise ApiError(422, "mail.bad_time", "at most one year ahead")
    return due, tzn


def _local(tz: ZoneInfo, naive: datetime) -> float:
    """A wall-clock time in `tz` as UTC seconds. A time that does not exist (spring forward) shifts forward by the gap; an
    ambiguous one (autumn back) is the FIRST occurrence (`fold=0`)."""
    return naive.replace(tzinfo=tz, fold=0).timestamp()      # zoneinfo does both: the gap moves forward, fold=0 is the first


def _preset(name: str, now: float, tz: ZoneInfo) -> float:
    n = datetime.fromtimestamp(now, tz)
    if name == "later_today":
        t = n.replace(hour=18, minute=0, second=0, microsecond=0, tzinfo=None)
        if _local(tz, t) <= now + 60:
            t = t + timedelta(days=1)
    elif name == "tomorrow":
        t = (n + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0, tzinfo=None)
    elif name == "weekend":
        days = (5 - n.weekday()) % 7 or 7
        t = (n + timedelta(days=days)).replace(hour=9, minute=0, second=0, microsecond=0, tzinfo=None)
    elif name == "next_week":
        days = (7 - n.weekday()) % 7 or 7
        t = (n + timedelta(days=days)).replace(hour=8, minute=0, second=0, microsecond=0, tzinfo=None)
    else:
        raise ApiError(422, "mail.bad_time", "unknown preset")
    return _local(tz, t)


# ── the pass ────────────────────────────────────────────────────────────────

def _rows(sql: str, args: Tuple[Any, ...]) -> list:
    c = mail_card._db()
    try:
        return list(c.execute(sql, args).fetchall())
    finally:
        c.close()


def _claim(card_id: str, frm: str, now: float, extra_where: str = "", args: Tuple[Any, ...] = ()) -> Optional[int]:
    """The atomic claim: ONE conditional UPDATE moves the row to `sending` with a window of 0, a new attempt and a lease. A
    second worker (or a second tick) finds the state changed and gets None. Returns the attempt number it now owns."""
    c = mail_card._db()
    try:
        n = c.execute(f"UPDATE mail_cards SET state='sending', attempt=attempt+1, send_at=?, lease_until=?, retry_at=NULL, "
                      f"result='', updated=? WHERE id=? AND state=? {extra_where}",
                      (now, now + mail_card.LEASE_S, now, card_id, frm, *args)).rowcount
        if not n:
            return None
        return int(c.execute("SELECT attempt FROM mail_cards WHERE id=?", (card_id,)).fetchone()[0])
    finally:
        c.close()


async def _acc_of(person: str, name: str) -> Optional[himalaya.Account]:
    return next((a for a in await mail_card.person_boxes(person) if a.name == name), None)


async def tick(now: Optional[float] = None) -> Dict[str, int]:
    """One pass: due scheduled sends, automatic retries, stuck leases, `unknown` resolution. Idempotent and safe to run from
    two workers. Returns counts (never a name or an address)."""
    now = now if now is not None else mail_card._now()
    done = {"sent_due": 0, "retried": 0, "expired": 0, "resolved": 0}
    # 1. a dispatch whose lease ran out (the worker died, the provider hung): it may have gone out
    c = mail_card._db()
    try:
        done["expired"] = c.execute("UPDATE mail_cards SET state='unknown', lease_until=NULL, retry_at=?, updated=?, "
                                    "result='It may have gone out, check the Sent folder.' "
                                    "WHERE state='dispatching' AND lease_until IS NOT NULL AND lease_until<?",
                                    (now + mail_card.SETTLE_S, now, now)).rowcount
    finally:
        c.close()
    # 2. due scheduled sends (window 0)
    for r in _rows("SELECT id, person, account FROM mail_cards WHERE state='scheduled' AND due_utc<=? ORDER BY due_utc LIMIT 20", (now,)):
        acc = await _acc_of(r["person"], r["account"])
        if _switch.mode(acc) == _switch.OFF:
            continue                                    # held: stays scheduled, goes out when sending is switched on
        attempt = _claim(r["id"], "scheduled", now, "AND due_utc<=?", (now,))
        if attempt is not None:
            await mail_card.dispatch(r["id"], attempt)
            done["sent_due"] += 1
    # 3. automatic retry of a send the provider refused before accepting anything (`not_sent` + retryable)
    for r in _rows("SELECT id, person, account FROM mail_cards WHERE state='failed' AND retry_at IS NOT NULL AND retry_at<=? "
                   "ORDER BY retry_at LIMIT 20", (now,)):
        acc = await _acc_of(r["person"], r["account"])
        if _switch.mode(acc) == _switch.OFF:
            continue
        attempt = _claim(r["id"], "failed", now, "AND retry_at IS NOT NULL AND retry_at<=?", (now,))
        if attempt is not None:
            await mail_card.dispatch(r["id"], attempt)
            done["retried"] += 1
    # 4. `unknown`: ask the provider, never before the settle time
    for r in _rows("SELECT * FROM mail_cards WHERE state='unknown' AND retry_at IS NOT NULL AND retry_at<=? "
                   "ORDER BY retry_at LIMIT 20", (now,)):
        if await _resolve_unknown(r, now):
            done["resolved"] += 1
    return done


async def _resolve_unknown(r: Any, now: float) -> bool:
    acc = await _acc_of(r["person"], r["account"])
    nxt = now + mail_card.UNKNOWN_RECHECK_S
    if acc is None:
        _later(r["id"], nxt)
        return False
    sender = _senders.sender_for(r["person"], acc)
    try:
        found = await sender.find_sent(acc, message_id_for(acc, r["id"], r["attempt"]))
    except Exception:  # noqa: BLE001 — a lookup problem is «cannot tell»
        found = None
    if found is True:
        _settle_key(r, idempotency.DONE)
        _set_state(r["id"], r["attempt"], "sent", "Confirmed in the Sent folder.", None, now)
        return True
    if found is False and not r["resolved"] and _switch.mode(acc) != _switch.OFF:
        # not in Sent after the settle time: the SAME attempt (same Message-ID) is offered ONE more time
        _settle_key(r, idempotency.FAILED)
        c = mail_card._db()
        try:
            n = c.execute("UPDATE mail_cards SET state='sending', send_at=?, lease_until=?, retry_at=NULL, resolved=1, updated=?, "
                          "result='' WHERE id=? AND attempt=? AND state='unknown'", (now, now + mail_card.LEASE_S, now, r["id"], r["attempt"])).rowcount
        finally:
            c.close()
        if n:
            await mail_card.dispatch(r["id"], r["attempt"])
            return True
    _later(r["id"], nxt)                                  # cannot tell: stays `unknown`, the person decides
    return False


def _settle_key(r: Any, status: str) -> None:
    key = idempotency.derive(r["person"], f"{r['id']}:{r['attempt']}", "mail_card_send", {})
    idempotency.settle(key, status)


def _later(card_id: str, at: float) -> None:
    c = mail_card._db()
    try:
        c.execute("UPDATE mail_cards SET retry_at=? WHERE id=? AND state='unknown'", (at, card_id))
    finally:
        c.close()


def _set_state(card_id: str, attempt: int, state: str, result: str, retry_at: Optional[float], now: float) -> None:
    c = mail_card._db()
    try:
        c.execute("UPDATE mail_cards SET state=?, result=?, retry_at=?, updated=? WHERE id=? AND attempt=? AND state='unknown'",
                  (state, result[:300], retry_at, now, card_id, attempt))
    finally:
        c.close()


# ── the loop ────────────────────────────────────────────────────────────────

_LOOP: Optional["asyncio.Task[None]"] = None


async def _loop() -> None:
    while True:
        workers.beat("mail_scheduler")
        try:
            await tick()
        except Exception:  # noqa: BLE001 — the loop must outlive one bad pass
            log.exception("mail scheduler pass failed")
        await asyncio.sleep(EVERY_S)


def start_scheduler() -> None:
    """Idempotent. Called at startup and when the first message is scheduled (the card store may not exist before)."""
    global _LOOP
    if _LOOP is not None and not _LOOP.done():
        return
    try:
        _LOOP = workers.supervise("mail_scheduler", _loop, stale_after=EVERY_S * 12, critical=False)
    except RuntimeError:                              # no running loop (a sync caller): the next start will do
        return


async def stop_scheduler() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None
