# SPDX-License-Identifier: MPL-2.0
"""The «booking confirmation» send source (SPEC 952.8, ADR 0012): the only mail ERI sends to a person who is not its user.

A booking type may name one of the owner's already linked mailboxes as its sender. When a booking of that type is
confirmed, declined or cancelled, the visitor gets ONE fixed-template mail from that mailbox. What makes this different from
a spam relay, in the order the checks run:

1. **Opt-in per type.** No sender chosen = no mail, ever. A kill switch (`BOOKING_MAIL`) and a missing public URL also stop it.
2. **Only the stored address.** The recipient is the address the visitor typed into the form of a booking that EXISTS (it
   passed `rules.email`: one plain address, no list, no display name). No route, tool or argument takes an address to mail.
3. **Fixed templates.** Subject and body are built from texts of ours and values the OWNER wrote (title, place, display
   name) plus times and URLs we computed. Nothing the visitor typed (name, note, answers) is ever in a mail.
4. **Transport lock.** `himalaya.mint_booking_authority(person, mailbox, to)` seals the one recipient; `send_raw` refuses any
   message with another recipient, a Cc/Bcc, a Reply-To, or a mailbox that is not the person's own. This module is the
   only caller of that primitive (AST test).
5. **Hard caps**, counted in the store and so surviving a restart: per recipient per day, per owner per day, per instance per
   day, and one mail per (booking, kind). Over a cap the mail is skipped, never queued.
6. **Manual-confirmation types send nothing on receipt.** An unverified address gets a mail only after the owner decided
   (approve/decline) — the owner's click is the consent — or when the owner chose `auto` and the booking is confirmed.
7. **Audit.** Every attempt is a row of `mail_log` (a salted hash of the recipient, never the address) and an `audit` event.

Failures never block a booking: the page already told the visitor the truth, the mail is a courtesy.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from .. import himalaya, mailboxes
from ..agenda import ics
from . import settings, store, texts

log = logging.getLogger("brain-assist.booking")
UTC = timezone.utc
KINDS = ("confirmed", "declined", "cancelled")
DAY = 86400


def _when(start: int, tz: str, lang: str) -> str:
    try:
        z = ZoneInfo(tz)
    except Exception:  # noqa: BLE001
        z = UTC
    d = datetime.fromtimestamp(start, UTC).astimezone(z)
    return f"{d:%Y-%m-%d %H:%M} ({z.key if hasattr(z, 'key') else 'UTC'})"


def manage_url(token: str) -> str:
    base = settings.public_base_url()
    return f"{base}/b/m/{token}" if base and token else ""


def type_url(handle: str, slug: str) -> str:
    base = settings.public_base_url()
    return f"{base}/b/{handle}/{slug}" if base else ""


def _within_caps(owner: str, to_hash: str, now: int) -> str:
    """"" when a mail may go; else the cap that stopped it."""
    since = now - DAY
    with store.db() as c:
        per_to = c.execute("SELECT COUNT(*) FROM mail_log WHERE to_hash=? AND ts>?", (to_hash, since)).fetchone()[0]
        per_owner = c.execute("SELECT COUNT(*) FROM mail_log WHERE owner=? AND ts>?", (owner, since)).fetchone()[0]
        total = c.execute("SELECT COUNT(*) FROM mail_log WHERE ts>?", (since,)).fetchone()[0]
    if per_to >= settings.mail_per_recipient_day():
        return "recipient_cap"
    if per_owner >= settings.mail_per_owner_day():
        return "owner_cap"
    if total >= settings.mail_global_day():
        return "global_cap"
    return ""


def _claim(owner: str, booking_id: str, kind: str, to_hash: str, now: int) -> bool:
    """One mail per (booking, kind): the row is written BEFORE sending, so a crash or a retry cannot send twice."""
    try:
        with store.db() as c:
            c.execute("INSERT INTO mail_log(ts, owner, booking_id, kind, to_hash, ok) VALUES(?,?,?,?,?,0)",
                      (now, owner, booking_id, kind, to_hash))
        return True
    except sqlite3.IntegrityError:
        return False


def _done(booking_id: str, kind: str, ok: bool) -> None:
    store.run("UPDATE mail_log SET ok=? WHERE booking_id=? AND kind=?", (1 if ok else 0, booking_id, kind))


async def send(b: Any, et: Any, profile: Any, kind: str) -> str:
    """Send the visitor mail of `kind` for booking row `b`. Returns `sent` or `skipped:<why>` or `failed:<why>`. Never raises."""
    try:
        return await _send(b, et, profile, kind)
    except Exception as e:  # noqa: BLE001 - a courtesy mail must never break the state machine
        log.warning("booking mail failed (%s)", type(e).__name__)
        return f"failed:{type(e).__name__}"


async def _send(b: Any, et: Any, profile: Any, kind: str) -> str:
    owner = b["owner"]
    if kind not in KINDS:
        return "skipped:kind"
    if not settings.mail_enabled():
        return "skipped:disabled"
    sender = (et["sender_account"] or "").strip()
    if not sender:
        return "skipped:no_sender"                                   # opt-in per type
    to = b["visitor_email"]
    if not to:
        return "skipped:purged"
    try:
        to = _valid(to)
    except ValueError:
        return "skipped:address"
    if not settings.public_base_url():
        return "skipped:no_public_url"
    now = store.now()
    to_hash = store.salted(to)
    cap = _within_caps(owner, to_hash, now)
    if cap:
        store.audit(owner, b["id"], f"mail_skipped_{cap}")
        return f"skipped:{cap}"
    boxes = await mailboxes.for_user(owner, twins=True)      # the IMAP twin of a Gmail address is the one that can send
    acc = next((a for a in boxes if a.name == sender and a.source != "google"
                and (not a.owner or a.owner.strip().lower() == owner)), None)
    if acc is None or not acc.email:
        store.audit(owner, b["id"], "mail_skipped_sender_missing")
        return "skipped:sender_missing"
    if not _claim(owner, b["id"], kind, to_hash, now):
        return "skipped:already"
    lang = b["lang"] if b["lang"] in texts.T["minutes"] else "en"
    title = et["title"]
    values = dict(title=title, when=_when(b["start_utc"], b["visitor_tz"], lang),
                  where=(et["location_text"] or "-"), name=(profile["display_name"] or profile["handle"]),
                  url=manage_url(b["manage_token"] or "") if kind == "confirmed" else type_url(profile["handle"], et["slug"]))
    subject = texts.t(f"m_subject_{kind}", lang, title=title)[:200]
    body = texts.t(f"m_{kind}", lang, **values)
    files = []
    if kind == "confirmed":
        files.append(("booking.ics", ics.event_ics(
            uid=b["caldav_uid"] or f"bk-{b['public_id']}", summary=title, sequence=b["ics_sequence"],
            start=datetime.fromtimestamp(b["start_utc"], UTC), end=datetime.fromtimestamp(b["end_utc"], UTC),
            location=et["location_text"] or "", url=manage_url(b["manage_token"] or "")).encode("utf-8")))
    msg = himalaya.build_message(acc, [to], subject, body, auto_reply=True, files=files)
    try:
        await himalaya.send_raw(acc, msg, authority=himalaya.mint_booking_authority(owner, acc.name, to))
    except himalaya.SentButNotSaved:
        _done(b["id"], kind, True)                                   # delivered; only the copy in «Sent» failed
        store.audit(owner, b["id"], f"mail_{kind}_sent")
        return "sent"
    except himalaya.MailError as e:
        _done(b["id"], kind, False)
        store.audit(owner, b["id"], f"mail_{kind}_failed")
        log.info("booking mail refused or failed: %s", str(e)[:80])
        return "failed:mail"
    _done(b["id"], kind, True)
    store.audit(owner, b["id"], f"mail_{kind}_sent")
    return "sent"


def _valid(addr: str) -> str:
    from . import rules
    from ..errors import ApiError
    try:
        return rules.email(addr)
    except ApiError:
        raise ValueError("address") from None
