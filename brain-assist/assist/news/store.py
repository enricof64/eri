# SPDX-License-Identifier: AGPL-3.0-only
"""ERI News storage: one SQLite file (`NEWS_STORE`, default /data/news.sqlite).

- `items`    one row per FreshRSS item and person (the Fever id is per
             instance, so the key is `(user_id, item_id)`);
- `stories`  what the stream shows: one story groups the items that tell the
             same news (the first item found makes the story, duplicates join);
- `feedback` every 👍/👎/«meno così», read back as examples and weights;
- `cursors`  the poll position per person (`since_id`) and its last outcome.

Every query takes the owner: no function reads another person's rows.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS items (
  user_id TEXT NOT NULL, item_id INTEGER NOT NULL, feed_id INTEGER, feed TEXT, title TEXT,
  url TEXT, url_key TEXT, excerpt TEXT, published INTEGER, fetched REAL NOT NULL,
  classified INTEGER NOT NULL DEFAULT 0, section TEXT, score INTEGER, why TEXT, summary TEXT,
  junk INTEGER NOT NULL DEFAULT 0, story_id INTEGER, read INTEGER NOT NULL DEFAULT 0, image TEXT,
  topic TEXT,
  PRIMARY KEY (user_id, item_id))""",
    "CREATE INDEX IF NOT EXISTS items_story ON items (user_id, story_id)",
    "CREATE INDEX IF NOT EXISTS items_todo ON items (user_id, classified)",
    """CREATE TABLE IF NOT EXISTS stories (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, title TEXT, url TEXT,
  tokens TEXT, embedding TEXT, section TEXT, score INTEGER, why TEXT, summary TEXT,
  junk INTEGER NOT NULL DEFAULT 0, published INTEGER, first_seen REAL NOT NULL,
  state TEXT NOT NULL DEFAULT 'new', feedback TEXT, digested TEXT, topic TEXT)""",
    "CREATE INDEX IF NOT EXISTS stories_user ON stories (user_id, first_seen)",
    """CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, story_id INTEGER, action TEXT,
  section TEXT, feed TEXT, title TEXT, at REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS feedback_user ON feedback (user_id, at)",
    """CREATE TABLE IF NOT EXISTS cursors (
  user_id TEXT PRIMARY KEY, since_id INTEGER NOT NULL DEFAULT 0, last_poll REAL,
  last_error TEXT)""",
]
# Columns added after the first release, for older files: (table, column, type).
_MIGRATIONS = [("items", "image", "TEXT"), ("items", "topic", "TEXT"), ("stories", "topic", "TEXT"),
               ("items", "image_checked", "REAL"), ("items", "image_tries", "INTEGER NOT NULL DEFAULT 0")]
_LOCK = threading.Lock()
_READY: set = set()


def path() -> str:
    return os.getenv("NEWS_STORE", "/data/news.sqlite")


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    for ddl in _SCHEMA:
        c.execute(ddl)
    if p not in _READY:
        for table, col, typ in _MIGRATIONS:
            if col not in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        _READY.add(p)
    return c


def q(sql: str, args: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _db()
        try:
            return [dict(r) for r in c.execute(sql, tuple(args)).fetchall()]
        finally:
            c.close()


def x(sql: str, args: Iterable[Any] = ()) -> int:
    """Write; returns lastrowid (INSERT) or rowcount."""
    with _LOCK:
        c = _db()
        try:
            cur = c.execute(sql, tuple(args))
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount
        finally:
            c.close()


# ── cursor ──────────────────────────────────────────────────────────────────

def cursor(uid: str) -> Dict[str, Any]:
    r = q("SELECT * FROM cursors WHERE user_id=?", (uid,))
    return r[0] if r else {"user_id": uid, "since_id": 0, "last_poll": None, "last_error": None}


def set_cursor(uid: str, since_id: int, error: Optional[str]) -> None:
    x("INSERT INTO cursors(user_id, since_id, last_poll, last_error) VALUES(?,?,?,?) "
      "ON CONFLICT(user_id) DO UPDATE SET since_id=MAX(since_id, excluded.since_id), "
      "last_poll=excluded.last_poll, last_error=excluded.last_error",
      (uid, int(since_id), time.time(), error))


# ── items ───────────────────────────────────────────────────────────────────

def add_item(uid: str, it: Dict[str, Any]) -> bool:
    """Insert a new item; False when it is already known."""
    n = x("INSERT OR IGNORE INTO items(user_id, item_id, feed_id, feed, title, url, url_key, excerpt, "
          "published, fetched, read, image) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
          (uid, it["item_id"], it.get("feed_id"), it.get("feed"), it.get("title"), it.get("url"),
           it.get("url_key"), it.get("excerpt"), it.get("published"), time.time(),
           1 if it.get("read") else 0, it.get("image")))
    return bool(n)


def count_unclassified(uid: str) -> int:
    return int(q("SELECT COUNT(*) AS n FROM items WHERE user_id=? AND classified=0", (uid,))[0]["n"])


def unclassified(uid: str, limit: int) -> List[Dict[str, Any]]:
    return q("SELECT * FROM items WHERE user_id=? AND classified=0 ORDER BY item_id LIMIT ?",
             (uid, limit))


def set_class(uid: str, item_id: int, section: str, score: int, why: str, summary: str,
              junk: bool, topic: Optional[str] = None) -> None:
    x("UPDATE items SET classified=1, section=?, score=?, why=?, summary=?, junk=?, topic=? "
      "WHERE user_id=? AND item_id=?", (section, score, why, summary, 1 if junk else 0, topic, uid, item_id))


def items_of(uid: str, story_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    if not story_ids:
        return {}
    marks = ",".join("?" * len(story_ids))
    out: Dict[int, List[Dict[str, Any]]] = {}
    for r in q(f"SELECT * FROM items WHERE user_id=? AND story_id IN ({marks}) ORDER BY published",
               (uid, *story_ids)):
        out.setdefault(r["story_id"], []).append(r)
    return out


def sync_read(uid: str, unread: set, horizon_s: float) -> int:
    """Items read elsewhere (not in FreshRSS's unread list) become read here;
    a story whose items are all read becomes `read` (never un-hides one)."""
    since = time.time() - horizon_s
    rows = q("SELECT item_id, story_id FROM items WHERE user_id=? AND read=0 AND fetched>=?", (uid, since))
    gone = [r for r in rows if r["item_id"] not in unread]
    for r in gone:
        x("UPDATE items SET read=1 WHERE user_id=? AND item_id=?", (uid, r["item_id"]))
    for sid in {r["story_id"] for r in gone if r["story_id"]}:
        left = q("SELECT COUNT(*) n FROM items WHERE user_id=? AND story_id=? AND read=0", (uid, sid))
        if left and left[0]["n"] == 0:
            x("UPDATE stories SET state='read' WHERE user_id=? AND id=? AND state='new'", (uid, sid))
    return len(gone)


# ── article images (§100) ───────────────────────────────────────────────────

def image_todo(uid: str, limit: int, retry_after_s: float, max_tries: int,
               since: float = 0.0) -> List[Dict[str, Any]]:
    """Fetched after `since`, grouped, non-junk items with an article URL and no image, whose story
    has no image from any item: never looked at, or looked at more than
    `retry_after_s` ago fewer than `max_tries` times. The newest such item
    of each story, newest stories first."""
    # one item per story and run (SQLite takes `url` from the MAX row)
    return q("SELECT MAX(i.item_id) AS item_id, i.story_id, i.url FROM items i WHERE i.user_id=? AND i.image IS NULL "
             "AND i.url LIKE 'http%' AND i.story_id IS NOT NULL AND i.junk=0 AND i.fetched>=? "
             "AND (i.image_checked IS NULL OR (i.image_tries<? AND i.image_checked<?)) "
             "AND NOT EXISTS (SELECT 1 FROM items j WHERE j.user_id=i.user_id AND j.story_id=i.story_id "
             "AND j.image IS NOT NULL) GROUP BY i.story_id ORDER BY item_id DESC LIMIT ?",
             (uid, since, int(max_tries), time.time() - retry_after_s, int(limit)))


def set_image_checked(uid: str, item_id: int, image: Optional[str]) -> None:
    """One look at the article: the image found (if any) and the attempt."""
    x("UPDATE items SET image=COALESCE(?, image), image_checked=?, image_tries=image_tries+1 "
      "WHERE user_id=? AND item_id=?", (image, time.time(), uid, item_id))


def story_image(uid: str, sid: int) -> Optional[Dict[str, Any]]:
    """`{image, url}`: the story's first image and the article it came with."""
    r = q("SELECT image, url FROM items WHERE user_id=? AND story_id=? AND image IS NOT NULL "
          "ORDER BY published LIMIT 1", (uid, sid))
    return r[0] if r else None


# ── stories ─────────────────────────────────────────────────────────────────

def recent_stories(uid: str, since: float) -> List[Dict[str, Any]]:
    rows = q("SELECT * FROM stories WHERE user_id=? AND first_seen>=? ORDER BY id", (uid, since))
    for r in rows:
        r["tokens"] = set(json.loads(r["tokens"] or "[]"))
        r["embedding"] = json.loads(r["embedding"]) if r.get("embedding") else None
    return rows


def new_story(uid: str, item: Dict[str, Any], tokens: set, embedding: Optional[List[float]]) -> int:
    sid = x("INSERT INTO stories(user_id, title, url, tokens, embedding, section, score, why, summary, "
            "junk, published, first_seen, topic) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, item.get("title"), item.get("url"), json.dumps(sorted(tokens)),
             json.dumps(embedding) if embedding else None, item.get("section"), item.get("score"),
             item.get("why"), item.get("summary"), 1 if item.get("junk") else 0,
             item.get("published"), time.time(), item.get("topic")))
    attach(uid, item["item_id"], sid)
    return sid


def attach(uid: str, item_id: int, story_id: int) -> None:
    x("UPDATE items SET story_id=? WHERE user_id=? AND item_id=?", (story_id, uid, item_id))


def refresh_story(uid: str, sid: int) -> None:
    """The story takes the classification of its best (non-junk) item."""
    rows = q("SELECT * FROM items WHERE user_id=? AND story_id=? AND classified=1 "
             "ORDER BY junk, score DESC, published DESC", (uid, sid))
    if not rows:
        return
    b = rows[0]
    x("UPDATE stories SET section=?, score=?, why=?, summary=?, junk=?, topic=?, "
      "published=MIN(COALESCE(published, ?), ?) WHERE user_id=? AND id=?",
      (b["section"], b["score"], b["why"], b["summary"], b["junk"], b.get("topic"), b["published"], b["published"],
       uid, sid))


def story(uid: str, sid: int) -> Optional[Dict[str, Any]]:
    r = q("SELECT * FROM stories WHERE user_id=? AND id=?", (uid, sid))
    return r[0] if r else None


def stories(uid: str, since: float) -> List[Dict[str, Any]]:
    return q("SELECT * FROM stories WHERE user_id=? AND first_seen>=? AND score IS NOT NULL "
             "ORDER BY first_seen DESC", (uid, since))


def set_state(uid: str, sid: int, state: Optional[str] = None, feedback: Any = ...) -> None:
    if state is not None:
        x("UPDATE stories SET state=? WHERE user_id=? AND id=?", (state, uid, sid))
    if feedback is not ...:
        x("UPDATE stories SET feedback=? WHERE user_id=? AND id=?", (feedback, uid, sid))


def mark_digested(uid: str, sids: List[int], tag: str) -> None:
    for sid in sids:
        x("UPDATE stories SET digested=? WHERE user_id=? AND id=?", (tag, uid, sid))


def digested_since(uid: str, since: float) -> List[Dict[str, Any]]:
    rows = q("SELECT * FROM stories WHERE user_id=? AND digested IS NOT NULL AND first_seen>=?",
             (uid, since))
    for r in rows:
        r["tokens"] = set(json.loads(r["tokens"] or "[]"))
    return rows


# ── feedback ────────────────────────────────────────────────────────────────

def add_feedback(uid: str, sid: int, action: str, section: str, feed: str, title: str) -> None:
    x("INSERT INTO feedback(user_id, story_id, action, section, feed, title, at) VALUES(?,?,?,?,?,?,?)",
      (uid, sid, action, section, feed, title, time.time()))


def feedback_since(uid: str, since: float) -> List[Dict[str, Any]]:
    return q("SELECT * FROM feedback WHERE user_id=? AND at>=? ORDER BY at DESC", (uid, since))


def counts(uid: str, since: float) -> Dict[str, int]:
    r = q("SELECT COUNT(*) n, SUM(state='new') u FROM stories WHERE user_id=? AND first_seen>=?",
          (uid, since))[0]
    return {"stories": r["n"] or 0, "unread": r["u"] or 0}


def prune(older_than_s: float) -> None:
    cut = time.time() - older_than_s
    x("DELETE FROM items WHERE fetched<?", (cut,))
    x("DELETE FROM stories WHERE first_seen<?", (cut,))
    x("DELETE FROM feedback WHERE at<?", (cut - 60 * 86400,))
