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
from . import atext as AT
from . import backend as B
from . import crypto, safe
from . import threads as T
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

# Migration 3 (ERI Mail M2a): the conversation layer. `ckey` groups messages into conversations (see threads.py);
# `conv` is ONE ROW PER CONVERSATION, kept in step by `_refresh_conv`, so the unified inbox reads a page of
# conversations from an index instead of grouping 100k messages; `conv_ctr` is its container membership, indexed by
# date so a label or the Inbox is a keyset walk too. Nothing here holds text: keyed hashes and numbers only.
_SCHEMA_3 = """
CREATE TABLE IF NOT EXISTS conv (
  crow INTEGER PRIMARY KEY,
  ckey TEXT NOT NULL UNIQUE,
  last_date INTEGER NOT NULL DEFAULT 0,
  first_date INTEGER NOT NULL DEFAULT 0,
  last_row INTEGER NOT NULL DEFAULT 0,
  n INTEGER NOT NULL DEFAULT 0,
  unread INTEGER NOT NULL DEFAULT 0,
  flagged INTEGER NOT NULL DEFAULT 0,
  att INTEGER NOT NULL DEFAULT 0,
  last_label TEXT NOT NULL DEFAULT 'unknown',
  last_sender_hash TEXT NOT NULL DEFAULT '',
  own_last INTEGER NOT NULL DEFAULT 0,
  snooze_until INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS conv_date ON conv(last_date DESC, crow DESC);
CREATE INDEX IF NOT EXISTS conv_unread ON conv(last_date DESC, crow DESC) WHERE unread > 0;
CREATE INDEX IF NOT EXISTS conv_flagged ON conv(last_date DESC, crow DESC) WHERE flagged > 0;
CREATE INDEX IF NOT EXISTS conv_snoozed ON conv(snooze_until) WHERE snooze_until > 0;
CREATE TABLE IF NOT EXISTS conv_ctr (crow INTEGER NOT NULL, container TEXT NOT NULL, last_date INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(crow, container));
CREATE INDEX IF NOT EXISTS conv_ctr_date ON conv_ctr(container, last_date DESC, crow DESC);
CREATE TABLE IF NOT EXISTS mref (row INTEGER NOT NULL, h TEXT NOT NULL, PRIMARY KEY(row, h));
CREATE INDEX IF NOT EXISTS mref_h ON mref(h);
CREATE TABLE IF NOT EXISTS part (row INTEGER NOT NULL, h TEXT NOT NULL, PRIMARY KEY(row, h));
CREATE INDEX IF NOT EXISTS part_h ON part(h, row);
CREATE TABLE IF NOT EXISTS sender_pref (sender_hash TEXT PRIMARY KEY, category TEXT NOT NULL, enc BLOB NOT NULL, ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS embedding (row INTEGER PRIMARY KEY, model TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL);
"""


def _migrate_3(conn: sqlite3.Connection) -> None:
    for col, decl in (("ckey", "TEXT NOT NULL DEFAULT ''"), ("mhash", "TEXT NOT NULL DEFAULT ''"),
                      ("shash", "TEXT NOT NULL DEFAULT ''")):
        _sqlite_migrate.add_column(conn, "message", col, decl)
    for stmt in _SCHEMA_3.split(";\n"):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute("UPDATE message SET ckey = CASE WHEN thread <> '' THEN 'p:' || thread ELSE 'i:' || mid END WHERE ckey = ''")
    conn.execute("CREATE INDEX IF NOT EXISTS message_ckey ON message(ckey, date)")
    conn.execute("CREATE INDEX IF NOT EXISTS message_mhash ON message(mhash) WHERE mhash <> ''")
    conn.execute("CREATE INDEX IF NOT EXISTS message_shash ON message(shash, date) WHERE shash <> ''")
    _rebuild_conv(conn)


def _rebuild_conv(conn: sqlite3.Connection) -> None:
    """Every conversation row from the message rows (the migration, and `MailStore.rebuild_conversations`). Keeps the
    snooze state of the keys that survive."""
    snooze = {r[0]: r[1] for r in conn.execute("SELECT ckey, snooze_until FROM conv WHERE snooze_until > 0")}
    conn.execute("DELETE FROM conv_ctr")
    conn.execute("DELETE FROM conv")
    conn.execute(
        "INSERT INTO conv(ckey, last_date, first_date, last_row, n, unread, flagged, att, last_label, last_sender_hash, own_last) "
        "SELECT ckey, date, fdate, row, n, unread, flagged, att, label, sender_hash, own FROM ("
        " SELECT ckey, date, row, label, sender_hash, own,"
        "  ROW_NUMBER() OVER (PARTITION BY ckey ORDER BY date DESC, row DESC) AS rn,"
        "  COUNT(*) OVER (PARTITION BY ckey) AS n, SUM(seen = 0) OVER (PARTITION BY ckey) AS unread,"
        "  SUM(flagged) OVER (PARTITION BY ckey) AS flagged, SUM(has_att) OVER (PARTITION BY ckey) AS att,"
        "  MIN(date) OVER (PARTITION BY ckey) AS fdate FROM message) WHERE rn = 1")
    conn.execute("INSERT OR IGNORE INTO conv_ctr(crow, container, last_date) "
                 "SELECT DISTINCT c.crow, ms.container, c.last_date FROM conv c JOIN message m ON m.ckey = c.ckey "
                 "JOIN membership ms ON ms.row = m.row")
    for k, until in snooze.items():
        conn.execute("UPDATE conv SET snooze_until=? WHERE ckey=?", (until, k))


_MIGRATIONS = [_sqlite_migrate.Migration(1, "base", sql=_SCHEMA), _sqlite_migrate.Migration(2, "action_audit", sql=_ACTION_AUDIT),
               _sqlite_migrate.Migration(3, "conversations", fn=_migrate_3)]
FTS_SCHEMA = 2        # 1: subject, sender, snippet, atts; 2: + rcpt. An index below it is rebuilt (`reindex`), visibly: see `index_state`.
_EXPECT = {"message": ("row", "date", "thread", "match_key"), "membership": ("row", "container"),
           "state": ("k", "v"), "audit": ("ts", "event", "n"), "blob": ("mid", "name", "size", "stub", "job"),
           "job": ("id", "kind", "state", "want_pause"), "job_error": ("job", "mid", "code", "ts"),
           "undo": ("id", "ts", "ops", "done"), "rule": ("id", "ord", "doc", "ran", "touched", "previewed"),
           "local_tag": ("row", "tag"), "action_audit": ("ts", "op", "mid", "target", "actor", "outcome"),
           "conv": ("crow", "ckey", "last_date", "snooze_until"),
           "conv_ctr": ("crow", "container", "last_date"), "mref": ("row", "h"), "part": ("row", "h"),
           "sender_pref": ("sender_hash", "category", "enc"), "embedding": ("row", "model", "dim", "vec")}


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


class _StoreLookup:
    """`threads.Lookup` over one mailbox's metadata (hashes only)."""

    def __init__(self, st: "MailStore"):
        self.st = st

    def keys_of_msgids(self, hashes: Sequence[str]) -> set:
        if not hashes:
            return set()
        q = ",".join("?" * len(hashes))
        return {r[0] for r in self.st.meta.execute(f"SELECT DISTINCT ckey FROM message WHERE mhash IN ({q}) AND ckey<>''", list(hashes))}

    def keys_citing(self, own_hash: str) -> set:
        return {r[0] for r in self.st.meta.execute(
            "SELECT DISTINCT m.ckey FROM mref r JOIN message m ON m.row=r.row WHERE r.h=? AND m.ckey<>''", (own_hash,))}

    def keys_by_subject(self, subject_hash: str, ts: int, window_s: int, people: Sequence[str]) -> set:
        if not people:
            return set()
        q = ",".join("?" * len(people))
        return {r[0] for r in self.st.meta.execute(
            f"SELECT DISTINCT m.ckey FROM message m WHERE m.shash=? AND m.date BETWEEN ? AND ? AND m.ckey<>'' AND "
            f"EXISTS (SELECT 1 FROM part p WHERE p.row=m.row AND p.h IN ({q})) LIMIT 8",
            [subject_hash, ts - window_s, ts + window_s] + list(people))}


RECLAIM_MAX = 20000


def reclaim_pages() -> int:
    """`MAIL_STORE_RECLAIM_PAGES`: free pages given back per deletion (0 = off, the default; at most 20000 = about 80 MB)."""
    try:
        return max(0, min(RECLAIM_MAX, int((os.environ.get("MAIL_STORE_RECLAIM_PAGES") or "0").strip() or 0)))
    except ValueError:
        return 0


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
        self._fts_rebuilt = self._fts_fresh = False
        self._att: Optional[AT.AttIndex] = None
        self._att_on = self.get_state("att_on") == "1"            # the person switched attachment text on for this mailbox
        if search_index:
            fts = self._open_fts()
            self.fts = _LockedConn(fts, self.lock) if fts is not None else None
            if self.fts is not None:
                if self._fts_rebuilt:
                    self.set_state(fts_rcpt="0")
                elif self._fts_fresh and not self.get_state("fts_rcpt"):
                    n = self.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0]
                    self.set_state(fts_rcpt="1" if n == 0 else "0", **({"fts_schema": str(FTS_SCHEMA)} if n == 0 else {}))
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
            # a brand-new database gives free pages back with `PRAGMA incremental_vacuum` instead of only ever growing;
            # a no-op on an existing one (converting is an opt-in command: `python -m assist.mailclient.maint`)
            c.execute("PRAGMA auto_vacuum=INCREMENTAL")
            c.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        return c

    def _open_fts(self) -> Optional[sqlite3.Connection]:
        try:
            c = self._connect(os.path.join(self.dir, "fts.db"))
            cols = [r[1] for r in c.execute("PRAGMA table_info(fts)")]
            fresh = not cols
            if cols and "rcpt" not in cols:              # an index from before M2a: rebuilt by `reindex` (no `to:` until then)
                c.execute("DROP TABLE fts")
                c.commit()
                self._fts_rebuilt = True
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(subject, sender, snippet, atts, rcpt, content='', "
                      "contentless_delete=1, tokenize='unicode61 remove_diacritics 2')")
            if fresh:
                self._fts_fresh = True
            return c
        except sqlite3.Error:                 # no FTS5 / no contentless_delete in this build: search = the provider's
            return None

    def close(self) -> None:
        if self._att is not None:
            self._att.close()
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
        row = c.execute("SELECT row, ckey FROM message WHERE mid=?", (env.id,)).fetchone()
        if row is None and match:
            old = c.execute("SELECT row, mid, ckey FROM message WHERE match_key=?", (match,)).fetchone()
            if old is not None and old["mid"].split(".")[0] == env.id.split(".")[0]:
                row = old
        # the conversation: see threads.py. A stored non-Gmail message keeps its key (a re-sync never regroups it).
        gmail = env.id.startswith("g:")
        mh = crypto.mac(self.key, env.message_id) if env.message_id else ""
        ns = T.norm_subject(env.subject)
        sh = crypto.mac(self.key, ns) if ns else ""
        refs = [crypto.mac(self.key, r) for r in T.message_ids(env.in_reply_to, " ".join(env.references))]
        people = self._people(env)
        old_key = (row["ckey"] if row is not None else "") or ""
        if row is not None and old_key and not gmail:
            pl = T.Placement(old_key)
        else:
            pl = T.place(provider_thread=env.thread_id, is_gmail=gmail, own_hash=mh, ref_hashes=refs, subject=env.subject, ts=ts,
                         people=people, fallback_id_hash=crypto.mac(self.key, env.id), lookup=_StoreLookup(self), subject_hash=sh)
        ckey = pl.key
        if row is not None:
            rid = int(row["row"])
            c.execute("UPDATE message SET mid=?, thread=?, date=?, seen=?, flagged=?, has_att=?, size=?, own=?, "
                      "label=?, conf=?, reason=?, layer=?, sender_hash=?, match_key=?, enc=?, ckey=?, mhash=?, shash=? WHERE row=?",
                      (env.id, env.thread_id, ts, int(env.seen), int(env.flagged), int(env.has_attachment), env.size,
                       own, label, conf, reason, layer, sender, match, self._seal(env.id, enc), ckey, mh, sh, rid))
        else:
            cur = c.execute("INSERT INTO message(mid, thread, date, seen, flagged, has_att, size, own, label, conf, reason, "
                            "layer, sender_hash, match_key, enc, ckey, mhash, shash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (env.id, env.thread_id, ts, int(env.seen), int(env.flagged), int(env.has_attachment),
                             env.size, own, label, conf, reason, layer, sender, match, self._seal(env.id, enc), ckey, mh, sh))
            rid = int(cur.lastrowid)
        c.execute("DELETE FROM membership WHERE row=?", (rid,))
        c.executemany("INSERT OR IGNORE INTO membership(row, container) VALUES (?,?)",
                      [(rid, x) for x in env.containers[:50]])
        c.execute("DELETE FROM mref WHERE row=?", (rid,))
        c.execute("DELETE FROM part WHERE row=?", (rid,))
        c.executemany("INSERT OR IGNORE INTO mref(row, h) VALUES (?,?)", [(rid, h) for h in refs])
        c.executemany("INSERT OR IGNORE INTO part(row, h) VALUES (?,?)", [(rid, h) for h in people])
        touched = {ckey}
        if old_key and old_key != ckey:
            touched.add(old_key)
        for k in pl.merge:                                   # two chains turned out to be one: re-key the others
            c.execute("UPDATE message SET ckey=? WHERE ckey=?", (ckey, k))
            c.execute("DELETE FROM conv_ctr WHERE crow IN (SELECT crow FROM conv WHERE ckey=?)", (k,))
            c.execute("DELETE FROM conv WHERE ckey=?", (k,))
        for k in touched:
            self._refresh_conv(k)
        if not self._bulk:
            c.commit()
        self._index(rid, env)
        if self._att_on:
            self.att.link_message(rid, [(a.id, a.name, a.size, a.mime) for a in env.attachments[:50]])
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
            self.fts.execute("INSERT INTO fts(rowid, subject, sender, snippet, atts, rcpt) VALUES (?,?,?,?,?,?)",
                             (rid, env.subject, f"{env.from_name} {env.from_addr}", env.snippet,
                              " ".join(a.name for a in env.attachments), " ".join(list(env.to[:30]) + list(env.cc[:30]))))
            if not self._bulk:
                self.fts.commit()
        except sqlite3.Error:
            pass

    def _people(self, env: B.Envelope) -> List[str]:
        """Keyed hashes of the correspondents (sender, To, Cc) other than the mailbox's own addresses."""
        out: List[str] = []
        for a in [env.from_addr] + list(env.to[:30]) + list(env.cc[:30]):
            if a:
                h = crypto.mac(self.key, a)
                if h not in self.own and h not in out:
                    out.append(h)
        return out

    def _refresh_conv(self, ckey: str) -> None:
        """Recompute one conversation row (and its containers) from its messages; delete it when none are left.
        Keeps the snooze state."""
        c = self.meta
        rows = c.execute("SELECT row, date, seen, flagged, has_att, own, label, sender_hash FROM message WHERE ckey=? "
                         "ORDER BY date, row", (ckey,)).fetchall()
        old = c.execute("SELECT crow FROM conv WHERE ckey=?", (ckey,)).fetchone()
        if not rows:
            if old is not None:
                c.execute("DELETE FROM conv_ctr WHERE crow=?", (old["crow"],))
                c.execute("DELETE FROM conv WHERE crow=?", (old["crow"],))
            return
        last = rows[-1]
        vals = (last["date"], rows[0]["date"], last["row"], len(rows), sum(1 for r in rows if not r["seen"]),
                sum(1 for r in rows if r["flagged"]), sum(1 for r in rows if r["has_att"]), last["label"],
                last["sender_hash"], int(last["own"]))
        if old is None:
            cur = c.execute("INSERT INTO conv(ckey, last_date, first_date, last_row, n, unread, flagged, att, last_label, "
                            "last_sender_hash, own_last) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (ckey,) + vals)
            crow = int(cur.lastrowid)
        else:
            crow = int(old["crow"])
            c.execute("UPDATE conv SET last_date=?, first_date=?, last_row=?, n=?, unread=?, flagged=?, att=?, last_label=?, "
                      "last_sender_hash=?, own_last=? WHERE crow=?", vals + (crow,))
        c.execute("DELETE FROM conv_ctr WHERE crow=?", (crow,))
        c.execute("INSERT OR IGNORE INTO conv_ctr(crow, container, last_date) SELECT DISTINCT ?, ms.container, ? FROM membership ms "
                  "JOIN message m ON m.row=ms.row WHERE m.ckey=?", (crow, last["date"], ckey))

    def _ckey_of_row(self, rid: int) -> str:
        r = self.meta.execute("SELECT ckey FROM message WHERE row=?", (rid,)).fetchone()
        return r["ckey"] if r else ""

    def remove(self, mids: Iterable[str]) -> int:
        n = 0
        for mid in mids:
            r = self.meta.execute("SELECT row FROM message WHERE mid=?", (mid,)).fetchone()
            if r is None:
                continue
            self.drop_blob(mid)
            ck = self._ckey_of_row(r["row"])
            self.meta.execute("DELETE FROM local_tag WHERE row=?", (r["row"],))
            self.meta.execute("DELETE FROM membership WHERE row=?", (r["row"],))
            self.meta.execute("DELETE FROM mref WHERE row=?", (r["row"],))
            self.meta.execute("DELETE FROM part WHERE row=?", (r["row"],))
            self.meta.execute("DELETE FROM message WHERE row=?", (r["row"],))
            if self._att is not None or AT.AttIndex(self.dir, self.key, self.mailbox, self.lock).exists():
                self.att.forget_rows([r["row"]])             # its attachment text, words and links go with it
            from . import filing as _filing
            _filing.drop_for_messages(self.dir, [mid])      # and its ERI Files proposals
            if ck:
                self._refresh_conv(ck)
            if self.fts is not None:
                try:
                    self.fts.execute("DELETE FROM fts WHERE rowid=?", (r["row"],))
                except sqlite3.Error:
                    pass
            n += 1
        self.meta.commit()
        if self.fts is not None:
            self.fts.commit()
        if n:
            self.reclaim()
        return n

    def reclaim(self) -> int:
        """Gives a bounded number of free pages back to the disk after messages were deleted: `PRAGMA incremental_vacuum(N)` on `meta.db`
        and `fts.db`, N = `MAIL_STORE_RECLAIM_PAGES` per call. **Off by default** (0, nothing runs). A no-op on a store that was not made
        `auto_vacuum=INCREMENTAL` (convert it with `python -m assist.mailclient.maint`), inside `bulk()`, or when a database is busy: the
        pages simply wait for the next deletion. Returns the pages freed."""
        n = reclaim_pages()
        if not n or self._bulk:
            return 0
        freed = 0
        for conn in (self.meta, self.fts):
            if conn is None:
                continue
            try:
                if conn.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
                    continue
                before = conn.execute("PRAGMA freelist_count").fetchone()[0]
                if before:
                    conn.executescript(f"PRAGMA incremental_vacuum({int(n)});")     # `execute` would step it once: one page
                    conn.commit()
                    freed += before - conn.execute("PRAGMA freelist_count").fetchone()[0]
            except sqlite3.Error:
                continue
        return freed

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
        r = self.meta.execute("SELECT ckey FROM message WHERE mid=?", (mid,)).fetchone()
        if r is not None and r["ckey"]:
            self._refresh_conv(r["ckey"])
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
        ck = self._ckey_of_row(r["row"])
        if ck:
            self._refresh_conv(ck)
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
        return safe.row({"id": r["mid"], "thread_id": r["thread"], "from": {"name": e.get("fn", ""), "addr": e.get("fa", "")},
                "to": e.get("to", []), "cc": e.get("cc", []), "subject": e.get("s", ""), "snippet": e.get("sn", ""),
                "date": _ts_iso(r["date"]), "flags": flags, "has_att": bool(r["has_att"]), "size": r["size"],
                "attachments": [{"id": a["id"], "name": a["n"], "size": a["z"], "mime": a["m"]} for a in e.get("at", [])],
                "containers": [m["container"] for m in
                               self.meta.execute("SELECT container FROM membership WHERE row=?", (r["row"],))],
                "triage": {"label": r["label"], "reason": r["reason"], "layer": r["layer"]},
                "message_id": e.get("mi", ""), "in_reply_to": e.get("ir", ""), "list_id": e.get("li", ""),
                "tags": [t["tag"] for t in self.meta.execute("SELECT tag FROM local_tag WHERE row=?", (r["row"],))]})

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
                    filename: Sequence[str] = (), container: Optional[str] = None, unread: bool = False, has_att: bool = False,
                    after: Optional[str] = None, before: Optional[str] = None,
                    cursor: Optional[Dict[str, Any]] = None, limit: int = 50,
                    att_words: Sequence[str] = ()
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
        parts += [f'atts : "{clean(w)}"*' for w in filename if clean(w)]
        if not parts and not att_words:
            return None
        where, args = self._where(container, None, unread)
        if att_words:                                           # `attachment:word`: rows named by the attachment-text index
            rows = self.att_rows(att_words)
            if not rows:
                return [], None
            where += " AND m.row IN (SELECT value FROM json_each(?))"
            args.append(json.dumps(sorted(rows)))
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
        match_sql = " AND m.row IN (SELECT rowid FROM f.fts WHERE fts MATCH ?)" if parts else ""
        sql = ("SELECT o.* FROM message o WHERE o.row IN (SELECT m.row FROM message m INDEXED BY message_date "
               f"WHERE {where}{match_sql} ORDER BY m.date DESC, m.row DESC LIMIT ?) "
               "ORDER BY o.date DESC, o.row DESC")
        try:
            got = self.meta.execute(sql, args + ([" AND ".join(parts)] if parts else []) + [limit + 1]).fetchall()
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

    def reindex(self, batch: int = 500, limit: Optional[int] = None) -> int:
        """Rebuild the search rows of messages that have none (a crash between the two commits, an index file that was lost,
        or one dropped by a schema change). Returns how many were added. The index is derived data: this never changes a
        message. It commits every `batch` rows (so a 40,000-message archive never holds the store's lock for the whole run and a
        stop loses at most one batch) and, with `limit`, stops after that many: call it again to continue. `fts_rcpt` is set to
        `1` only once no message is left without a row, so the status keeps saying `rebuilding` until then."""
        if self.fts is None:
            return 0
        with self.lock:
            have = {int(r[0]) for r in self.fts.execute("SELECT id FROM fts_docsize")}
            todo = [int(r[0]) for r in self.meta.execute("SELECT row FROM message ORDER BY row") if int(r[0]) not in have]
        if limit is not None:
            todo = todo[:max(0, limit)]
        done = 0
        for i in range(0, len(todo), max(1, batch)):
            with self.bulk():
                for rid in todo[i:i + batch]:
                    r = self.meta.execute("SELECT row, mid, enc FROM message WHERE row=?", (rid,)).fetchone()
                    if r is None:
                        continue
                    e = self._open(r["mid"], r["enc"])
                    names = " ".join(a.get("n", "") for a in e.get("at", []))
                    self.fts.execute("DELETE FROM fts WHERE rowid=?", (int(r["row"]),))     # as `_index` does: a row indexed meanwhile is replaced, never doubled
                    self.fts.execute("INSERT INTO fts(rowid, subject, sender, snippet, atts, rcpt) VALUES (?,?,?,?,?,?)",
                                     (int(r["row"]), e.get("s", ""), f'{e.get("fn", "")} {e.get("fa", "")}', e.get("sn", ""), names,
                                      " ".join(list(e.get("to", [])) + list(e.get("cc", [])))))
                    done += 1
        if self.index_state(detail=True).get("missing") == 0:
            self.set_state(fts_rcpt="1", fts_schema=str(FTS_SCHEMA))
        return done

    # ── conversations (ERI Mail M2a): one row per conversation, newest first ──────────────────────────
    def index_state(self, detail: bool = False) -> Dict[str, Any]:
        """What the search index is doing, for the status view (never silent). `state`: `off` (no index file or no FTS5),
        `rebuilding` (the index predates the current schema: `to:` is answered by the provider until `reindex` ran), `ready`;
        with `detail` also `behind` (some messages have no search row yet) and `missing`. The plain form reads one state key
        (the status is polled on every list); the counts walk both databases, so only the archive view asks for them.
        `schema` is the version this code writes."""
        if self.fts is None:
            return {"state": "off", "schema": FTS_SCHEMA}
        state = "rebuilding" if self.get_state("fts_rcpt") != "1" else "ready"   # `fts_rcpt` = 1: built at schema 2 or later
        if not detail:
            if state == "ready":
                return {"state": state, "schema": FTS_SCHEMA}
            try:                                                   # progress of the rebuild only (additive): done of total rows, for the client's one-line banner
                total = int(self.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0])
                done = min(total, int(self.fts.execute("SELECT COUNT(*) FROM fts_docsize").fetchone()[0]))
            except sqlite3.Error:
                return {"state": state, "schema": FTS_SCHEMA}
            return {"state": state, "schema": FTS_SCHEMA, "done": done, "total": total}
        try:
            missing = max(0, int(self.meta.execute("SELECT COUNT(*) FROM message").fetchone()[0])
                          - int(self.fts.execute("SELECT COUNT(*) FROM fts_docsize").fetchone()[0]))
        except sqlite3.Error:
            return {"state": state, "schema": FTS_SCHEMA, "missing": None}
        return {"state": "behind" if (missing and state == "ready") else state, "schema": FTS_SCHEMA, "missing": missing}

    def to_indexed(self) -> bool:
        """`to:` can be answered by the index (an index from before M2a has no recipients column until `reindex`)."""
        return self.fts is not None and self.get_state("fts_rcpt") == "1"

    @staticmethod
    def _conv_where(c: str, *, labels: Sequence[str], unread: bool, starred: bool, has_att: bool, after: Optional[str],
                    before: Optional[str], view: Optional[str], snoozed: str, now: int) -> Tuple[List[str], List[Any]]:
        w: List[str] = []
        a: List[Any] = []
        if unread:
            w.append(f"{c}.unread > 0")
        if starred:
            w.append(f"{c}.flagged > 0")
        if has_att:
            w.append(f"{c}.att > 0")
        if after:
            w.append(f"{c}.last_date >= ?")
            a.append(_iso_ts(after + "T00:00:00+00:00"))
        if before:
            w.append(f"{c}.last_date < ?")
            a.append(_iso_ts(before + "T00:00:00+00:00"))
        for lab in labels:
            w.append(f"EXISTS (SELECT 1 FROM conv_ctr y WHERE y.crow = {c}.crow AND y.container = ?)")
            a.append(lab)
        eff = f"COALESCE(sp.category, {c}.last_label)"
        if view in _LABEL_VIEWS:
            w.append(f"{eff} = ?")
            a.append(view)
        elif view == "needs_reply":
            w.append(f"{eff} = 'people' AND {c}.own_last = 0")
        elif view == "attachments":
            w.append(f"{c}.att > 0")
        elif view == "unread":
            w.append(f"{c}.unread > 0")
        if snoozed == "only":
            w.append(f"{c}.snooze_until > ?")
            a.append(now)
        elif snoozed != "include":
            w.append(f"{c}.snooze_until <= ?")
            a.append(now)
        return w, a

    def list_threads(self, *, container: Optional[str] = None, labels: Sequence[str] = (), unread: bool = False,
                     starred: bool = False, has_att: bool = False, after: Optional[str] = None, before: Optional[str] = None,
                     view: Optional[str] = None, snoozed: str = "hide", now: Optional[int] = None,
                     cursor: Optional[Dict[str, Any]] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """Up to `limit` conversations (plain dicts of the numbers, no text), newest first, strictly AFTER `cursor`
        (`{"d": last_date, "r": crow}`) in the order (last_date, crow) descending. The caller asks for one more than it
        shows to know whether there is a next page, and passes the rows through `hydrate_threads`."""
        now = int(time.time()) if now is None else now
        w, a = self._conv_where("c", labels=labels, unread=unread, starred=starred, has_att=has_att, after=after,
                                before=before, view=view, snoozed=snoozed, now=now)
        if container:
            src = "conv_ctr x JOIN conv c ON c.crow = x.crow"
            w.insert(0, "x.container = ?")
            a.insert(0, container)
            dcol, rcol = "x.last_date", "x.crow"
        else:
            src, dcol, rcol = "conv c", "c.last_date", "c.crow"
        if view in _LABEL_VIEWS or view == "needs_reply":
            src += " LEFT JOIN sender_pref sp ON sp.sender_hash = c.last_sender_hash"
        if cursor:
            w.append(f"({dcol} < ? OR ({dcol} = ? AND {rcol} < ?))")
            a += [int(cursor.get("d", 0)), int(cursor.get("d", 0)), int(cursor.get("r", 0))]
        where = " AND ".join(w) or "1=1"
        sql = (f"SELECT c.crow, c.ckey, c.last_date, c.first_date, c.last_row, c.n, c.unread, c.flagged, c.att, c.last_label, "
               f"c.last_sender_hash, c.own_last, c.snooze_until FROM {src} WHERE {where} ORDER BY {dcol} DESC, {rcol} DESC LIMIT ?")
        return [dict(r) for r in self.meta.execute(sql, a + [max(1, min(int(limit), 101))])]

    def hydrate_threads(self, rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """The conversation rows with their text: subject, snippet and sender of the newest message, the
        correspondents of the latest ones, the containers, the effective category. Decrypts at most 3 messages each."""
        out: List[Dict[str, Any]] = []
        for r in rows:
            msgs = self.meta.execute("SELECT * FROM message WHERE ckey=? ORDER BY date DESC, row DESC LIMIT 3", (r["ckey"],)).fetchall()
            if not msgs:
                continue
            e0 = self._open(msgs[0]["mid"], msgs[0]["enc"])
            who: List[str] = []
            for m in msgs:
                e = e0 if m is msgs[0] else self._open(m["mid"], m["enc"])
                nm = e.get("fn") or e.get("fa") or ""
                if nm and nm not in who:
                    who.append(nm)
            cats = self.meta.execute("SELECT category FROM sender_pref WHERE sender_hash=?", (r["last_sender_hash"],)).fetchone()
            category = cats["category"] if cats else r["last_label"]
            ctr = [x[0] for x in self.meta.execute("SELECT container FROM conv_ctr WHERE crow=? ORDER BY container", (r["crow"],))]
            out.append(safe.row({"cid": r["ckey"], "last_id": msgs[0]["mid"], "thread_id": msgs[0]["thread"], "subject": e0.get("s", ""),
                        "snippet": e0.get("sn", ""), "from": {"name": e0.get("fn", ""), "addr": e0.get("fa", "")},
                        "participants": who[:3], "date": _ts_iso(r["last_date"]), "first_date": _ts_iso(r["first_date"]),
                        "count": r["n"], "unread": r["unread"], "starred": r["flagged"] > 0, "has_att": r["att"] > 0,
                        "labels": ctr, "_mid": e0.get("mi", ""), "category": category, "pinned_category": cats is not None,
                        "needs_reply": category == "people" and not r["own_last"],
                        "snoozed_until": _ts_iso(r["snooze_until"]) if r["snooze_until"] else None,
                        "_pos": {"d": r["last_date"], "r": r["crow"]}}))
        return out

    def thread_counts(self, container: Optional[str] = None, now: Optional[int] = None) -> Dict[str, Any]:
        """Conversation counts: total, unread, starred, with attachments, snoozed, and each smart view."""
        now = int(time.time()) if now is None else now
        c = self.meta

        def n(extra: str = "", args: Sequence[Any] = (), join: str = "") -> int:
            src = "conv c" + (" JOIN conv_ctr x ON x.crow = c.crow AND x.container = ?" if container else "") + join
            a = ([container] if container else []) + [now] + list(args)
            return int(c.execute(f"SELECT COUNT(*) FROM {src} WHERE c.snooze_until <= ? {extra}", a).fetchone()[0])
        sp = " LEFT JOIN sender_pref sp ON sp.sender_hash = c.last_sender_hash"
        views = {v: n(" AND COALESCE(sp.category, c.last_label) = ?", [v], sp) for v in VIEWS if v in _LABEL_VIEWS}
        views["needs_reply"] = n(" AND COALESCE(sp.category, c.last_label) = 'people' AND c.own_last = 0", [], sp)
        views["attachments"] = n(" AND c.att > 0")
        views["unread"] = n(" AND c.unread > 0")
        src = "conv c" + (" JOIN conv_ctr x ON x.crow = c.crow AND x.container = ?" if container else "")
        snoozed = int(c.execute(f"SELECT COUNT(*) FROM {src} WHERE c.snooze_until > ?", ([container] if container else []) + [now]).fetchone()[0])
        return {"conversations": n(), "unread": n(" AND c.unread > 0"), "starred": n(" AND c.flagged > 0"),
                "snoozed": snoozed, "views": views}

    def conversation(self, ckey: str) -> List[Dict[str, Any]]:
        """The messages of one conversation, oldest first (the same items as `thread`)."""
        return [self._item(r) for r in self.meta.execute("SELECT * FROM message WHERE ckey=? ORDER BY date, row LIMIT 200", (ckey,))]

    # snooze state (the ACTION is M5: this is only where it is kept) and pinned sender categories
    def set_snooze(self, ckey: str, until: int) -> bool:
        cur = self.meta.execute("UPDATE conv SET snooze_until=? WHERE ckey=?", (max(0, int(until)), ckey))
        self.meta.commit()
        return cur.rowcount > 0

    def due_snoozes(self, now: Optional[int] = None) -> List[str]:
        now = int(time.time()) if now is None else now
        return [r[0] for r in self.meta.execute("SELECT ckey FROM conv WHERE snooze_until > 0 AND snooze_until <= ?", (now,))]

    def pin_sender(self, address: str, category: Optional[str]) -> None:
        h = crypto.mac(self.key, address)
        if category is None:
            self.meta.execute("DELETE FROM sender_pref WHERE sender_hash=?", (h,))
        else:
            self.meta.execute("INSERT INTO sender_pref(sender_hash, category, enc, ts) VALUES (?,?,?,?) ON CONFLICT(sender_hash) "
                              "DO UPDATE SET category=excluded.category, ts=excluded.ts",
                              (h, category, self._seal(h, {"a": address.strip().lower()}), int(time.time())))
        self.meta.commit()

    def pinned_senders(self) -> List[Dict[str, str]]:
        out = []
        for r in self.meta.execute("SELECT sender_hash, category, enc FROM sender_pref ORDER BY ts DESC"):
            out.append({"address": self._open(r["sender_hash"], r["enc"]).get("a", ""), "category": r["category"]})
        return out

    def rebuild_conversations(self) -> int:
        """Recompute the grouping of every message from the stored headers (decrypts each once): after an upgrade from a
        store whose rows have no Message-ID hash, or to apply new threading rules. Idempotent."""
        c = self.meta
        rows = c.execute("SELECT row, mid, thread, date, enc FROM message ORDER BY date, row").fetchall()
        with self.bulk():
            c.execute("UPDATE message SET ckey=''")
            c.execute("DELETE FROM mref")
            c.execute("DELETE FROM part")
            for r in rows:
                e = self._open(r["mid"], r["enc"])
                mh = crypto.mac(self.key, e["mi"]) if e.get("mi") else ""
                ns = T.norm_subject(e.get("s", ""))
                sh = crypto.mac(self.key, ns) if ns else ""
                refs = [crypto.mac(self.key, x) for x in T.message_ids(e.get("ir", ""))]
                people = []
                for a in [e.get("fa", "")] + list(e.get("to", [])) + list(e.get("cc", [])):
                    h = crypto.mac(self.key, a) if a else ""
                    if h and h not in self.own and h not in people:
                        people.append(h)
                pl = T.place(provider_thread=r["thread"], is_gmail=r["mid"].startswith("g:"), own_hash=mh, ref_hashes=refs,
                             subject=e.get("s", ""), ts=r["date"], people=people, fallback_id_hash=crypto.mac(self.key, r["mid"]),
                             lookup=_StoreLookup(self), subject_hash=sh)
                for k in pl.merge:
                    c.execute("UPDATE message SET ckey=? WHERE ckey=?", (pl.key, k))
                c.execute("UPDATE message SET ckey=?, mhash=?, shash=? WHERE row=?", (pl.key, mh, sh, r["row"]))
                c.executemany("INSERT OR IGNORE INTO mref(row, h) VALUES (?,?)", [(r["row"], h) for h in refs])
                c.executemany("INSERT OR IGNORE INTO part(row, h) VALUES (?,?)", [(r["row"], h) for h in people])
            _rebuild_conv(c._c)
        return len(rows)


    # ── search over conversations (ERI Mail M2a) ───────────────────────────
    def _search_match(self, words: Sequence[str], sender: Sequence[str], subject: Sequence[str], to: Sequence[str],
                      filename: Sequence[str] = ()) -> Optional[str]:
        def clean(v: str) -> str:
            return v.replace('"', " ").strip()
        parts = [f'"{clean(w)}"*' for w in words if clean(w)]
        parts += [f'sender : "{clean(w)}"*' for w in sender if clean(w)]
        parts += [f'subject : "{clean(w)}"*' for w in subject if clean(w)]
        parts += [f'rcpt : "{clean(w)}"*' for w in to if clean(w)]
        parts += [f'atts : "{clean(w)}"*' for w in filename if clean(w)]
        return " AND ".join(parts) or None

    def _msg_where(self, a: str, *, container: Optional[str], labels: Sequence[str], unread: bool, starred: bool, has_att: bool,
                   after: Optional[str], before: Optional[str], important: bool, category: Optional[str]) -> Tuple[List[str], List[Any]]:
        w: List[str] = []
        args: List[Any] = []
        for lab in ([container] if container else []) + list(labels) + (["IMPORTANT"] if important else []):
            w.append(f"{a}.row IN (SELECT row FROM membership WHERE container=?)")
            args.append(lab)
        if unread:
            w.append(f"{a}.seen=0")
        if starred:
            w.append(f"{a}.flagged=1")
        if has_att:
            w.append(f"{a}.has_att=1")
        if after:
            w.append(f"{a}.date >= ?")
            args.append(_iso_ts(after + "T00:00:00+00:00"))
        if before:
            w.append(f"{a}.date < ?")
            args.append(_iso_ts(before + "T00:00:00+00:00"))
        if category:
            w.append(f"COALESCE((SELECT category FROM sender_pref WHERE sender_hash={a}.sender_hash), {a}.label)=?")
            args.append(category)
        return w, args

    def search_threads(self, words: Sequence[str] = (), *, sender: Sequence[str] = (), subject: Sequence[str] = (),
                       to: Sequence[str] = (), filename: Sequence[str] = (), container: Optional[str] = None,
                       labels: Sequence[str] = (), unread: bool = False, starred: bool = False, has_att: bool = False, after: Optional[str] = None, before: Optional[str] = None,
                       important: bool = False, category: Optional[str] = None, sort: str = "date",
                       cursor: Optional[Dict[str, Any]] = None, limit: int = 50, now: Optional[int] = None, pool: int = 300,
                       att_words: Sequence[str] = ()) -> Optional[List[Dict[str, Any]]]:
        """One hit per CONVERSATION: its newest matching message. `sort="date"`: newest first, keyset-paged on
        (date, row) after `cursor` `{"d","r"}`, at most `limit` rows. `sort="relevance"`: the best `pool` conversations by
        BM25 x recency (the caller pages over them); each row carries `score`. Rows are plain dicts of numbers and ids.
        `None` when the index cannot answer (no index, no term at all, or a `to:` before the index has recipients)."""
        if self.fts is None or not self._attached:
            return None
        if to and not self.to_indexed():
            return None
        match = self._search_match(words, sender, subject, to, filename)
        if match is None and not att_words:
            return None
        now = int(time.time()) if now is None else now
        kw = dict(container=container, labels=labels, unread=unread, starred=starred, has_att=has_att, after=after,
                  before=before, important=important, category=category)
        w, a = self._msg_where("m", **kw)
        wx, ax = self._msg_where("x", **kw)
        if att_words:                                            # `attachment:word`: rows named by the attachment-text index
            rows = self.att_rows(att_words)
            if not rows:
                return []
            js = json.dumps(sorted(rows))
            w.append("m.row IN (SELECT value FROM json_each(?))")
            a.append(js)
            wx.append("x.row IN (SELECT value FROM json_each(?))")
            ax.append(js)
        try:
            if match is None:                                    # attachment words only: newest first, one hit per conversation
                return self._att_only_hits(w, a, wx, ax, sort, cursor, limit, now, pool)
            if sort == "relevance":
                sql = ("SELECT m.row, m.date, m.ckey, bm25(fts, 10.0, 5.0, 1.0, 2.0, 1.0) AS s FROM f.fts JOIN message m ON m.row = fts.rowid "
                       f"WHERE fts MATCH ? {''.join(' AND ' + x for x in w)} ORDER BY s LIMIT ?")
                best: Dict[str, Dict[str, Any]] = {}
                for r in self.meta.execute(sql, [match] + a + [max(1, min(int(pool) * 3, 2000))]):
                    age = max(0.0, (now - r["date"]) / 86400.0)
                    score = -float(r["s"]) * (0.6 + 0.4 * 0.5 ** (age / 180.0))
                    cur = best.get(r["ckey"])
                    if cur is None or (score, r["row"]) > (cur["score"], cur["row"]):
                        best[r["ckey"]] = {"row": r["row"], "date": r["date"], "ckey": r["ckey"], "score": score}
                return sorted(best.values(), key=lambda x: (-x["score"], -x["row"]))[:pool]
            if cursor:
                w.append("(m.date < ? OR (m.date = ? AND m.row < ?))")
                a += [int(cursor.get("d", 0)), int(cursor.get("d", 0)), int(cursor.get("r", 0))]
            newest = ("NOT EXISTS (SELECT 1 FROM message x WHERE x.ckey = m.ckey AND (x.date > m.date OR (x.date = m.date AND x.row > m.row)) "
                      f"AND x.row IN (SELECT rowid FROM f.fts WHERE fts MATCH ?){''.join(' AND ' + y for y in wx)})")
            sql = ("SELECT m.row, m.date, m.ckey FROM message m INDEXED BY message_date WHERE m.row IN (SELECT rowid FROM f.fts WHERE fts MATCH ?)"
                   f"{''.join(' AND ' + x for x in w)} AND {newest} ORDER BY m.date DESC, m.row DESC LIMIT ?")
            return [dict(r) for r in self.meta.execute(sql, [match] + a + [match] + ax + [max(1, min(int(limit), 101))])]
        except sqlite3.OperationalError as e:
            if any(k in str(e).lower() for k in ("fts5", "syntax", "no such column")):
                return []
            raise

    def _att_only_hits(self, w: List[str], a: List[Any], wx: List[str], ax: List[Any], sort: str, cursor: Optional[Dict[str, Any]],
                       limit: int, now: int, pool: int) -> List[Dict[str, Any]]:
        """`attachment:` words and no other word: nothing to rank by, so newest first (the relevance sort is recency alone)."""
        if cursor and sort != "relevance":
            w = w + ["(m.date < ? OR (m.date = ? AND m.row < ?))"]
            a = a + [int(cursor.get("d", 0)), int(cursor.get("d", 0)), int(cursor.get("r", 0))]
        newest = ("NOT EXISTS (SELECT 1 FROM message x WHERE x.ckey = m.ckey AND (x.date > m.date OR (x.date = m.date AND x.row > m.row))"
                  f"{''.join(' AND ' + y for y in wx)})")
        n = max(1, min(int(pool) if sort == "relevance" else int(limit), 301 if sort == "relevance" else 101))
        sql = (f"SELECT m.row, m.date, m.ckey FROM message m WHERE {' AND '.join(w) if w else '1=1'} AND {newest} "
               "ORDER BY m.date DESC, m.row DESC LIMIT ?")
        rows = [dict(r) for r in self.meta.execute(sql, a + ax + [n])]
        if sort == "relevance":
            for r in rows:
                r["score"] = 0.6 + 0.4 * 0.5 ** (max(0.0, (now - r["date"]) / 86400.0) / 180.0)
        return rows

    def hydrate_hits(self, hits: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Each hit as a conversation item (see `hydrate_threads`) plus the matching message's own subject, snippet, sender."""
        out: List[Dict[str, Any]] = []
        for h in hits:
            cr = self.meta.execute("SELECT * FROM conv WHERE ckey=?", (h["ckey"],)).fetchone()
            m = self.meta.execute("SELECT * FROM message WHERE row=?", (h["row"],)).fetchone()
            if cr is None or m is None:
                continue
            item = self.hydrate_threads([dict(cr)])
            if not item:
                continue
            it = item[0]
            e = self._open(m["mid"], m["enc"])
            it["match"] = safe.row({"id": m["mid"], "subject": e.get("s", ""), "snippet": e.get("sn", ""),
                                    "from": {"name": e.get("fn", ""), "addr": e.get("fa", "")}, "date": _ts_iso(m["date"])})
            it["_pos"] = {"d": h["date"], "r": h["row"]}
            if "score" in h:
                it["score"] = round(h["score"], 12)
            out.append(it)
        return out

    def relabel(self, fn: Any, *, only_unknown: bool = True) -> int:
        """Apply `fn(classify.Features) -> Verdict` to the stored messages; write the changed labels. Returns the count."""
        from . import classify as K
        rows = self.meta.execute("SELECT row, mid, label, own, enc, ckey FROM message" + (" WHERE label='unknown'" if only_unknown else "")).fetchall()
        n, keys = 0, set()
        for r in rows:
            e = self._open(r["mid"], r["enc"])
            v = fn(K.Features(from_addr=e.get("fa", ""), from_name=e.get("fn", ""), subject=e.get("s", ""), snippet=e.get("sn", ""),
                              list_id=e.get("li", ""), own=bool(r["own"])))
            if v.label != r["label"]:
                self.meta.execute("UPDATE message SET label=?, conf=?, reason=?, layer=? WHERE row=?", (v.label, v.confidence, v.reason, v.layer, r["row"]))
                keys.add(r["ckey"])
                n += 1
        for k in keys:
            self._refresh_conv(k)
        self.meta.commit()
        return n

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
                "bytes": {"metadata": size("meta.db"), "search_index": size("fts.db"), "attachment_text": size("att.db"),
                          "blobs": self.blob_totals()["bytes"]},
                "blobs": self.blob_totals(),
                "free_bytes": shutil.disk_usage(self.dir).free}

    # ── attachment text (SPEC §941.3.7): opt-in per mailbox, see atext.py ──────────────────────────
    @property
    def att(self) -> AT.AttIndex:
        if self._att is None:
            self._att = AT.AttIndex(self.dir, self.key, self.mailbox, self.lock)
        return self._att

    def att_enabled(self) -> bool:
        return self._att_on

    def att_enable(self, *, backfill: bool = False) -> int:
        """Switch attachment text on. New mail is linked as it arrives; `backfill` also links the attachments of every stored
        message (it only QUEUES them: the runner reads them one by one). Returns how many messages were linked."""
        self._att_on = True
        self.set_state(att_on="1", att_since=str(int(time.time())))
        n = 0
        if backfill:
            for r in self.meta.execute("SELECT row, mid, enc FROM message WHERE has_att=1").fetchall():
                at = self._open(r["mid"], r["enc"]).get("at", [])
                if at:
                    self.att.link_message(int(r["row"]), [(a.get("id", ""), a.get("n", ""), a.get("z", 0), a.get("m", "")) for a in at[:50]])
                    n += 1
        else:
            self.att.c                                           # create the (empty) file now: the state is visible at once
        return n

    def att_disable(self) -> None:
        """Switch it off and DELETE everything it kept (text, words, links, the file and its WAL)."""
        self._att_on = False
        self.set_state(att_on="0")
        self.att.drop()
        self._att = None

    def att_rows(self, words: Sequence[str]) -> Optional[set]:
        """Rows whose attachment text holds every word, or None when this mailbox keeps no attachment text. ONLY the two search
        routes of the person's own session call this (`atext.py` explains why; a test scans the source)."""
        if not self._att_on:
            return None
        return self.att.rows_matching(words)

    def att_status(self) -> Dict[str, Any]:
        return self.att.counts() if (self._att_on and self.att.exists()) else {}

    def att_prune(self) -> int:
        if not self._att_on:
            return 0
        return self.att.prune(int(r[0]) for r in self.meta.execute("SELECT row FROM message"))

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
