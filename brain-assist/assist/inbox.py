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
_ADDED = (("space_id", "TEXT"), ("ref", "TEXT"))
_MIGRATED: set = set()

# Delivery states: `pending` (written, channels not yet tried),
# `delivered` (at least one channel delivered), `undelivered` (none).
STATUSES = ("pending", "delivered", "undelivered")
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
           space_id: Optional[str] = None) -> Optional[str]:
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
    except Exception:  # noqa: BLE001
        log.exception("ARCHIVIO NOTIFICHE: scrittura fallita per %s (%s)", user_id, title[:60])
        return None
    return nid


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
                 error: Optional[str]) -> None:
    if not nid:
        return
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


@router.get("/unread-count")
async def get_unread_count(all_spaces: bool = False, p: Principal = Depends(require_principal)):
    who, space = _who(p, all_spaces)
    return {"unread": unread_count(who, space)}


@router.post("/read-all")
async def read_all(all_spaces: bool = False, p: Principal = Depends(require_principal)):
    who, space = _who(p, all_spaces)
    sw, sa = _space_where(space)
    n = _changed(f"UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL{sw}",
                 (time.time(), who, *sa))
    return {"marked": n, "unread": 0}


@router.post("/{nid}/read")
async def mark_read(nid: str, p: Principal = Depends(require_principal)):
    r = _owned(nid, p)
    if r.get("read_at") is None:
        _exec("UPDATE notifications SET read_at=? WHERE id=?", (time.time(), nid))
    who, space = _who(p)
    return {"notification": public(get(nid) or r), "unread": unread_count(who, space)}


@router.delete("/{nid}")
async def delete_notification(nid: str, p: Principal = Depends(require_principal)):
    _owned(nid, p)
    _exec("DELETE FROM notifications WHERE id=?", (nid,))
    who, space = _who(p)
    return {"deleted": nid, "unread": unread_count(who, space)}
