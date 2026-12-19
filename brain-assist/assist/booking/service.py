# SPDX-License-Identifier: MPL-2.0
"""The booking state machine and its critical section (SPEC 952.4).

States: `pending` (waiting for the owner) -> `confirmed` | `declined` | `cancelled` | `expired`; `confirming` is the instant
between «held» and «written to the calendar» of an `auto` booking; `failed` = the calendar write did not happen.

Double booking. brain-assist is ONE process with ONE event loop and synchronous SQLite, so a write transaction must contain no
`await` (a second booking's `BEGIN IMMEDIATE` would block the loop while the first coroutine, which could release the lock,
cannot resume). The shape is therefore: take the OWNER's asyncio lock; with no transaction open read the busy set (a fresh
CalDAV read, fail closed); then one short synchronous `tx()` that re-checks overlap against the owner's holds and writes the
row (status `pending`/`confirming`: the hold now blocks everyone); release the lock; and only then, outside any lock or
transaction, write the CalDAV event. A partial unique index on `(owner, start_utc)` is the safety net.
The one race left is a direct edit of the calendar between the read and the write: CalDAV has no cross-client lock. After the
write the calendar is read once more and a different event over the same time makes the owner get a «conflict» push.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import date, datetime, time as clock, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .. import brain, notify
from ..agenda import availability as av
from ..errors import ApiError
from . import busy, mailer, rules, settings, store, texts

log = logging.getLogger("brain-assist.booking")
UTC = timezone.utc
_locks: Dict[str, asyncio.Lock] = {}


def lock_of(owner: str) -> asyncio.Lock:
    lk = _locks.get(owner)
    if lk is None:
        lk = _locks[owner] = asyncio.Lock()
    return lk


def reset() -> None:
    _locks.clear()


def err(status: int, code: str, msg: str) -> ApiError:
    return ApiError(status, code, msg)


NOT_FOUND = lambda: err(404, "booking.not_found", "not found")          # noqa: E731 - one body for every «no»


# ── reading what a person configured ────────────────────────────────────────

def profile_of(owner: str) -> Optional[sqlite3.Row]:
    return store.one("SELECT * FROM profile WHERE owner=?", (owner,))


def profile_by_handle(handle: str) -> Optional[sqlite3.Row]:
    return store.one("SELECT * FROM profile WHERE handle=? AND enabled=1", (handle,))


def type_of(owner: str, type_id: str) -> Optional[sqlite3.Row]:
    return store.one("SELECT * FROM event_type WHERE owner=? AND id=?", (owner, type_id))


def type_by_slug(owner: str, slug: str) -> Optional[sqlite3.Row]:
    return store.one("SELECT * FROM event_type WHERE owner=? AND slug=? AND active=1", (owner, slug))


def schedule_of(owner: str, schedule_id: str) -> Optional[sqlite3.Row]:
    return store.one("SELECT * FROM schedule WHERE owner=? AND id=?", (owner, schedule_id))


def rules_for(et: sqlite3.Row) -> Tuple[av.Rules, str]:
    """The availability rules of a booking type (its schedule's hours + overrides), and the schedule's zone."""
    sch = schedule_of(et["owner"], et["schedule_id"])
    if sch is None:
        raise err(409, "booking.no_schedule", "the booking type has no schedule")
    replace: Dict[date, List] = {}
    extra: Dict[date, List] = {}
    for o in store.rows("SELECT day, kind, windows FROM schedule_override WHERE schedule_id=?", (sch["id"],)):
        d = date.fromisoformat(o["day"])
        w = rules.to_windows_list(store.loads(o["windows"], []))
        (replace if o["kind"] == "replace" else extra)[d] = w
    r = av.Rules(tz=sch["tz"], weekly=rules.to_windows(store.loads(sch["weekly"], {})), duration_min=et["duration_min"],
                 step_min=et["step_min"], buffer_before_min=et["buffer_before"], buffer_after_min=et["buffer_after"],
                 min_notice_min=et["min_notice_min"], horizon_days=et["horizon_days"], max_per_day=et["max_per_day"],
                 replace=replace, extra=extra).check()
    return r, sch["tz"]


# ── slots ───────────────────────────────────────────────────────────────────

async def slots(et: sqlite3.Row, first: date, last: date, *, now: Optional[datetime] = None, fresh: bool = False,
                exclude_booking: str = "", exclude_uid: str = "") -> List[datetime]:
    """Bookable UTC starts of a type on the owner's local days first..last. Raises `Unavailable` (503) when the calendar
    cannot be read completely: no slots, never «everything free»."""
    now = now or datetime.now(UTC)
    r, tz = rules_for(et)
    owner = et["owner"]
    z0 = av.zone(tz)
    last = min(last, (now + timedelta(days=r.horizon_days)).astimezone(z0).date())      # nothing past the horizon is ever read
    if last < first:
        return []
    try:
        ext = await busy.external(owner, et, first, last, tz=tz, fresh=fresh, exclude_uid=exclude_uid)
    except busy.Unavailable:
        raise err(503, "booking.unavailable", "the calendar cannot be read right now") from None
    z = av.zone(tz)
    lo = datetime.combine(first, clock(0, 0), tzinfo=z).astimezone(UTC) - timedelta(days=1)
    hi = datetime.combine(last + timedelta(days=1), clock(0, 0), tzinfo=z).astimezone(UTC) + timedelta(days=1)
    mine = busy.own(owner, lo, hi, exclude_booking=exclude_booking)
    held = busy.per_day(owner, tz, first, last, exclude_booking=exclude_booking)
    return av.available_starts(r, ext + mine, now, first, last, per_day=held)


# ── a visitor books ─────────────────────────────────────────────────────────

def _check_answers(et: sqlite3.Row, answers: Any) -> Dict[str, str]:
    qs = store.loads(et["questions"], [])
    given = answers if isinstance(answers, dict) else {}
    out: Dict[str, str] = {}
    for q in qs:
        v = rules.clip(given.get(q["id"]), 500)
        if q.get("required") and not v:
            raise rules.bad("answers", f"«{q['label'][:40]}» is required")
        if v:
            out[q["id"]] = v
    return out


def _event_fields(b: sqlite3.Row, et: sqlite3.Row, prof: sqlite3.Row) -> Dict[str, Any]:
    """The CalDAV event of a booking: minimal on purpose. The calendar is read by the ingest, the brief and ask_brain, none of
    which treats it as untrusted, so the visitor's note, email and answers NEVER go there; the name only as a short title."""
    name = rules.clip(b["visitor_name"] or "", 60).replace("\n", " ") if et["title_mode"] == "named" else ""
    summary = f"Booking: {et['title']}" + (f" - {name}" if name else "")
    cal_owner = et["write_cal_owner"] or prof["write_cal_owner"]
    cal_name = et["write_cal_name"] or prof["write_cal_name"]
    f: Dict[str, Any] = {
        "summary": summary[:200], "start": datetime.fromtimestamp(b["start_utc"], UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": datetime.fromtimestamp(b["end_utc"], UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "description": f"booking {b['public_id'][:8]}", "uid": b["caldav_uid"] or f"bk-{b['public_id']}",
        "calendar": cal_name}
    if cal_owner:
        f["calendar_owner"] = cal_owner
    if et["location_text"]:
        f["location"] = et["location_text"]
    return f


def _view(b: sqlite3.Row) -> Dict[str, Any]:
    return {"id": b["id"], "public_id": b["public_id"], "status": b["status"],
            "start_utc": b["start_utc"], "end_utc": b["end_utc"]}


async def book(et: sqlite3.Row, start: datetime, *, name: str, email: str, note: str = "", answers: Any = None,
               visitor_tz: str = "UTC", lang: str = "en", idem_key: str = "", ip: str = "",
               invite_id: str = "", now: Optional[datetime] = None) -> Dict[str, Any]:
    """Create a booking for the exact `start` (one of the type's slots). Returns `{id, public_id, status, manage_token, ...}`.
    `manage_token` is returned on creation and kept raw for ~15 minutes (a retried submission gets the same link, a mail can embed it);
    after that only its hash is stored."""
    owner = et["owner"]
    prof = profile_of(owner)
    if prof is None or not prof["enabled"] or not et["active"]:
        raise NOT_FOUND()
    name = rules.text(name, "name", 80, required=True)
    mail = rules.email(email)
    note = rules.clip(note, 1000)
    answers = _check_answers(et, answers)
    try:
        av.zone(visitor_tz)
    except ValueError:
        visitor_tz = "UTC"
    lang = lang if lang in ("it", "en", "fr") else "en"
    idem_key = rules.clip(idem_key, 64)
    if start.tzinfo is None:
        raise rules.bad("start", "a time with a zone")
    start = start.astimezone(UTC).replace(second=0, microsecond=0)
    now = now or datetime.now(UTC)
    if idem_key:                                           # a retry of the same submission returns the same booking
        prev = store.one("SELECT * FROM booking WHERE idem_key=? AND owner=?", (idem_key, owner))
        if prev is not None:
            return {**_view(prev), "manage_token": prev["manage_token"] or ""}

    async with lock_of(owner):
        r, tz = rules_for(et)
        local = start.astimezone(av.zone(tz)).date()
        # the server recomputes the offer: the client's idea of availability is never trusted
        got = await slots(et, local, local, now=now, fresh=True)
        if start not in set(got):
            raise err(409, "booking.slot_taken", "that time is no longer available")
        end = start + timedelta(minutes=et["duration_min"])
        b0, b1 = start - timedelta(minutes=et["buffer_before"]), end + timedelta(minutes=et["buffer_after"])
        manage_token = store.new_token()
        bid = store.new_id("bk_")
        status = "confirming" if et["confirm_mode"] == "auto" else "pending"
        pii_days = prof["pii_days"] if prof["pii_days"] is not None else settings.pii_days()
        row = dict(id=bid, owner=owner, event_type_id=et["id"], public_id=store.new_token(),
                   manage_hash=store.hash_token(manage_token),
                   manage_token=manage_token,        # raw for a few minutes only (a retry, a mail link): `jobs` clears it, the hash stays
                   start_utc=int(start.timestamp()), end_utc=int(end.timestamp()),
                   block_start_utc=int(b0.timestamp()), block_end_utc=int(b1.timestamp()), status=status,
                   visitor_name=name, visitor_email=mail, visitor_note=note or None,
                   answers=store.json_dumps(answers) if answers else None, visitor_tz=visitor_tz, lang=lang,
                   caldav_uid="", idem_key=idem_key or None, invite_id=invite_id or None,
                   ip_hash=(store.salted(ip) if ip else None), created=store.now(),
                   purge_after_utc=int(end.timestamp()) + pii_days * 86400)
        row["caldav_uid"] = f"bk-{row['public_id']}"
        _insert_held(row, et, prof, r, tz, start, b0, b1)
    b = store.one("SELECT * FROM booking WHERE id=?", (bid,))
    store.audit(owner, bid, "created_" + status)
    if status == "pending":
        await _push(owner, "p_new_title", "p_new_body", et, b)
        return {**_view(b), "manage_token": manage_token}
    ok = await _write_event(b, et, prof)
    b = store.one("SELECT * FROM booking WHERE id=?", (bid,))
    if not ok:
        raise err(409, "booking.slot_taken", "that time could not be booked: please pick another")
    await _push(owner, "p_booked_title", "p_booked_body", et, b)
    await mailer.send(b, et, prof, "confirmed")
    return {**_view(b), "manage_token": manage_token}


def _insert_held(row: Dict[str, Any], et: sqlite3.Row, prof: sqlite3.Row, r: av.Rules, tz: str,
                 start: datetime, b0: datetime, b1: datetime) -> None:
    """The synchronous critical section: no `await` in here."""
    owner = row["owner"]
    max_pending = prof["max_pending"] or settings.max_pending_default()
    with store.tx() as c:
        day_ago = store.now() - 86400
        if c.execute("SELECT COUNT(*) FROM booking WHERE owner=? AND status='pending'", (owner,)).fetchone()[0] >= max_pending:
            raise err(429, "booking.too_many_pending", "too many requests are waiting for an answer")
        if c.execute("SELECT COUNT(*) FROM booking WHERE owner=? AND created>?", (owner, day_ago)).fetchone()[0] >= settings.max_new_per_day():
            raise err(429, "booking.daily_limit", "the daily limit of new bookings was reached")
        lo, hi = int(b0.timestamp()), int(b1.timestamp())
        clash = c.execute("SELECT 1 FROM booking WHERE owner=? AND status IN ('pending','confirming','confirmed') "
                          "AND block_start_utc < ? AND block_end_utc > ?", (owner, hi, lo)).fetchone()
        clash = clash or c.execute("SELECT 1 FROM hold WHERE owner=? AND start_utc < ? AND end_utc > ?", (owner, hi, lo)).fetchone()
        if clash:
            raise err(409, "booking.slot_taken", "that time is no longer available")
        if et["max_per_day"]:
            z = av.zone(tz)
            d0 = datetime.combine(start.astimezone(z).date(), clock(0, 0), tzinfo=z)
            n = c.execute("SELECT COUNT(*) FROM booking WHERE owner=? AND status IN ('pending','confirming','confirmed') "
                          "AND start_utc >= ? AND start_utc < ?",
                          (owner, int(d0.timestamp()), int((d0 + timedelta(days=1)).timestamp()))).fetchone()[0]
            if n >= et["max_per_day"]:
                raise err(409, "booking.slot_taken", "that day is full")
        if row["invite_id"]:
            used = c.execute("UPDATE invite SET uses = uses + 1 WHERE id=? AND uses < max_uses "
                             "AND (expires_utc IS NULL OR expires_utc > ?)", (row["invite_id"], store.now())).rowcount
            if not used:
                raise NOT_FOUND()
        cols = ", ".join(row)
        try:
            c.execute(f"INSERT INTO booking({cols}) VALUES({', '.join('?' * len(row))})", list(row.values()))
        except sqlite3.IntegrityError:
            raise err(409, "booking.slot_taken", "that time is no longer available") from None


# ── the calendar side ───────────────────────────────────────────────────────

async def _write_event(b: sqlite3.Row, et: sqlite3.Row, prof: sqlite3.Row) -> bool:
    """Write the CalDAV event of a held booking: `confirmed` on success, `failed` (hold released) otherwise."""
    owner = b["owner"]
    f = _event_fields(b, et, prof)
    cal_name = f.get("calendar", "")
    stray = ""
    try:
        made = await brain.calendar_create(owner, f)
        got = made.get("uid") if isinstance(made, dict) else None
        if got and got != f["uid"]:
            stray = str(got)         # an eri-brain-api older than SPEC 951 ignores `uid`: the event exists under another UID
    except ApiError as e:
        if getattr(e, "upstream_code", "") != "calendar.uid_exists":         # a retry of our own write: the event is there
            return await _failed(b, et, getattr(e, "upstream_code", "") or e.code)
    if stray:
        try:
            await brain.calendar_delete(owner, stray)
        except ApiError:
            log.warning("booking: could not remove an event written under another UID")
        return await _failed(b, et, "uid_not_honoured")
    store.run("UPDATE booking SET status='confirmed', decided=?, caldav_cal_owner=?, caldav_cal_name=? WHERE id=?",
              (store.now(), f.get("calendar_owner", ""), cal_name, b["id"]))
    store.audit(owner, b["id"], "confirmed")
    await _verify_after_write(b, et, f["uid"])
    return True


async def _failed(b: sqlite3.Row, et: sqlite3.Row, why: str) -> bool:
    """The slot is released and the idempotency key too (a retry must be able to try again)."""
    store.run("UPDATE booking SET status='failed', decided=?, idem_key=NULL WHERE id=?", (store.now(), b["id"]))
    store.audit(b["owner"], b["id"], "calendar_write_failed:" + why[:40])
    await _push(b["owner"], "p_failed_title", "p_failed_body", et, b)
    return False


async def _verify_after_write(b: sqlite3.Row, et: sqlite3.Row, uid: str) -> None:
    """One more read after the write: a DIFFERENT event over the same time (someone edited the calendar between our read and
    our write) is not undone, the owner is told."""
    try:
        r, tz = rules_for(et)
        local = datetime.fromtimestamp(b["start_utc"], UTC).astimezone(av.zone(tz)).date()
        ext = await busy.external(et["owner"], et, local, local, tz=tz, fresh=True, exclude_uid=uid)
    except Exception:  # noqa: BLE001 - best effort
        return
    a, z = datetime.fromtimestamp(b["start_utc"], UTC), datetime.fromtimestamp(b["end_utc"], UTC)
    if any(x < z and y > a for x, y in ext):
        store.audit(et["owner"], b["id"], "conflict_after_write")
        await _push(et["owner"], "p_conflict_title", "p_conflict_body", et, b)


async def _delete_event(b: sqlite3.Row) -> None:
    if not b["caldav_uid"] or b["status"] not in ("confirmed", "confirming"):
        return
    try:
        await brain.calendar_delete(b["owner"], b["caldav_uid"])
    except ApiError as e:
        if e.code != "not_found":
            log.warning("booking: calendar event not deleted (%s)", e.code)


async def _push(owner: str, title_key: str, body_key: str, et: sqlite3.Row, b: sqlite3.Row) -> None:
    """The owner's push: the type and the time, never anything the visitor typed."""
    try:
        sch = schedule_of(owner, et["schedule_id"])
        tz = sch["tz"] if sch else "UTC"
        when = datetime.fromtimestamp(b["start_utc"], UTC).astimezone(av.zone(tz)).strftime("%Y-%m-%d %H:%M")
        lang = settings.default_lang()
        await notify.notify(owner, {"title": texts.t(title_key, lang), "body": texts.t(body_key, lang, title=et["title"], when=when),
                                    "category": "message", "deep_link": "brain://booking"}, source="booking:event")
    except Exception:  # noqa: BLE001 - a push must never break a booking
        log.warning("booking: owner push failed")


# ── the owner decides ───────────────────────────────────────────────────────

def _booking_of(owner: str, booking_id: str) -> sqlite3.Row:
    b = store.one("SELECT * FROM booking WHERE owner=? AND id=?", (owner, booking_id))
    if b is None:
        raise NOT_FOUND()
    return b


def _terminal(owner: str, b: sqlite3.Row, status: str, reason: str) -> None:
    prof = profile_of(owner)
    days = prof["pii_days"] if prof is not None and prof["pii_days"] is not None else settings.pii_days()
    purge = min(b["purge_after_utc"] or 1 << 60, store.now() + days * 86400)
    store.run("UPDATE booking SET status=?, decided=?, cancel_reason=?, purge_after_utc=? WHERE id=?",
              (status, store.now(), rules.clip(reason, 200), purge, b["id"]))


async def approve(owner: str, booking_id: str, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    b = _booking_of(owner, booking_id)
    if b["status"] != "pending":
        raise err(409, "booking.wrong_state", f"the request is {b['status']}")
    et, prof = type_of(owner, b["event_type_id"]), profile_of(owner)
    if et is None or prof is None:
        raise NOT_FOUND()
    async with lock_of(owner):
        # time has passed since the request: re-check that the calendar did not get something else at that time
        r, tz = rules_for(et)
        local = datetime.fromtimestamp(b["start_utc"], UTC).astimezone(av.zone(tz)).date()
        try:
            ext = await busy.external(owner, et, local, local, tz=tz, fresh=True)
        except busy.Unavailable:
            raise err(503, "booking.unavailable", "the calendar cannot be read right now") from None
        a, z = datetime.fromtimestamp(b["start_utc"], UTC), datetime.fromtimestamp(b["end_utc"], UTC)
        if any(x < z and y > a for x, y in ext):
            raise err(409, "booking.conflict", "something else is in the calendar at that time")
        if datetime.now(UTC) >= z:
            raise err(409, "booking.past", "that time has passed")
        if not store.run("UPDATE booking SET status='confirming' WHERE id=? AND status='pending'", (b["id"],)):
            raise err(409, "booking.wrong_state", "the request changed")
    b = store.one("SELECT * FROM booking WHERE id=?", (b["id"],))
    if not await _write_event(b, et, prof):
        raise err(502, "booking.calendar_write_failed", "the event could not be written to the calendar")
    b = store.one("SELECT * FROM booking WHERE id=?", (b["id"],))
    await mailer.send(b, et, prof, "confirmed")
    return _view(b)


async def decline(owner: str, booking_id: str, reason: str = "") -> Dict[str, Any]:
    b = _booking_of(owner, booking_id)
    if b["status"] != "pending":
        raise err(409, "booking.wrong_state", f"the request is {b['status']}")
    _terminal(owner, b, "declined", reason)
    store.audit(owner, b["id"], "declined")
    b = store.one("SELECT * FROM booking WHERE id=?", (b["id"],))
    et, prof = type_of(owner, b["event_type_id"]), profile_of(owner)
    if et is not None and prof is not None:
        await mailer.send(b, et, prof, "declined")
    return _view(b)


async def cancel(owner: str, booking_id: str, reason: str = "", *, by: str = "owner") -> Dict[str, Any]:
    b = _booking_of(owner, booking_id)
    if b["status"] not in ("pending", "confirmed"):
        raise err(409, "booking.wrong_state", f"the booking is {b['status']}")
    await _delete_event(b)
    _terminal(owner, b, "cancelled", reason or by)
    store.audit(owner, b["id"], f"cancelled_by_{by}")
    b = store.one("SELECT * FROM booking WHERE id=?", (b["id"],))
    et, prof = type_of(owner, b["event_type_id"]), profile_of(owner)
    if et is not None and prof is not None:
        if by == "visitor":
            await _push(owner, "p_cancel_title", "p_cancel_body", et, b)
        await mailer.send(b, et, prof, "cancelled")
    return _view(b)


# ── a visitor manages their own booking ─────────────────────────────────────

def by_token(token: str) -> sqlite3.Row:
    """The booking a manage token belongs to (looked up by its hash). The same 404 for a wrong, malformed or erased token."""
    t = (token or "").strip()
    if not (16 <= len(t) <= 64) or not all(ch in "0123456789abcdef" for ch in t):
        raise NOT_FOUND()
    h = store.hash_token(t)
    b = store.one("SELECT * FROM booking WHERE manage_hash=?", (h,))
    if b is None or not store.same(b["manage_hash"], h):
        raise NOT_FOUND()
    return b


async def visitor_cancel(token: str) -> Dict[str, Any]:
    b = by_token(token)
    return await cancel(b["owner"], b["id"], "", by="visitor")


async def reschedule(token: str, new_start: datetime, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Move a booking of an `auto` type to another offered time, once. A `manual` type asks the visitor to cancel and book again."""
    b = by_token(token)
    owner = b["owner"]
    et, prof = type_of(owner, b["event_type_id"]), profile_of(owner)
    if et is None or prof is None or b["status"] != "confirmed" or et["confirm_mode"] != "auto":
        raise err(409, "booking.wrong_state", "this booking cannot be moved")
    if b["reschedules"] >= 1:
        raise err(409, "booking.already_moved", "a booking can be moved once")
    now = now or datetime.now(UTC)
    if datetime.fromtimestamp(b["start_utc"], UTC) - now < timedelta(minutes=et["min_notice_min"]):
        raise err(409, "booking.too_late", "it is too close to the start to move it")
    new_start = new_start.astimezone(UTC).replace(second=0, microsecond=0)
    async with lock_of(owner):
        r, tz = rules_for(et)
        local = new_start.astimezone(av.zone(tz)).date()
        got = await slots(et, local, local, now=now, fresh=True, exclude_booking=b["id"], exclude_uid=b["caldav_uid"])
        if new_start not in set(got):
            raise err(409, "booking.slot_taken", "that time is no longer available")
        end = new_start + timedelta(minutes=et["duration_min"])
        b0, b1 = new_start - timedelta(minutes=et["buffer_before"]), end + timedelta(minutes=et["buffer_after"])
        with store.tx() as c:
            clash = c.execute("SELECT 1 FROM booking WHERE owner=? AND id<>? AND status IN ('pending','confirming','confirmed') "
                              "AND block_start_utc < ? AND block_end_utc > ?",
                              (owner, b["id"], int(b1.timestamp()), int(b0.timestamp()))).fetchone()
            if clash:
                raise err(409, "booking.slot_taken", "that time is no longer available")
            c.execute("UPDATE booking SET start_utc=?, end_utc=?, block_start_utc=?, block_end_utc=?, "
                      "ics_sequence=ics_sequence+1, reschedules=reschedules+1, purge_after_utc=? WHERE id=?",
                      (int(new_start.timestamp()), int(end.timestamp()), int(b0.timestamp()), int(b1.timestamp()),
                       int(end.timestamp()) + (prof["pii_days"] if prof["pii_days"] is not None else settings.pii_days()) * 86400,
                       b["id"]))
    try:
        await brain.calendar_update(owner, b["caldav_uid"], {
            "start": new_start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")})
    except ApiError:
        # the calendar did not follow: put the booking back where the calendar still has it
        store.run("UPDATE booking SET start_utc=?, end_utc=?, block_start_utc=?, block_end_utc=?, "
                  "ics_sequence=ics_sequence-1, reschedules=reschedules-1 WHERE id=?",
                  (b["start_utc"], b["end_utc"], b["block_start_utc"], b["block_end_utc"], b["id"]))
        raise err(502, "booking.calendar_write_failed", "the booking could not be moved") from None
    store.audit(owner, b["id"], "rescheduled")
    return _view(store.one("SELECT * FROM booking WHERE id=?", (b["id"],)))


async def forget(token: str) -> Dict[str, Any]:
    """The visitor deletes their data now: the booking is cancelled (if it was live) and every visitor field is erased."""
    b = by_token(token)
    owner = b["owner"]
    if b["status"] in ("pending", "confirmed"):
        await cancel(owner, b["id"], "", by="visitor")
        b = store.one("SELECT * FROM booking WHERE id=?", (b["id"],))
    await purge_booking(b)
    return {"status": "purged"}


async def purge_booking(b: sqlite3.Row) -> None:
    """Erase every visitor field of one booking and make its event title generic. The row stays (times only)."""
    et = type_of(b["owner"], b["event_type_id"])
    if b["caldav_uid"] and b["status"] == "confirmed" and et is not None and et["title_mode"] == "named":
        try:
            await brain.calendar_update(b["owner"], b["caldav_uid"], {"summary": f"Booking: {et['title']}"[:200]})
        except ApiError:
            pass
    store.run("UPDATE booking SET visitor_name=NULL, visitor_email=NULL, visitor_note=NULL, answers=NULL, ip_hash=NULL, "
              "manage_token=NULL, manage_hash=?, purge_after_utc=NULL WHERE id=?", ("x" + store.new_token(), b["id"]))
    store.audit(b["owner"], b["id"], "purged")
