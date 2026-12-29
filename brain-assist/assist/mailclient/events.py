# SPDX-License-Identifier: MPL-2.0
"""Events of ERI Mail: what an open client hears (`GET /v1/mail/events`, server-sent events) and what a closed app is told through
`notify()` (ERI Mail M3, roadmap §5.7). OFF unless `MAIL_EVENTS_ENABLED` is on; pushes are a second switch, `MAIL_NOTIFY_NEW`.

The sync that sees the news and the process that serves the stream are not always the same process (the worker syncs, the chat
process serves), so an event is a row in the mailbox's own `meta.db`: `event(seq, ts, kind, n)`. The stream tails those rows
with a cursor per mailbox (`Last-Event-ID` carries all of them). Rows hold counts only, never a subject, a sender or an id, and the
table is cut to the newest `KEEP` rows on every write. Kinds: `new_mail`, `changed` (the store moved: `n` is its version),
`needs_reauth`. One more kind is not a row: `mailboxes_changed` is made by the stream itself when the SET of the person's mailboxes
(an address added or removed, a name or an alias changed) differs from the one it saw a minute ago; it carries the new count only, and
a client answers it by reading `GET /v1/mail/mailboxes` again. Nothing about a mailbox travels on the stream.

`new_mail` is announced only for what an INCREMENTAL sync brought into the Inbox: unread, not sent by the person, not older than
`MAIL_NEW_MAIL_MAX_AGE_H` (48). A first fill, a reset re-listing and a backfill never announce anything, so a UIDVALIDITY change
or a dropped Gmail history cannot push a whole window. The push carries no subject or sender, goes out as one message per sync
pass with a count, and is held during the person's quiet hours (the digest's) and sent as one summary after them.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from urllib.parse import quote
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Sequence

log = logging.getLogger("brain-assist.mailclient.events")

_TRUE = ("1", "true", "yes", "on")
KEEP = 200
KINDS = ("new_mail", "changed", "needs_reauth")
_DDL = "CREATE TABLE IF NOT EXISTS event (seq INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0)"


def enabled() -> bool:
    return (os.getenv("MAIL_EVENTS_ENABLED") or "").strip().lower() in _TRUE


def notify_enabled() -> bool:
    return enabled() and (os.getenv("MAIL_NOTIFY_NEW") or "").strip().lower() in _TRUE


def max_age_s() -> float:
    try:
        return max(60.0, float(os.getenv("MAIL_NEW_MAIL_MAX_AGE_H") or 48) * 3600.0)
    except ValueError:
        return 48 * 3600.0


# ── the log, in each mailbox's meta.db ──────────────────────────────────────

def _ensure(st: Any) -> None:
    if not getattr(st, "_events_ready", False):
        st.meta.execute(_DDL)
        st.meta.commit()
        st._events_ready = True


def record(st: Any, kind: str, n: int = 0) -> int:
    """Append one event (counts only) and cut the log. Returns its `seq`. Never raises for a store problem."""
    if kind not in KINDS:
        raise ValueError(kind)
    try:
        _ensure(st)
        cur = st.meta.execute("INSERT INTO event(ts, kind, n) VALUES (?,?,?)", (int(time.time()), kind, int(n)))
        seq = int(cur.lastrowid)
        st.meta.execute("DELETE FROM event WHERE seq <= ?", (seq - KEEP,))
        st.meta.commit()
        return seq
    except Exception as e:  # noqa: BLE001 - a log must never fail a sync
        log.info("mail events: not recorded (%s)", type(e).__name__)
        return 0


def since(st: Any, seq: int, limit: int = 100) -> List[Dict[str, Any]]:
    _ensure(st)
    return [{"seq": r["seq"], "ts": r["ts"], "kind": r["kind"], "n": r["n"]}
            for r in st.meta.execute("SELECT seq, ts, kind, n FROM event WHERE seq > ? ORDER BY seq LIMIT ?", (int(seq), int(limit)))]


def last_seq(st: Any) -> int:
    _ensure(st)
    r = st.meta.execute("SELECT COALESCE(MAX(seq), 0) FROM event").fetchone()
    return int(r[0])


def fresh_unread(st: Any, mids: Sequence[str], now: Optional[float] = None) -> int:
    """How many of these ids are unread messages in the Inbox that the person did not send and that are recent."""
    mids = list(dict.fromkeys(mids))[:2000]
    if not mids:
        return 0
    floor = int((now if now is not None else time.time()) - max_age_s())
    q = ("SELECT COUNT(*) FROM message m JOIN membership ms ON ms.row = m.row WHERE ms.container = 'INBOX' AND m.seen = 0 "
         "AND m.own = 0 AND m.date >= ? AND m.mid IN (%s)" % ",".join("?" * len(mids)))
    return int(st.meta.execute(q, [floor] + mids).fetchone()[0])


# ── quiet hours and the push ────────────────────────────────────────────────

def in_quiet(user: str, now: Optional[float] = None) -> bool:
    """The person's quiet hours are the digest's (`notify_policy`): the same two times they already set for everything else."""
    from .. import notify, notify_digest, notify_policy
    cfg = notify_policy.settings(notify.user_section(user, "digest"))
    loc = notify_digest._local(now if now is not None else time.time(), cfg["tz"])
    return notify_policy.in_quiet(loc.hour * 60 + loc.minute, cfg["quiet"])


async def announce(box: Any, st: Any, added_ids: Sequence[str], now: Optional[float] = None) -> Dict[str, Any]:
    """After an incremental sync pass: record `new_mail` and push. Idempotent per pass (the dedupe key is the event's seq)."""
    if not enabled():
        return {"state": "off"}
    n = await asyncio.to_thread(fresh_unread, st, added_ids, now)
    seq = await asyncio.to_thread(record, st, "new_mail", n) if n else 0
    held = int(st.get_state("new_mail_held", "0") or 0)
    # The mail filter's gate (off unless MAIL_FILTER_ENABLED; in shadow it only COUNTS what it would silence). The event above stays
    # whole: an open client refreshes on it. Only the push is cut, and only once the person flipped `live_notify` for this mailbox.
    push_n = n
    if n:
        from .filtering import runtime as _filter
        if _filter.enabled():
            push_n = await asyncio.to_thread(fresh_unread, st, await _filter.notify_ids(box, st, list(added_ids)), now)
    if not notify_enabled():
        return {"state": "recorded", "n": n}
    total = held + push_n
    if not total:
        return {"state": "none"}
    if in_quiet(box.user, now):
        st.set_state(new_mail_held=str(total))
        return {"state": "held", "n": total}
    st.set_state(new_mail_held="0")
    from .. import notify
    word = "mail" if total == 1 else "mails"
    # a count and an opaque mailbox id (so the phone groups per mailbox and builds the preview ITSELF from its own sync): no sender, no subject, no mailbox name (a lock screen or a notification log may show it). It goes to
    # ERI Mail ONLY: with no ERI Mail registered nothing is sent (no fallback to Second Brain: each app owns its notifications).
    await notify.notify(box.user, {"title": "New mail", "body": f"{total} new {word}", "deep_link": "brain://mail?mailbox=" + quote(str(box.id), safe="")},
                        category="message", source="mail:new_mail", app="mail", fallback=False, app_fallback=False, immediate=True,
                        dedupe_key=f"mail:new:{box.id}:{seq or int(now or time.time())}")
    return {"state": "sent", "n": total}


# ── the stream ──────────────────────────────────────────────────────────────

def encode_id(seqs: Dict[str, int]) -> str:
    return base64.urlsafe_b64encode(json.dumps(seqs, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_id(v: Optional[str]) -> Optional[Dict[str, int]]:
    if not v:
        return None
    try:
        d = json.loads(base64.urlsafe_b64decode(v + "=" * (-len(v) % 4)))
        return {str(k): int(x) for k, x in d.items()} if isinstance(d, dict) else None
    except (ValueError, TypeError):
        return None


def frame(event: str, data: Dict[str, Any], eid: str = "") -> str:
    return (f"id: {eid}\n" if eid else "") + f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def stream(person: str, stores: Callable[[], Awaitable[Dict[str, Any]]], last: Optional[Dict[str, int]], *,
                 gone: Callable[[], Awaitable[bool]], poll_s: float = 1.0, heartbeat_s: float = 15.0,
                 max_polls: Optional[int] = None, signature: Optional[Callable[[], Awaitable[Any]]] = None, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic) -> AsyncIterator[str]:
    """The SSE frames of one person. `stores()` returns `{mailbox id: store}` of the mailboxes that already have one (it is asked
    again every poll, so a mailbox opened later joins). Without `last` the stream starts at «now» (no replay); with it, every
    event after each mailbox's own cursor is replayed first. A comment line every `heartbeat_s` keeps proxies from closing it.
    `gone()` says the client left; `max_polls` bounds a test."""
    seqs: Dict[str, int] = dict(last or {})
    seen_sig: Any = None
    yield "retry: 5000\n\n"
    first = True
    quiet_since = clock()
    polls = 0
    while True:
        if await gone():
            return
        for mid, st in (await stores()).items():
            if mid not in seqs:
                seqs[mid] = 0 if last is not None else await asyncio.to_thread(last_seq, st)
            for ev in await asyncio.to_thread(since, st, seqs[mid]):
                seqs[mid] = ev["seq"]
                quiet_since = clock()
                yield frame(ev["kind"], {"mailbox": mid, "n": ev["n"], "at": ev["ts"]}, encode_id(seqs))
        if signature is not None:                                    # the set of mailboxes: the first look is the baseline, a later difference is the event
            try:
                sig = await signature()
            except Exception:  # noqa: BLE001 - a provider list that fails must not end the stream
                sig = seen_sig
            if sig is not None and seen_sig is not None and sig != seen_sig:
                quiet_since = clock()
                yield frame("mailboxes_changed", {"n": int(sig[0]), "at": int(time.time())}, encode_id(seqs))
            if sig is not None:
                seen_sig = sig
        if first:
            first = False
            yield frame("ready", {"mailboxes": sorted(seqs)}, encode_id(seqs))
            quiet_since = clock()
        elif clock() - quiet_since >= heartbeat_s:
            quiet_since = clock()
            yield ": hb\n\n"
        polls += 1
        if max_polls is not None and polls >= max_polls:
            return
        await sleep(poll_s)
