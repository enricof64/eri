# SPDX-License-Identifier: MPL-2.0
"""The per-mailbox store (SPEC §941.3): SQLite metadata + a contentless FTS5 index, `index` mode.

    $MAIL_STORE_DIR/<person-hash>/keys.json         wrapped data keys (mode 0600)
    $MAIL_STORE_DIR/<person-hash>/<mailbox-hash>/meta.db   message, membership, state, audit
    $MAIL_STORE_DIR/<person-hash>/<mailbox-hash>/fts.db    derived and rebuildable (absent with search_index=off)

Names are HMACs under the key file: no address and no name is in a path. `index` keeps NO body and no attachment
bytes: per message the neutral columns (provider id, thread key, date, flags, size, triage label, a keyed hash of
the sender) in clear, and ONE `enc` column (AES-256-GCM, associated data = mailbox + message id) holding sender,
recipients, subject, snippet and attachment names. The store refuses to open on the container's root device, below
`MAIL_STORE_MIN_FREE_GB`, or without the key file. Slice 1 has no `full` mode and no backfill.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import contextlib
import functools
import inspect
import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from brain_core import sqlite_migrate as _sqlite_migrate
from . import backend as B
from . import crypto
from .crypto import StoreUnavailable

DIR_ENV = "MAIL_STORE_DIR"
VIEWS = ("people", "needs_reply", "transactional", "notification", "newsletter", "promo", "spam", "unknown",
         "attachments", "unread")
_LABEL_VIEWS = {"people", "transactional", "notification", "newsletter", "promo", "spam", "unknown"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS message (
  row INTEGER PRIMARY KEY,
  mid TEXT NOT NULL UNIQUE,
  thread TEXT NOT NULL DEFAULT '',
  date INTEGER NOT NULL DEFAULT 0,
  seen INTEGER NOT NULL DEFAULT 0,
  flagged INTEGER NOT NULL DEFAULT 0,
  has_att INTEGER NOT NULL DEFAULT 0,
  size INTEGER NOT NULL DEFAULT 0,
  own INTEGER NOT NULL DEFAULT 0,
  label TEXT NOT NULL DEFAULT 'unknown',
  conf REAL NOT NULL DEFAULT 0,
  reason TEXT NOT NULL DEFAULT '',
  layer INTEGER NOT NULL DEFAULT 1,
  sender_hash TEXT NOT NULL DEFAULT '',
  match_key TEXT NOT NULL DEFAULT '',
  enc BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS message_date ON message(date DESC, row DESC);
CREATE INDEX IF NOT EXISTS message_thread ON message(thread, date);
CREATE INDEX IF NOT EXISTS message_match ON message(match_key);
CREATE TABLE IF NOT EXISTS membership (row INTEGER NOT NULL, container TEXT NOT NULL, PRIMARY KEY(row, container));
CREATE INDEX IF NOT EXISTS membership_c ON membership(container, row);
CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (ts INTEGER NOT NULL, event TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0);
-- slices 2-5 (additive): full-mode blobs, backfill jobs, the undo log, ERI-side rules, local tags
CREATE TABLE IF NOT EXISTS blob (mid TEXT PRIMARY KEY, name TEXT NOT NULL, size INTEGER NOT NULL DEFAULT 0, stub INTEGER NOT NULL DEFAULT 0, job TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS job (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'backfill', state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  params TEXT NOT NULL DEFAULT '{}', progress TEXT NOT NULL DEFAULT '{}', lease_until REAL NOT NULL DEFAULT 0,
  created INTEGER NOT NULL, updated INTEGER NOT NULL, started INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '',
  want_pause INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS job_error (job TEXT NOT NULL, mid TEXT NOT NULL, code TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY(job, mid));
CREATE TABLE IF NOT EXISTS undo (id TEXT PRIMARY KEY, ts INTEGER NOT NULL, ops TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS rule (id TEXT PRIMARY KEY, ord INTEGER NOT NULL DEFAULT 0, doc TEXT NOT NULL, ran INTEGER NOT NULL DEFAULT 0,
  touched INTEGER NOT NULL DEFAULT 0, previewed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS local_tag (row INTEGER NOT NULL, tag TEXT NOT NULL, PRIMARY KEY(row, tag));
"""

# 2: one row per message per organising operation (ids and codes only: never a subject, an address or a label name)
_ACTION_AUDIT = """
CREATE TABLE IF NOT EXISTS action_audit (ts INTEGER NOT NULL, op TEXT NOT NULL, mid TEXT NOT NULL, target TEXT NOT NULL DEFAULT '',
  actor TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL);
"""
_MIGRATIONS = [_sqlite_migrate.Migration(1, "base", sql=_SCHEMA), _sqlite_migrate.Migration(2, "action_audit", sql=_ACTION_AUDIT)]
_EXPECT = {"message": ("row", "date", "thread", "match_key"), "membership": ("row", "container"),
           "state": ("k", "v"), "audit": ("ts", "event", "n"), "blob": ("mid", "name", "size", "stub", "job"),
           "job": ("id", "kind", "state", "want_pause"), "job_error": ("job", "mid", "code", "ts"),
           "undo": ("id", "ts", "ops", "done"), "rule": ("id", "ord", "doc", "ran", "touched", "previewed"),
           "local_tag": ("row", "tag"), "action_audit": ("ts", "op", "mid", "target", "actor", "outcome")}


# ── where the store may live ────────────────────────────────────────────────

def store_dir() -> str:
    return (os.getenv(DIR_ENV) or "").strip()


def _root_dev() -> int:
    return os.stat("/").st_dev


def _min_free_gb() -> float:
    try:
        return float(os.getenv("MAIL_STORE_MIN_FREE_GB") or 5)
    except ValueError:
        return 5.0


def check_dir(base: Optional[str] = None) -> str:
    """The directory, created if missing, or `StoreUnavailable`. Called at open, not at import."""
    base = base or store_dir()
    if not base:
        raise StoreUnavailable("mail.store_unavailable", f"{DIR_ENV} is not set: only live mailboxes work")
    try:
        os.makedirs(base, mode=0o700, exist_ok=True)
        if not os.access(base, os.W_OK):
            raise OSError
        st = os.stat(base)
    except OSError:
        raise StoreUnavailable("mail.store_unavailable", f"the directory named by {DIR_ENV} is not writable") from None
    if st.st_dev == _root_dev() and (os.getenv("MAIL_STORE_ALLOW_ROOTFS") or "").strip() not in ("1", "true", "yes"):
        raise StoreUnavailable("mail.store_unavailable", f"the directory named by {DIR_ENV} is on the container's "
                               "root filesystem: bind-mount a host path (array or cache), never the image or a "
                               "docker volume")
    free = shutil.disk_usage(base).free
    if free < _min_free_gb() * 1024 ** 3:
        raise StoreUnavailable("mail.store_unavailable", "the mail store directory is nearly full "
                               "(MAIL_STORE_MIN_FREE_GB)")
    return base


def exists(person: str, mailbox: str, base: Optional[str] = None) -> bool:
    """Has this mailbox a store on disk already? Never creates one (no directory, no data key): the worker sweep and any
    listing ask this before opening a store, so a mailbox nobody opened costs nothing and leaves nothing."""
    try:
        base = check_dir(base)
        salt = crypto.store_salt(base)
    except StoreUnavailable:
        return False
    d = os.path.join(base, crypto.opaque_name(salt, "person", person), crypto.opaque_name(salt, "mailbox", f"{person}|{mailbox}"))
    return os.path.isfile(os.path.join(d, "meta.db"))


def _iso_ts(s: str) -> int:
    try:
        d = datetime.fromisoformat((s or "").replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return int(d.timestamp())
    except ValueError:
        return 0


def _ts_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00") if ts else ""


# ── the keys of one person ──────────────────────────────────────────────────

def _person_keys(person_dir: str, master: crypto.MasterKey, mailbox_id: str) -> bytes:
    """The mailbox's data key: created on first use, unwrapped afterwards. `keys.json` holds the file's key id, so
    a wrong key file is detected before anything is decrypted."""
    path = os.path.join(person_dir, "keys.json")
    doc: Dict[str, Any] = {"key_id": master.key_id, "mailboxes": {}}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (OSError, ValueError):
            raise StoreUnavailable("mail.store_unavailable", "the store's key table cannot be read") from None
        if doc.get("key_id") != master.key_id:
            raise StoreUnavailable("mail.store_key_invalid", "the file named by MAIL_STORE_KEY_FILE is not the one "
                                   "that protected this store: it stays unreadable until the original file is restored")
    wrapped = (doc.get("mailboxes") or {}).get(mailbox_id)
    if wrapped:
        return crypto.unwrap(master, mailbox_id, base64.b64decode(wrapped))
    wrapped_new, plain = crypto.new_data_key(master, mailbox_id)
    doc.setdefault("mailboxes", {})[mailbox_id] = base64.b64encode(wrapped_new).decode()
    doc["key_id"] = master.key_id
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    os.replace(tmp, path)
    return plain


def _drop_key(person_dir: str, mailbox_id: str) -> None:
    path = os.path.join(person_dir, "keys.json")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        (doc.get("mailboxes") or {}).pop(mailbox_id, None)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        os.replace(tmp, path)
    except (OSError, ValueError):
        pass


class _Rows:
    """A statement's result, read in full while the store's lock was held (see `_LockedConn`)."""

    def __init__(self, cur: sqlite3.Cursor):
        self._rows = cur.fetchall() if cur.description is not None else []
        self.description, self.lastrowid, self.rowcount = cur.description, cur.lastrowid, cur.rowcount

    def __iter__(self):
        return iter(self._rows)

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows


class _LockedConn:
    """One store's SQLite connection, shared by the request threads (`asyncio.to_thread`) and the background sync or
    job of the same mailbox. sqlite3 is not safe for two threads stepping statements on one connection at once
    (a row read as empty, "bad parameter or other API misuse", a half-written transaction committed by the other
    thread), so every statement runs and is read IN FULL under the store's re-entrant lock."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock):
        self._c, self._lock = conn, lock

    def execute(self, *a: Any) -> _Rows:
        with self._lock:
            return _Rows(self._c.execute(*a))

    def executemany(self, *a: Any) -> _Rows:
        with self._lock:
            return _Rows(self._c.executemany(*a))

    def executescript(self, *a: Any) -> _Rows:
        with self._lock:
            return _Rows(self._c.executescript(*a))

    def commit(self) -> None:
        with self._lock:
            self._c.commit()

    def rollback(self) -> None:
        with self._lock:
            self._c.rollback()

    def close(self) -> None:
        with self._lock:
            self._c.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._c, name)


def _serialised(fn):
    @functools.wraps(fn)
    def run(self, *a: Any, **kw: Any) -> Any:
        with self.lock:
            return fn(self, *a, **kw)
    return run


class MailStore:
    """One mailbox's store. Cheap to open; every method is synchronous (SQLite) and short: the routes call them
    through `asyncio.to_thread`."""

    def __init__(self, person: str, mailbox: str, *, base: Optional[str] = None, master: Optional[crypto.MasterKey] = None,
                 search_index: bool = True, own: Sequence[str] = ()):
        base = check_dir(base)
        master = master or crypto.load_master()
        self.mailbox = mailbox
        salt = crypto.store_salt(base)
        self.person_dir = os.path.join(base, crypto.opaque_name(salt, "person", person))
        self.dir = os.path.join(self.person_dir, crypto.opaque_name(salt, "mailbox", f"{person}|{mailbox}"))
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self._master = master
        self.key = _person_keys(self.person_dir, master, mailbox)
        self.search_index = search_index
        self.own = {crypto.mac(self.key, a) for a in own if a}
        # One lock for the whole store: its methods run under it (see the end of the class) and so does every
        # statement of `meta` and `fts`, also when another module uses `st.meta` directly.
        self.lock = threading.RLock()
        raw = self._connect(os.path.join(self.dir, "meta.db"))
        _sqlite_migrate.migrate(raw, _MIGRATIONS, expect=_EXPECT)
        self.meta: Any = _LockedConn(raw, self.lock)
        self.fts: Optional[Any] = None
        self._bulk = 0                            # >0 inside `bulk()`: statements are kept and committed once, at the end
        self._attached = False
        if search_index:
            fts = self._open_fts()
            self.fts = _LockedConn(fts, self.lock) if fts is not None else None
            if fts is not None:
                # The index file is also attached to the metadata connection as `f`, so ONE statement can answer
                # «newest first among the messages matching these words» over the whole archive (see `search_page`).
                try:
                    raw.execute("ATTACH DATABASE ? AS f", (os.path.join(self.dir, "fts.db"),))
                    self._attached = True
                except sqlite3.Error:
                    self._attached = False

    # ── plumbing ───────────────────────────────────────────────────────────
    @staticmethod
    def _connect(path: str) -> sqlite3.Connection:
        c = sqlite3.connect(path, check_same_thread=False, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        return c

    def _open_fts(self) -> Optional[sqlite3.Connection]:
        try:
            c = self._connect(os.path.join(self.dir, "fts.db"))
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(subject, sender, snippet, atts, content='', "
                      "contentless_delete=1, tokenize='unicode61 remove_diacritics 2')")
            return c
        except sqlite3.Error:                 # no FTS5 / no contentless_delete in this build: search = the provider's
            return None

    def close(self) -> None:
        for c in (self.meta, self.fts):
            try:
                if c is not None:
                    c.close()
            except sqlite3.Error:
                pass

    def _seal(self, mid: str, d: Dict[str, Any]) -> bytes:
        return crypto.seal(self.key, self.mailbox, mid, json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode())

    def _open(self, mid: str, blob: bytes) -> Dict[str, Any]:
        return json.loads(crypto.open_sealed(self.key, self.mailbox, mid, blob))

    # ── writes ─────────────────────────────────────────────────────────────
    def upsert(self, env: B.Envelope, verdict: Optional[Tuple[str, float, str, int]] = None) -> int:
        """Insert or refresh one message and return its row. A message already stored under another id of the SAME
        mailbox (an IMAP folder whose UIDVALIDITY changed) is re-matched by Message-ID + size + date, so nothing
        is stored twice and its row (and index entry) are kept."""
        label, conf, reason, layer = verdict or ("unknown", 0.0, "no_signal", 1)
        ts = _iso_ts(env.date)
        sender = crypto.mac(self.key, env.from_addr)
        match = crypto.mac(self.key, f"{env.message_id}|{env.size}|{ts}") if env.message_id else ""
        enc = {"fn": env.from_name, "fa": env.from_addr, "to": env.to[:30], "cc": env.cc[:30], "s": env.subject,
               "sn": env.snippet, "mi": env.message_id, "ir": env.in_reply_to, "li": env.list_id,
               "at": [{"id": a.id, "n": a.name, "z": a.size, "m": a.mime} for a in env.attachments[:50]]}
        own = 1 if sender in self.own else 0
        c = self.meta
        row = c.execute("SELECT row FROM message WHERE mid=?", (env.id,)).fetchone()
        if row is None and match:
            old = c.execute("SELECT row, mid FROM message WHERE match_key=?", (match,)).fetchone()
            if old is not None and old["mid"].split(".")[0] == env.id.split(".")[0]:
                row = old
        if row is not None:
            rid = int(row["row"])
            c.execute("UPDATE message SET mid=?, thread=?, date=?, seen=?, flagged=?, has_att=?, size=?, own=?, "
                      "label=?, conf=?, reason=?, layer=?, sender_hash=?, match_key=?, enc=? WHERE row=?",
                      (env.id, env.thread_id, ts, int(env.seen), int(env.flagged), int(env.has_attachment), env.size,
                       own, label, conf, reason, layer, sender, match, self._seal(env.id, enc), rid))
        else:
            cur = c.execute("INSERT INTO message(mid, thread, date, seen, flagged, has_att, size, own, label, conf, reason, "
                            "layer, sender_hash, match_key, enc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (env.id, env.thread_id, ts, int(env.seen), int(env.flagged), int(env.has_attachment),
                             env.size, own, label, conf, reason, layer, sender, match, self._seal(env.id, enc)))
            rid = int(cur.lastrowid)
        c.execute("DELETE FROM membership WHERE row=?", (rid,))
        c.executemany("INSERT OR IGNORE INTO membership(row, container) VALUES (?,?)",
                      [(rid, x) for x in env.containers[:50]])
        if not self._bulk:
            c.commit()
        self._index(rid, env)
        return rid

    @contextlib.contextmanager
    def bulk(self):
        """Many `upsert`s, ONE commit per database at the end (a page of a backfill, a test's seed). Without it every
        message commits twice (rows, then index): fine at the provider's pace, ~100x slower when the provider is not
        the bottleneck. An exception rolls the whole batch back; nothing is half written. Re-entrant."""
        with self.lock:
            self._bulk += 1
            try:
                yield self
            except BaseException:
                self._bulk -= 1
                if not self._bulk:
                    self.meta.rollback()
                    if self.fts is not None:
                        self.fts.rollback()
                raise
            else:
                self._bulk -= 1
                if not self._bulk:
                    self.meta.commit()
                    if self.fts is not None:
                        self.fts.commit()

    def _index(self, rid: int, env: B.Envelope) -> None:
        if self.fts is None:
            return
        try:
            self.fts.execute("DELETE FROM fts WHERE rowid=?", (rid,))
            self.fts.execute("INSERT INTO fts(rowid, subject, sender, snippet, atts) VALUES (?,?,?,?,?)",
                             (rid, env.subject, f"{env.from_name} {env.from_addr}", env.snippet,
                              " ".join(a.name for a in env.attachments)))
            if not self._bulk:
                self.fts.commit()
        except sqlite3.Error:
            pass

    def remove(self, mids: Iterable[str]) -> int:
        n = 0
        for mid in mids:
            r = self.meta.execute("SELECT row FROM message WHERE mid=?", (mid,)).fetchone()
            if r is None:
                continue
            self.drop_blob(mid)
            self.meta.execute("DELETE FROM local_tag WHERE row=?", (r["row"],))
            self.meta.execute("DELETE FROM membership WHERE row=?", (r["row"],))
            self.meta.execute("DELETE FROM message WHERE row=?", (r["row"],))
            if self.fts is not None:
                try:
                    self.fts.execute("DELETE FROM fts WHERE rowid=?", (r["row"],))
                except sqlite3.Error:
                    pass
            n += 1
        self.meta.commit()
        if self.fts is not None:
            self.fts.commit()
        return n

    def all_ids(self, since: Optional[str] = None) -> List[str]:
        """Every stored id, or those dated inside the window (`since` = an ISO date): what a full re-listing of the
        window can vouch for."""
        ts = _iso_ts(since + "T00:00:00+00:00") if since else 0
        return [r["mid"] for r in self.meta.execute("SELECT mid FROM message WHERE date >= ?", (ts,))]

    # ── what the client changes after the provider accepted it (SPEC §941.7) ──
    def set_flags(self, mid: str, *, seen: Optional[bool] = None, flagged: Optional[bool] = None) -> bool:
        sets, args = [], []                                # type: List[str], List[Any]
        if seen is not None:
            sets.append("seen=?")
            args.append(int(seen))
        if flagged is not None:
            sets.append("flagged=?")
            args.append(int(flagged))
        if not sets:
            return False
        cur = self.meta.execute(f"UPDATE message SET {', '.join(sets)} WHERE mid=?", args + [mid])
        self.meta.commit()
        return cur.rowcount > 0

    def containers_of(self, mid: str) -> List[str]:
        return [r["container"] for r in self.meta.execute(
            "SELECT ms.container FROM membership ms JOIN message m ON m.row=ms.row WHERE m.mid=?", (mid,))]

    def set_containers(self, mid: str, add: Sequence[str] = (), remove: Sequence[str] = ()) -> bool:
        r = self.meta.execute("SELECT row FROM message WHERE mid=?", (mid,)).fetchone()
        if r is None:
            return False
        self.meta.executemany("DELETE FROM membership WHERE row=? AND container=?", [(r["row"], c) for c in remove])
        self.meta.executemany("INSERT OR IGNORE INTO membership(row, container) VALUES (?,?)", [(r["row"], c) for c in add])
        self.meta.commit()
        return True

    def tag(self, mid: str, tag: str, on: bool = True) -> bool:
        """A label that only ERI knows (an ERI-side rule at `connect` depth): never written to the provider."""
        r = self.meta.execute("SELECT row FROM message WHERE mid=?", (mid,)).fetchone()
        if r is None:
            return False
        if on:
            self.meta.execute("INSERT OR IGNORE INTO local_tag(row, tag) VALUES (?,?)", (r["row"], tag[:60]))
        else:
            self.meta.execute("DELETE FROM local_tag WHERE row=? AND tag=?", (r["row"], tag[:60]))
        self.meta.commit()
        return True

    # ── full mode: one sealed blob per message, written tmp + fsync + rename (SPEC §941.3.3, §941.4.6) ──
    @property
    def blob_dir(self) -> str:
        return os.path.join(self.dir, "blobs")

    def _blob_path(self, mid: str) -> str:
        return os.path.join(self.blob_dir, crypto.mac(self.key, "blob|" + mid))

    def put_blob(self, mid: str, raw: bytes, *, stub: bool = False, job: str = "") -> int:
        """Store the message's raw bytes, sealed under the mailbox key. A stub keeps no bytes (too large: fetched on demand).
        Returns the bytes written. The name is a keyed hash: no id and no address is in a path."""
        name = crypto.mac(self.key, "blob|" + mid)
        if stub:
            self.meta.execute("INSERT INTO blob(mid, name, size, stub, job) VALUES (?,?,?,1,?) ON CONFLICT(mid) DO UPDATE SET stub=1, size=excluded.size",
                              (mid, name, len(raw) if raw else 0, job))
            self.meta.commit()
            return 0
        os.makedirs(self.blob_dir, mode=0o700, exist_ok=True)
        data = crypto.seal(self.key, self.mailbox, "blob|" + mid, raw)
        path = self._blob_path(mid)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        self.meta.execute("INSERT INTO blob(mid, name, size, stub, job) VALUES (?,?,?,0,?) ON CONFLICT(mid) DO UPDATE SET size=excluded.size, stub=0",
                          (mid, name, len(data), job))
        self.meta.commit()
        return len(data)

    def has_blob(self, mid: str) -> bool:
        r = self.meta.execute("SELECT stub FROM blob WHERE mid=?", (mid,)).fetchone()
        return r is not None and not r["stub"] and os.path.isfile(self._blob_path(mid))

    def blob_state(self, mid: str) -> str:
        """`none` | `stub` | `stored` (a row whose file is missing counts as `none`: the backfill fetches it again)."""
        r = self.meta.execute("SELECT stub FROM blob WHERE mid=?", (mid,)).fetchone()
        if r is None:
            return "none"
        if r["stub"]:
            return "stub"
        return "stored" if os.path.isfile(self._blob_path(mid)) else "none"

    def get_blob(self, mid: str) -> Optional[bytes]:
        """The raw message, or None. A blob that fails its authentication tag is deleted (the backfill re-queues it)."""
        if not self.has_blob(mid):
            return None
        try:
            with open(self._blob_path(mid), "rb") as fh:
                return crypto.open_sealed(self.key, self.mailbox, "blob|" + mid, fh.read())
        except OSError:
            return None
        except StoreUnavailable:
            self.drop_blob(mid)
            return None

    def drop_blob(self, mid: str) -> None:
        try:
            os.remove(self._blob_path(mid))
        except OSError:
            pass
        self.meta.execute("DELETE FROM blob WHERE mid=?", (mid,))

    def drop_all_blobs(self) -> Tuple[int, int]:
        """(count, bytes) removed: the `full` -> `index` switch. Rows, snippets and triage stay."""
        n, size = self.meta.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM blob WHERE stub=0").fetchone()
        shutil.rmtree(self.blob_dir, ignore_errors=True)
        self.meta.execute("DELETE FROM blob")
        self.meta.commit()
        return int(n), int(size)

    def drop_job_blobs(self, job: str) -> int:
        """`cancel?purge=true`: delete what one job brought, nothing else."""
        mids = [r["mid"] for r in self.meta.execute("SELECT mid FROM blob WHERE job=?", (job,))]
        for m in mids:
            self.drop_blob(m)
        self.meta.commit()
        return len(mids)

    def find_match(self, env: B.Envelope) -> Optional[str]:
        """The id of a message already stored under ANOTHER id that is this very message (same Message-ID, size and date: one
        message in two IMAP folders): the caller adds a membership instead of storing or downloading it twice."""
        if not env.message_id:
            return None
        match = crypto.mac(self.key, f"{env.message_id}|{env.size}|{_iso_ts(env.date)}")
        r = self.meta.execute("SELECT mid FROM message WHERE match_key=? AND mid<>? LIMIT 1", (match, env.id)).fetchone()
        return r["mid"] if r else None

    def blob_totals(self) -> Dict[str, int]:
        n, size, stubs = self.meta.execute(
            "SELECT SUM(stub=0), COALESCE(SUM(CASE WHEN stub=0 THEN size END),0), SUM(stub=1) FROM blob").fetchone()
        return {"blobs": int(n or 0), "bytes": int(size or 0), "stubs": int(stubs or 0)}

    def known(self, mids: Sequence[str]) -> set:
        if not mids:
            return set()
        return {r["mid"] for r in self.meta.execute("SELECT mid FROM message WHERE mid IN (%s)" % ",".join("?" * len(mids)), list(mids))}

    # ── state ──────────────────────────────────────────────────────────────
    def get_state(self, k: str, default: str = "") -> str:
        r = self.meta.execute("SELECT v FROM state WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set_state(self, **kv: str) -> None:
        self.meta.executemany("INSERT INTO state(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                              [(k, str(v)) for k, v in kv.items()])
        self.meta.commit()

    def audit(self, event: str, n: int = 0) -> None:
        self.meta.execute("INSERT INTO audit(ts, event, n) VALUES (?,?,?)", (int(time.time()), event[:40], int(n)))
        self.meta.commit()

    def audit_actions(self, rows: Sequence[Tuple[str, str, str, str, str]]) -> None:
        """(op, mid, target label id, actor, outcome) per message. Ids and stable codes only; every text is clipped."""
        now = int(time.time())
        self.meta.executemany("INSERT INTO action_audit(ts, op, mid, target, actor, outcome) VALUES (?,?,?,?,?,?)",
                              [(now, o[:20], m[:300], t[:64], a[:60], c[:40]) for o, m, t, a, c in rows])
        self.meta.commit()

    def audit_has_actor(self, actor: str) -> bool:
        return self.meta.execute("SELECT 1 FROM action_audit WHERE actor=? LIMIT 1", (actor[:60],)).fetchone() is not None

    def audit_tail(self, limit: int = 100) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.meta.execute("SELECT ts, op, mid, target, actor, outcome FROM action_audit ORDER BY rowid DESC LIMIT ?",
                                                   (max(1, min(limit, 1000)),))]

    # ── reads ──────────────────────────────────────────────────────────────
    def _item(self, r: sqlite3.Row) -> Dict[str, Any]:
        e = self._open(r["mid"], r["enc"])
        flags = (["seen"] if r["seen"] else []) + (["flagged"] if r["flagged"] else [])
        return {"id": r["mid"], "thread_id": r["thread"], "from": {"name": e.get("fn", ""), "addr": e.get("fa", "")},
                "to": e.get("to", []), "cc": e.get("cc", []), "subject": e.get("s", ""), "snippet": e.get("sn", ""),
                "date": _ts_iso(r["date"]), "flags": flags, "has_att": bool(r["has_att"]), "size": r["size"],
                "attachments": [{"id": a["id"], "name": a["n"], "size": a["z"], "mime": a["m"]} for a in e.get("at", [])],
                "containers": [m["container"] for m in
                               self.meta.execute("SELECT container FROM membership WHERE row=?", (r["row"],))],
                "triage": {"label": r["label"], "reason": r["reason"], "layer": r["layer"]},
                "message_id": e.get("mi", ""), "in_reply_to": e.get("ir", ""), "list_id": e.get("li", ""),
                "tags": [t["tag"] for t in self.meta.execute("SELECT tag FROM local_tag WHERE row=?", (r["row"],))]}

    def get(self, mid: str) -> Optional[Dict[str, Any]]:
        r = self.meta.execute("SELECT * FROM message WHERE mid=?", (mid,)).fetchone()
        return self._item(r) if r else None

    def thread(self, thread_id: str) -> List[Dict[str, Any]]:
        return [self._item(r) for r in self.meta.execute(
            "SELECT * FROM message WHERE thread=? ORDER BY date, row LIMIT 200", (thread_id,))]

    @staticmethod
    def _where(container: Optional[str], view: Optional[str], unread: bool) -> Tuple[str, List[Any]]:
        w, a = ["1=1"], []                                # type: List[str], List[Any]
        if container:
            w.append("m.row IN (SELECT row FROM membership WHERE container=?)")
            a.append(container)
        if view in _LABEL_VIEWS:
            w.append("m.label=?")
            a.append(view)
        elif view == "needs_reply":
            w.append("m.label='people' AND m.own=0 AND m.date=(SELECT MAX(x.date) FROM message x WHERE x.thread=m.thread)")
        elif view == "attachments":
            w.append("m.has_att=1")
        elif view == "unread":
            w.append("m.seen=0")
        if unread:
            w.append("m.seen=0")
        return " AND ".join(w), a

    def list(self, *, container: Optional[str] = None, view: Optional[str] = None, unread: bool = False,
             cursor: Optional[Dict[str, Any]] = None, limit: int = 50, rows: Optional[Sequence[int]] = None,
             has_att: bool = False, after: Optional[str] = None, before: Optional[str] = None
             ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Newest first, keyset-paged on (date, row): a message arriving meanwhile never shifts the next page.
        `after` / `before` are ISO dates (the day itself counts for `after`, not for `before`)."""
        where, args = self._where(container, view, unread)
        if has_att:
            where += " AND m.has_att=1"
        if after:
            where += " AND m.date >= ?"
            args.append(_iso_ts(after + "T00:00:00+00:00"))
        if before:
            where += " AND m.date < ?"
            args.append(_iso_ts(before + "T00:00:00+00:00"))
        if rows is not None:
            if not rows:
                return [], None
            where += " AND m.row IN (%s)" % ",".join("?" * len(rows))
            args += list(rows)
        if cursor:
            where += " AND (m.date < ? OR (m.date = ? AND m.row < ?))"
            args += [int(cursor.get("d", 0)), int(cursor.get("d", 0)), int(cursor.get("r", 0))]
        limit = max(1, min(int(limit), 100))
        # INDEXED BY: walk the date index newest first and stop at the page. Without it SQLite sorts every row that
        # passes the filter (measured 0.4 s for an Inbox of 200k messages, 30 ms with the index).
        got = self.meta.execute(f"SELECT m.* FROM message m INDEXED BY message_date WHERE {where} ORDER BY m.date DESC, m.row DESC LIMIT ?",
                                args + [limit + 1]).fetchall()
        more = len(got) > limit
        got = got[:limit]
        nxt = {"d": got[-1]["date"], "r": got[-1]["row"]} if more and got else None
        return [self._item(r) for r in got], nxt

    def search_rows(self, words: Sequence[str] = (), *, sender: Sequence[str] = (), subject: Sequence[str] = (),
                    limit: int = 2000) -> Optional[List[int]]:
        """Rows matching ALL the given terms: `words` anywhere (subject, sender, snippet, attachment names), `sender` in
        the sender column, `subject` in the subject column. Prefix match on each token. `None` when there is no index
        (search_index=off, or no FTS5): the caller then asks the provider. NO terms at all = `None` too: nothing to
        restrict (the caller filters on the neutral columns instead)."""
        if self.fts is None:
            return None
        def clean(v: str) -> str:
            return v.replace('"', " ").strip()
        parts = [f'"{clean(w)}"*' for w in words if clean(w)]
        parts += [f'sender : "{clean(w)}"*' for w in sender if clean(w)]
        parts += [f'subject : "{clean(w)}"*' for w in subject if clean(w)]
        if not parts:
            return None
        try:
            return [int(r[0]) for r in self.fts.execute("SELECT rowid FROM fts WHERE fts MATCH ? LIMIT ?", (" AND ".join(parts), limit))]
        except sqlite3.Error:
            return []

    def search_page(self, words: Sequence[str] = (), *, sender: Sequence[str] = (), subject: Sequence[str] = (),
                    container: Optional[str] = None, unread: bool = False, has_att: bool = False,
                    after: Optional[str] = None, before: Optional[str] = None,
                    cursor: Optional[Dict[str, Any]] = None, limit: int = 50
                    ) -> Optional[Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]]:
        """Search the WHOLE stored archive, newest first, keyset-paged on (date, row): the same contract as `list`,
        with the words applied inside the same statement. No cap on the number of matches (the earlier `search_rows`
        kept the first 2000 matches in index order and sorted only those: a common word over a big mailbox silently
        lost mail, and not the oldest). `None` when there is no index to ask (`search_index=off`, no FTS5), or no
        term at all: the caller then uses `list` or the provider."""
        if self.fts is None or not self._attached:
            return None

        def clean(v: str) -> str:
            return v.replace('"', " ").strip()
        parts = [f'"{clean(w)}"*' for w in words if clean(w)]
        parts += [f'sender : "{clean(w)}"*' for w in sender if clean(w)]
        parts += [f'subject : "{clean(w)}"*' for w in subject if clean(w)]
        if not parts:
            return None
        where, args = self._where(container, None, unread)
        if has_att:
            where += " AND m.has_att=1"
        if after:
            where += " AND m.date >= ?"
            args.append(_iso_ts(after + "T00:00:00+00:00"))
        if before:
            where += " AND m.date < ?"
            args.append(_iso_ts(before + "T00:00:00+00:00"))
        if cursor:
            where += " AND (m.date < ? OR (m.date = ? AND m.row < ?))"
            args += [int(cursor.get("d", 0)), int(cursor.get("d", 0)), int(cursor.get("r", 0))]
        limit = max(1, min(int(limit), 100))
        # The inner statement walks the date index newest first and keeps the rows the index says match, stopping at the
        # page: ~10 ms for a word in half of a 200k mailbox, ~6 ms for a word nobody used (it reads the whole index). The
        # outer one fetches only those rows. (Sorting every match instead measured 160 ms and 430 ms at the same size.)
        sql = ("SELECT o.* FROM message o WHERE o.row IN (SELECT m.row FROM message m INDEXED BY message_date "
               f"WHERE {where} AND m.row IN (SELECT rowid FROM f.fts WHERE fts MATCH ?) ORDER BY m.date DESC, m.row DESC LIMIT ?) "
               "ORDER BY o.date DESC, o.row DESC")
        try:
            got = self.meta.execute(sql, args + [" AND ".join(parts), limit + 1]).fetchall()
        except sqlite3.OperationalError as e:
            if "fts5" in str(e).lower() or "syntax" in str(e).lower() or "no such column" in str(e).lower():
                return [], None                               # a query FTS5 cannot parse: no results, not a 500
            raise
        more = len(got) > limit
        got = got[:limit]
        nxt = {"d": got[-1]["date"], "r": got[-1]["row"]} if more and got else None
        return [self._item(r) for r in got], nxt

    def archive_status(self) -> Dict[str, Any]:
        """Structure and counts only, never a subject or an address: how much of the mailbox this store holds, how far
        back, and whether the search index is in step with the rows (`fts_missing` > 0 asks for `reindex`)."""
        c = self.meta
        n, lo, hi = c.execute("SELECT COUNT(*), MIN(NULLIF(date,0)), MAX(date) FROM message").fetchone()
        fts_rows = None
        if self.fts is not None:
            try:
                fts_rows = int(self.fts.execute("SELECT COUNT(*) FROM fts_docsize").fetchone()[0])
            except sqlite3.Error:
                fts_rows = None
        return {"messages": int(n), "oldest": _ts_iso(lo) if lo else None, "newest": _ts_iso(hi) if hi else None,
                "fts_rows": fts_rows, "fts_missing": max(0, int(n) - fts_rows) if fts_rows is not None else None,
                "threads": int(c.execute("SELECT COUNT(DISTINCT thread) FROM message WHERE thread<>''").fetchone()[0]),
                "containers": {r[0]: r[1] for r in c.execute("SELECT container, COUNT(*) FROM membership GROUP BY container")}}

    def reindex(self, batch: int = 500) -> int:
        """Rebuild the search rows of messages that have none (a crash between the two commits, or an index file that
        was lost). Returns how many were added. The index is derived data: this never changes a message."""
        if self.fts is None:
            return 0
        have = {int(r[0]) for r in self.fts.execute("SELECT id FROM fts_docsize")}
        todo = [r for r in self.meta.execute("SELECT row, mid, enc FROM message") if int(r["row"]) not in have]
        done = 0
        with self.bulk():
            for r in todo:
                e = self._open(r["mid"], r["enc"])
                names = " ".join(a.get("n", "") for a in e.get("at", []))
                self.fts.execute("INSERT INTO fts(rowid, subject, sender, snippet, atts) VALUES (?,?,?,?,?)",
                                 (int(r["row"]), e.get("s", ""), f'{e.get("fn", "")} {e.get("fa", "")}', e.get("sn", ""), names))
                done += 1
        return done

    def counts(self, container: Optional[str] = None) -> Dict[str, Any]:
        """Totals and the smart views' counts, over one container (the Inbox: the sent mail stored for `needs_reply`
        must not count as mail to read) or over everything."""
        c = self.meta
        where0, args0 = self._where(container, None, False)
        total = c.execute(f"SELECT COUNT(*) FROM message m WHERE {where0}", args0).fetchone()[0]
        unread = c.execute(f"SELECT COUNT(*) FROM message m WHERE {where0} AND m.seen=0", args0).fetchone()[0]
        views: Dict[str, int] = {}
        for v in VIEWS:
            where, args = self._where(container, v, False)
            views[v] = c.execute(f"SELECT COUNT(*) FROM message m WHERE {where}", args).fetchone()[0]
        containers = {r[0]: [r[1], r[2]] for r in c.execute(
            "SELECT ms.container, COUNT(*), SUM(CASE WHEN m.seen=0 THEN 1 ELSE 0 END) FROM membership ms "
            "JOIN message m ON m.row=ms.row GROUP BY ms.container")}
        return {"messages": total, "unread": unread, "views": views, "containers": containers}

    def ids_in(self, container: str, since: Optional[str] = None) -> List[str]:
        """Stored ids that are members of `container` (optionally dated inside the window)."""
        ts = _iso_ts(since + "T00:00:00+00:00") if since else 0
        return [r["mid"] for r in self.meta.execute(
            "SELECT m.mid FROM message m JOIN membership ms ON ms.row=m.row WHERE ms.container=? AND m.date >= ?", (container, ts))]

    def usage(self) -> Dict[str, Any]:
        def size(n: str) -> int:
            try:
                return sum(os.path.getsize(os.path.join(self.dir, f)) for f in os.listdir(self.dir) if f.startswith(n))
            except OSError:
                return 0
        return {"messages": self.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0],
                "bytes": {"metadata": size("meta.db"), "search_index": size("fts.db"), "blobs": self.blob_totals()["bytes"]},
                "blobs": self.blob_totals(),
                "free_bytes": shutil.disk_usage(self.dir).free}

    # ── deleting ───────────────────────────────────────────────────────────
    def delete_all(self) -> None:
        """Rows, index, files and the mailbox's data key (crypto-shredding). The only deletion path besides retention."""
        self.close()
        _drop_key(self.person_dir, self.mailbox)
        shutil.rmtree(self.dir, ignore_errors=True)


# Every method of the store runs under its lock: an upsert (several statements, then a commit) is never cut in
# half by a request thread, and a read never sees another thread's statement reset its rows.
for _name, _fn in list(vars(MailStore).items()):
    if inspect.isfunction(_fn) and not _name.startswith("__"):
        setattr(MailStore, _name, _serialised(_fn))
del _name, _fn
