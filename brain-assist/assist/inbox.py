"""Notification archive («Notifiche» section of the app).

Before this module a notification lived only in Android's drawer: the
morning briefing, the report of a background job or the notice of
a call disappeared as soon as they were swiped away, and if no channel delivered
(push not registered, WhatsApp down) no trace was left anywhere.

Now `notify()` writes EVERY notification here, before trying the channels, with the
FULL text (the push is cut to 1000 characters, the briefing may be
longer) and then updates the delivery outcome. So:
- an undelivered notification stays readable in the app (`undelivered` state);
- the push carries the archive id (`notification_id`): by tapping it, the app
  marks it as read.

Archive: sqlite in `/data/notifications.sqlite` (`NOTIFY_INBOX_STORE`),
retention `NOTIFY_INBOX_RETENTION_DAYS` (90 days). Every user sees only
their own: the APIs always use the token's user_id, never a parameter.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.inbox")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    deep_link TEXT,
    source TEXT NOT NULL DEFAULT 'server',
    created_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    channels TEXT,
    error TEXT,
    read_at REAL
);
CREATE INDEX IF NOT EXISTS ix_notifications_user ON notifications(user_id, created_at DESC);
"""
# Columns added after the first release, in place on open. `space_id` (SPEC
# §54.6): the WORK space a notification belongs to; NULL = the personal space.
_ADDED = (("space_id", "TEXT"), ("ref", "TEXT"),
          # SPEC §775: dedup key, when a client showed it (shown_at), where it was sent, when, and the digest that summed it up
          ("dedupe_key", "TEXT"), ("shown_at", "REAL"), ("app", "TEXT"), ("sent_at", "REAL"), ("digest_id", "TEXT"))
_MIGRATED: set = set()

# Delivery states: `pending` (written, channels not yet tried),
# `delivered` (at least one channel delivered), `undelivered` (none),
# `queued` (held for the next digest, SPEC §775).
STATUSES = ("pending", "delivered", "undelivered", "queued")
_LAST_PURGE = {"t": 0.0}
PURGE_EVERY_S = 3600.0


def _cfg() -> Dict[str, Any]:
    e = os.environ
    try:
        days = float(e.get("NOTIFY_INBOX_RETENTION_DAYS", "90"))
    except ValueError:
        days = 90.0
    return {"store": e.get("NOTIFY_INBOX_STORE", "/data/notifications.sqlite"),
            "retention_days": max(1.0, days)}


def _db() -> sqlite3.Connection:
    path = _cfg()["store"]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.executescript(_SCHEMA)
    if path not in _MIGRATED:
        have = {r[1] for r in c.execute("PRAGMA table_info(notifications)").fetchall()}
        for col, decl in _ADDED:
            if col not in have:
                c.execute(f"ALTER TABLE notifications ADD COLUMN {col} {decl}")
        c.commit()
        _MIGRATED.add(path)
    return c


def _exec(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        with c:
            rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()
    return rows


def _changed(sql: str, args: tuple = ()) -> int:
    """Like `_exec` for UPDATE/DELETE: returns the touched rows."""
    c = _db()
    try:
        with c:
            return int(c.execute(sql, args).rowcount or 0)
    finally:
        c.close()


def reset() -> None:
    """For tests only: forgets the last cleanup."""
    _LAST_PURGE["t"] = 0.0


def purge(now: Optional[float] = None) -> int:
    """Removes the notifications older than the retention."""
    now = now or time.time()
    cutoff = now - _cfg()["retention_days"] * 86400
    n = _changed("DELETE FROM notifications WHERE created_at < ?", (cutoff,))
    _LAST_PURGE["t"] = now
    if n:
        log.info("archivio notifiche: %d oltre la ritenzione eliminate", n)
    return n


# ── writing (from notify()) ─────────────────────────────────────────────────

def record(user_id: str, category: str, title: str, body: str, deep_link: Optional[str],
           source: str, created_at: Optional[float] = None,
           space_id: Optional[str] = None, dedupe_key: Optional[str] = None) -> Optional[str]:
    """Writes the notification (`pending` state) and returns its id.

    It does not raise: a broken archive must not prevent delivery. In that case
    it returns None and says so in the log (loudly: it is a loss)."""
    nid = uuid.uuid4().hex[:16]
    now = created_at or time.time()
    try:
        if now - _LAST_PURGE["t"] > PURGE_EVERY_S:
            purge(now)
        link = deep_link if (deep_link or "").startswith("brain://") else None
        if space_id:
            _exec("INSERT INTO notifications (id, user_id, category, title, body, deep_link, source, "
                  "created_at, status, space_id) VALUES (?,?,?,?,?,?,?,?, 'pending', ?)",
                  (nid, user_id, category, title[:200], body, link, (source or "server")[:64], now,
                   space_id))
        else:
            _exec("INSERT INTO notifications (id, user_id, category, title, body, deep_link, source, "
                  "created_at, status) VALUES (?,?,?,?,?,?,?,?, 'pending')",
                  (nid, user_id, category, title[:200], body, link, (source or "server")[:64], now))
        if dedupe_key:
            _exec("UPDATE notifications SET dedupe_key=? WHERE id=?", (dedupe_key[:64], nid))
    except Exception:  # noqa: BLE001
        log.exception("ARCHIVIO NOTIFICHE: scrittura fallita per %s (%s)", user_id, title[:60])
        return None
    return nid


def find_dup(user_id: str, dedupe_key: str, since: float) -> Optional[str]:
    """The id of a notification of `user_id` with the same dedup key written at or after `since`."""
    try:
        rows = _exec("SELECT id FROM notifications WHERE user_id=? AND dedupe_key=? AND created_at>=? "
                     "ORDER BY created_at DESC LIMIT 1", (user_id, dedupe_key[:64], since))
    except Exception:  # noqa: BLE001 - a broken archive must not block delivery
        log.exception("archivio notifiche: ricerca duplicati fallita")
        return None
    return rows[0]["id"] if rows else None


def set_queued(nid: Optional[str]) -> None:
    if nid:
        _exec("UPDATE notifications SET status='queued' WHERE id=?", (nid,))


def queued(user_id: str) -> List[Dict[str, Any]]:
    """Notifications held for the digest, oldest first."""
    return _exec("SELECT * FROM notifications WHERE user_id=? AND status='queued' AND digest_id IS NULL "
                 "ORDER BY created_at, id", (user_id,))


def users_with_queued() -> List[str]:
    return [r["user_id"] for r in _exec("SELECT DISTINCT user_id FROM notifications "
                                         "WHERE status='queued' AND digest_id IS NULL")]


def mark_digested(ids: List[str], digest_id: str, now: Optional[float] = None) -> None:
    """The digest sums these up: they leave `queued`, are read (the digest is what the person reads) and point at it."""
    now = now or time.time()
    for nid in ids:
        _exec("UPDATE notifications SET status='delivered', digest_id=?, read_at=COALESCE(read_at, ?) WHERE id=?",
              (digest_id, now, nid))


def mark_read_ids(user_id: str, ids: List[str]) -> List[str]:
    """Marks read the ids of `user_id` that were unread; returns those that changed."""
    out: List[str] = []
    now = time.time()
    for nid in ids:
        if _changed("UPDATE notifications SET read_at=? WHERE id=? AND user_id=? AND read_at IS NULL",
                    (now, nid, user_id)):
            out.append(nid)
    return out


def ack(user_id: str, ids: List[str], shown_at: Optional[float] = None) -> int:
    """A client showed these notifications (first ack wins): the measure of the delivery."""
    now = shown_at or time.time()
    n = 0
    for nid in ids[:100]:
        n += _changed("UPDATE notifications SET shown_at=? WHERE id=? AND user_id=? AND shown_at IS NULL AND sent_at IS NOT NULL",
                      (now, nid, user_id))
    return n


def delivery_stats(days: float = 7.0, now: Optional[float] = None) -> Dict[str, Any]:
    """Per app: pushes sent, shown (acked) and the median/p90 seconds from sending to the app showing it.
    Only notifications a push channel took (`sent_at`) count; a row older than the app's ack support shows up as not shown."""
    now = now or time.time()
    rows = _exec("SELECT app, sent_at, shown_at FROM notifications WHERE sent_at IS NOT NULL AND sent_at>=?",
                 (now - days * 86400,))
    per: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        d = per.setdefault(r["app"] or "brain", {"sent": 0, "shown": 0, "lat": []})
        d["sent"] += 1
        if r["shown_at"] is not None:
            d["shown"] += 1
            d["lat"].append(max(0.0, r["shown_at"] - r["sent_at"]))
    out = {}
    for app, d in per.items():
        lat = sorted(d["lat"])
        pick = lambda q: round(lat[min(len(lat) - 1, int(q * len(lat)))], 2) if lat else None  # noqa: E731
        out[app] = {"sent": d["sent"], "shown": d["shown"],
                    "shown_rate": round(d["shown"] / d["sent"], 3) if d["sent"] else None,
                    "median_s": pick(0.5), "p90_s": pick(0.9)}
    return {"days": days, "apps": out}


def reopen(nid: Optional[str], user_id: str) -> Optional[str]:
    """A new delivery attempt of the SAME notification (the briefing retried
    by the cron every 15 minutes): it goes back to `pending` instead of adding a copy.
    The id if it exists and belongs to `user_id`, otherwise None (the caller writes a new one)."""
    if not nid:
        return None
    try:
        n = _changed("UPDATE notifications SET status='pending' WHERE id=? AND user_id=?", (nid, user_id))
    except Exception:  # noqa: BLE001
        log.exception("archivio notifiche: %s non riaperta", nid)
        return None
    return nid if n else None


def set_ref(nid: Optional[str], user_id: str, ref: str) -> None:
    """What the notification is about (`proactive:<event id>`): never the text, only the pointer."""
    if not nid:
        return
    try:
        _exec("UPDATE notifications SET ref=? WHERE id=? AND user_id=?", (ref[:80], nid, user_id))
    except Exception:  # noqa: BLE001 - the pointer is a nicety, never a failure of the alert
        log.exception("archivio notifiche: ref non salvato per %s", nid)


def set_delivery(nid: Optional[str], delivered: bool, channels: Dict[str, Dict[str, Any]],
                 error: Optional[str], app: Optional[str] = None) -> None:
    if not nid:
        return
    if app and (channels or {}).get("push", {}).get("ok"):
        try:
            _exec("UPDATE notifications SET app=?, sent_at=? WHERE id=?", (app, time.time(), nid))
        except Exception:  # noqa: BLE001 - a measure is never worth a failure
            log.exception("archivio notifiche: misura dell'invio non salvata per %s", nid)
    summary = {k: {"ok": bool(v.get("ok")), **({"error": str(v.get("error"))[:120]}
                                                 if v.get("error") else {})}
               for k, v in (channels or {}).items()}
    try:
        _exec("UPDATE notifications SET status=?, channels=?, error=? WHERE id=?",
              ("delivered" if delivered else "undelivered", json.dumps(summary),
               (error or None) and error[:300], nid))
    except Exception:  # noqa: BLE001
        log.exception("archivio notifiche: esito non salvato per %s", nid)


# ── lettura ─────────────────────────────────────────────────────────────────

def public(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        ch = json.loads(r.get("channels") or "{}")
    except ValueError:
        ch = {}
    out = {"id": r["id"], "category": r["category"], "title": r["title"], "body": r["body"],
           "deep_link": r.get("deep_link"), "source": r.get("source"),
           "created_at": r["created_at"], "status": r.get("status") or "pending",
           "channels": ch, "error": r.get("error"),
           "read": r.get("read_at") is not None, "read_at": r.get("read_at")}
    if r.get("space_id"):              # SPEC §54.6 (personal rows: shape unchanged)
        out["space_id"] = r["space_id"]
    if r.get("ref"):                   # SPEC §705: an infra alert the owner can resume in a chat
        from .proactive import handoff
        eid = handoff.event_of_ref(r["ref"])
        if eid and handoff.enabled():
            out["resume_event"] = eid
    return out


#: The space filter of a listing: None = the personal space, "*" = every space
#: of the person («tutti gli spazi»), else one work space id.
ALL_SPACES = "*"


def _space_where(space: Optional[str]) -> tuple:
    if space == ALL_SPACES:
        return "", ()
    if space is None:
        return " AND space_id IS NULL", ()
    return " AND space_id=?", (space,)


def unread_count(user_id: str, space: Optional[str] = None) -> int:
    sw, sa = _space_where(space)
    rows = _exec(f"SELECT COUNT(*) AS n FROM notifications WHERE user_id=? AND read_at IS NULL{sw}",
                 (user_id, *sa))
    return int(rows[0]["n"]) if rows else 0


def list_for(user_id: str, unread: bool = False, category: Optional[str] = None,
             before: Optional[float] = None, limit: int = 50,
             space: Optional[str] = None) -> Dict[str, Any]:
    sw, sa = _space_where(space)
    where, args = ["user_id=?" + sw], [user_id, *sa]
    if unread:
        where.append("read_at IS NULL")
    if category:
        where.append("category=?")
        args.append(category)
    if before is not None:
        where.append("created_at < ?")
        args.append(before)
    rows = _exec(f"SELECT * FROM notifications WHERE {' AND '.join(where)} "
                 "ORDER BY created_at DESC, id DESC LIMIT ?", (*args, limit + 1))
    more = len(rows) > limit
    rows = rows[:limit]
    return {"results": [public(r) for r in rows],
            "next_before": rows[-1]["created_at"] if more and rows else None,
            "unread": unread_count(user_id, space)}


def get(nid: str) -> Optional[Dict[str, Any]]:
    rows = _exec("SELECT * FROM notifications WHERE id=?", (nid,))
    return rows[0] if rows else None


def _who(p: Principal, all_spaces: bool = False) -> tuple:
    """(person, space filter) of a request: in a work space the person is the
    speaker and the inbox is that space's; in the personal space the person's
    personal notifications, or all of them with `all_spaces`."""
    from . import spaces
    sid = spaces.space_id(p)
    return spaces.person(p), (ALL_SPACES if all_spaces else sid)


def _owned(nid: str, p: Principal) -> Dict[str, Any]:
    r = get(nid)
    if r is None or r["user_id"] != _who(p)[0]:
        # 404 and not 403: the existence of someone else's notification is not confirmed
        raise ApiError(404, "notifications.not_found", "notification not found")
    return r


# ── API dell'app ────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app/notifications")


@router.get("")
async def list_notifications(unread: bool = False, category: Optional[str] = None,
                             before: Optional[float] = None,
                             limit: int = Query(50, ge=1, le=200),
                             all_spaces: bool = False,
                             p: Principal = Depends(require_principal)):
    from .notify import CATEGORIES
    if category and category not in CATEGORIES:
        raise ApiError(422, "notifications.category",
                       f"unknown category '{category}' (use {', '.join(CATEGORIES)})")
    who, space = _who(p, all_spaces)
    return list_for(who, unread=unread, category=category or None, before=before, limit=limit,
                    space=space)


async def _dismiss_elsewhere(user_id: str, ids: List[str]) -> None:
    """Read here = gone from the person's other devices (SPEC §775): a silent `dismiss` push."""
    if not ids:
        return
    try:
        from . import notify
        await notify.dismiss(user_id, ids)
    except Exception:  # noqa: BLE001 - reading must never fail because a push did
        log.exception("archivio notifiche: dismiss non inviato")


class AckIn(BaseModel):
    ids: List[str] = Field(default_factory=list, max_length=100)
    shown_at: Optional[float] = None


@router.post("/ack")
async def ack_shown(req: AckIn, p: Principal = Depends(require_principal)):
    """The app showed these notifications (ids from the push): the delivery measure of SPEC §775."""
    who, _ = _who(p, True)
    return {"acked": ack(who, [str(i)[:64] for i in req.ids], req.shown_at)}


@router.get("/unread-count")
async def get_unread_count(all_spaces: bool = False, p: Principal = Depends(require_principal)):
    who, space = _who(p, all_spaces)
    return {"unread": unread_count(who, space)}


@router.post("/read-all")
async def read_all(all_spaces: bool = False, p: Principal = Depends(require_principal)):
    who, space = _who(p, all_spaces)
    sw, sa = _space_where(space)
    ids = [r["id"] for r in _exec(f"SELECT id FROM notifications WHERE user_id=? AND read_at IS NULL{sw}", (who, *sa))]
    n = _changed(f"UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL{sw}",
                 (time.time(), who, *sa))
    await _dismiss_elsewhere(who, ids)
    return {"marked": n, "unread": 0}


@router.post("/{nid}/read")
async def mark_read(nid: str, p: Principal = Depends(require_principal)):
    r = _owned(nid, p)
    if r.get("read_at") is None:
        _exec("UPDATE notifications SET read_at=? WHERE id=?", (time.time(), nid))
        await _dismiss_elsewhere(r["user_id"], [nid])
    who, space = _who(p)
    return {"notification": public(get(nid) or r), "unread": unread_count(who, space)}


@router.delete("/{nid}")
async def delete_notification(nid: str, p: Principal = Depends(require_principal)):
    _owned(nid, p)
    _exec("DELETE FROM notifications WHERE id=?", (nid,))
    who, space = _who(p)
    return {"deleted": nid, "unread": unread_count(who, space)}
