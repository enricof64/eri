# SPDX-License-Identifier: MPL-2.0
"""What the mail filter keeps, in ONE small SQLite file (`MAIL_FILTER_DB`, default `/data/mail_filter.sqlite`).

Nothing here is mail text. A row holds an opaque message id, a sender or domain HASH (sha256 of the lower-cased address, cut to 24 hex
characters, the same hash the triage job already uses), a label, a count, a day. Tables: `policy` (the person's choices per mailbox),
`feedback` (layer 0: allow or block, per sender or domain), `fact` (the verdict and the header facts of one recent message, purged after
`FACT_TTL_S`), `counter` (per day counts: the shadow report), `moved` (the revert ledger of the sort), `hold` (a sender whose mail was
just restored is not sorted again for a few days), `audit` (what the filter did, ids and counts only), `state` (small flags).
Every row is addressed by person + mailbox, so one person's reads and writes never reach another's.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ... import mail_triage

_LOCK = threading.RLock()
_READY: set = set()
FACT_TTL_S = 14 * 86400
COUNTER_KEEP_DAYS = 120
AUDIT_KEEP = 2000
_SCHEMA = """
CREATE TABLE IF NOT EXISTS policy (user TEXT NOT NULL, mailbox TEXT NOT NULL, doc TEXT NOT NULL, PRIMARY KEY (user, mailbox));
CREATE TABLE IF NOT EXISTS feedback (user TEXT NOT NULL, mailbox TEXT NOT NULL, scope TEXT NOT NULL, hash TEXT NOT NULL, kind TEXT NOT NULL,
  ts INTEGER NOT NULL, PRIMARY KEY (user, mailbox, scope, hash));
CREATE TABLE IF NOT EXISTS fact (user TEXT NOT NULL, mailbox TEXT NOT NULL, mid TEXT NOT NULL, ts INTEGER NOT NULL, doc TEXT NOT NULL,
  PRIMARY KEY (user, mailbox, mid));
CREATE INDEX IF NOT EXISTS ix_fact_ts ON fact(user, mailbox, ts);
CREATE TABLE IF NOT EXISTS counter (user TEXT NOT NULL, mailbox TEXT NOT NULL, day TEXT NOT NULL, k TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user, mailbox, day, k));
CREATE TABLE IF NOT EXISTS moved (user TEXT NOT NULL, mailbox TEXT NOT NULL, old_id TEXT NOT NULL, new_id TEXT NOT NULL, src TEXT NOT NULL,
  dst TEXT NOT NULL, bucket TEXT NOT NULL, sender TEXT NOT NULL DEFAULT '', ts INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'moved',
  PRIMARY KEY (user, mailbox, old_id, ts));
CREATE INDEX IF NOT EXISTS ix_moved_new ON moved(user, mailbox, new_id);
CREATE TABLE IF NOT EXISTS hold (user TEXT NOT NULL, mailbox TEXT NOT NULL, sender TEXT NOT NULL, until INTEGER NOT NULL,
  PRIMARY KEY (user, mailbox, sender));
CREATE TABLE IF NOT EXISTS audit (ts INTEGER NOT NULL, user TEXT NOT NULL, mailbox TEXT NOT NULL, action TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
  note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS state (user TEXT NOT NULL, mailbox TEXT NOT NULL, k TEXT NOT NULL, v TEXT NOT NULL, PRIMARY KEY (user, mailbox, k));
"""

h = mail_triage.h


def path() -> str:
    return os.getenv("MAIL_FILTER_DB", "").strip() or "/data/mail_filter.sqlite"


def reset() -> None:
    _READY.clear()


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10)
    if p not in _READY:
        c.executescript(_SCHEMA)
        _READY.add(p)
    return c


def _run(sql: str, args: Iterable[Any] = (), *, write: bool = False, many: bool = False) -> List[Tuple]:
    with _LOCK:
        c = _db()
        try:
            if many:
                c.executemany(sql, list(args))
                rows: List[Tuple] = []
            else:
                cur = c.execute(sql, tuple(args))
                rows = cur.fetchall() if not write else []
            if write or many:
                c.commit()
            return rows
        finally:
            c.close()


def day_of(ts: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts if ts is not None else time.time()))


# ── policy ──────────────────────────────────────────────────────────────────

def policy_doc(user: str, mailbox: str) -> Dict[str, Any]:
    r = _run("SELECT doc FROM policy WHERE user=? AND mailbox=?", (user, mailbox))
    try:
        d = json.loads(r[0][0]) if r else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def policy_put(user: str, mailbox: str, doc: Dict[str, Any]) -> None:
    _run("INSERT OR REPLACE INTO policy VALUES (?,?,?)", (user, mailbox, json.dumps(doc, sort_keys=True)), write=True)


# ── layer 0: the person's feedback ──────────────────────────────────────────

def fb_set(user: str, mailbox: str, scope: str, hashed: str, kind: str) -> None:
    if scope not in ("sender", "domain") or kind not in ("allow", "block"):
        raise ValueError("bad feedback")
    _run("INSERT OR REPLACE INTO feedback VALUES (?,?,?,?,?,?)", (user, mailbox, scope, hashed, kind, int(time.time())), write=True)


def fb_clear(user: str, mailbox: str, scope: str, hashed: str) -> None:
    _run("DELETE FROM feedback WHERE user=? AND mailbox=? AND scope=? AND hash=?", (user, mailbox, scope, hashed), write=True)


def fb_lookup_hashes(user: str, mailbox: str, sender: str, domains: List[str]) -> Optional[str]:
    """`allow`, `block` or None. A sender rule beats a domain rule; the more specific domain beats the broader one."""
    rows = _run("SELECT scope, hash, kind FROM feedback WHERE user=? AND mailbox=?", (user, mailbox))
    have = {(s, x): k for s, x, k in rows}
    if (("sender", sender)) in have:
        return have[("sender", sender)]
    for d in domains:
        if ("domain", d) in have:
            return have[("domain", d)]
    return None


def fb_count(user: str, mailbox: str) -> Dict[str, int]:
    out = {"allow": 0, "block": 0}
    for k, n in _run("SELECT kind, COUNT(*) FROM feedback WHERE user=? AND mailbox=? GROUP BY kind", (user, mailbox)):
        out[k] = int(n)
    return out


class Feedback:
    """The `lookup(addr)` face the triage layers expect (`mail_triage.Feedback`), over THIS person's rows: block = `spam`, allow = `people`."""

    def __init__(self, user: str, mailbox: str):
        self.user, self.mailbox = user, mailbox

    def lookup(self, addr: str) -> Optional[mail_triage.Verdict]:
        dom = mail_triage.domain_of(addr)
        doms = [h(dom)] + ([h(mail_triage.base_domain(dom))] if mail_triage.base_domain(dom) != dom else [])
        k = fb_lookup_hashes(self.user, self.mailbox, h(addr), doms)
        if k == "block":
            return mail_triage.Verdict("spam", 1.0, "owner_block", 0)
        if k == "allow":
            return mail_triage.Verdict("people", 1.0, "owner_allow", 0)
        return None


class Merged:
    """This person's rows first, then the legacy single-owner file the triage job reads (an install that never used the new feedback keeps working)."""

    def __init__(self, user: str, mailbox: str, legacy: Optional[Any] = None):
        self.own, self.legacy = Feedback(user, mailbox), legacy

    def lookup(self, addr: str) -> Optional[mail_triage.Verdict]:
        return self.own.lookup(addr) or (self.legacy.lookup(addr) if self.legacy is not None else None)


# ── facts ───────────────────────────────────────────────────────────────────

def fact_put(user: str, mailbox: str, mid: str, doc: Dict[str, Any]) -> None:
    doc = dict(doc, ts=doc.get("ts") or int(time.time()))           # when the filter first saw the message
    _run("INSERT OR REPLACE INTO fact VALUES (?,?,?,?,?)", (user, mailbox, mid, int(time.time()), json.dumps(doc, sort_keys=True)), write=True)


def fact_get(user: str, mailbox: str, mid: str) -> Optional[Dict[str, Any]]:
    r = _run("SELECT doc FROM fact WHERE user=? AND mailbox=? AND mid=?", (user, mailbox, mid))
    try:
        return json.loads(r[0][0]) if r else None
    except ValueError:
        return None


def fact_patch(user: str, mailbox: str, mid: str, **changes: Any) -> Optional[Dict[str, Any]]:
    with _LOCK:
        d = fact_get(user, mailbox, mid)
        if d is None:
            return None
        d.update(changes)
        _run("UPDATE fact SET doc=? WHERE user=? AND mailbox=? AND mid=?", (json.dumps(d, sort_keys=True), user, mailbox, mid), write=True)
        return d


def fact_many(user: str, mailbox: str, mids: List[str]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for i in range(0, len(mids), 400):
        part = mids[i:i + 400]
        for mid, doc in _run("SELECT mid, doc FROM fact WHERE user=? AND mailbox=? AND mid IN (%s)" % ",".join("?" * len(part)), [user, mailbox] + part):
            try:
                out[mid] = json.loads(doc)
            except ValueError:
                continue
    return out


def fact_recent(user: str, mailbox: str, since_ts: float, limit: int = 500) -> List[Tuple[str, Dict[str, Any]]]:
    out = []
    for mid, doc in _run("SELECT mid, doc FROM fact WHERE user=? AND mailbox=? AND ts>=? ORDER BY ts DESC LIMIT ?", (user, mailbox, int(since_ts), int(limit))):
        try:
            out.append((mid, json.loads(doc)))
        except ValueError:
            continue
    return out


def fact_drop_mailbox(user: str, mailbox: str) -> None:
    for t in ("policy", "feedback", "fact", "counter", "moved", "hold", "state"):
        _run(f"DELETE FROM {t} WHERE user=? AND mailbox=?", (user, mailbox), write=True)


# ── counters (the shadow report) ────────────────────────────────────────────

def bump(user: str, mailbox: str, key: str, n: int = 1, day: Optional[str] = None) -> None:
    d = day or day_of()
    _run("INSERT INTO counter VALUES (?,?,?,?,?) ON CONFLICT(user, mailbox, day, k) DO UPDATE SET n = n + excluded.n", (user, mailbox, d, key, int(n)), write=True)


def counters(user: str, mailbox: str, since_day: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for k, n in _run("SELECT k, SUM(n) FROM counter WHERE user=? AND mailbox=? AND day>=? GROUP BY k", (user, mailbox, since_day)):
        out[k] = int(n or 0)
    return out


def first_day(user: str, mailbox: str) -> Optional[str]:
    r = _run("SELECT MIN(day) FROM counter WHERE user=? AND mailbox=?", (user, mailbox))
    return r[0][0] if r and r[0][0] else None


# ── the revert ledger ───────────────────────────────────────────────────────

def moved_add(user: str, mailbox: str, rows: List[Tuple[str, str, str, str, str, str]]) -> None:
    """rows: (old_id, new_id, src, dst, bucket, sender hash)."""
    now = int(time.time())
    _run("INSERT OR REPLACE INTO moved VALUES (?,?,?,?,?,?,?,?,?,'moved')", [(user, mailbox, o, n, s, d, b, sh, now) for o, n, s, d, b, sh in rows], many=True)


def moved_list(user: str, mailbox: str, *, state: str = "moved", since_ts: float = 0, ids: Optional[List[str]] = None, limit: int = 2000) -> List[Dict[str, Any]]:
    cols = ("old_id", "new_id", "src", "dst", "bucket", "sender", "ts", "state")
    q = "SELECT old_id, new_id, src, dst, bucket, sender, ts, state FROM moved WHERE user=? AND mailbox=? AND state=? AND ts>=?"
    a: List[Any] = [user, mailbox, state, int(since_ts)]
    if ids:
        q += " AND (new_id IN (%s) OR old_id IN (%s))" % (",".join("?" * len(ids)), ",".join("?" * len(ids)))
        a += list(ids) + list(ids)
    q += " ORDER BY ts DESC LIMIT ?"
    a.append(int(limit))
    return [dict(zip(cols, r)) for r in _run(q, a)]


def moved_mark(user: str, mailbox: str, new_ids: List[str], state: str) -> None:
    _run("UPDATE moved SET state=? WHERE user=? AND mailbox=? AND new_id=?", [(state, user, mailbox, n) for n in new_ids], many=True)


def hold_add(user: str, mailbox: str, senders: List[str], days: int = 7) -> None:
    until = int(time.time()) + days * 86400
    _run("INSERT OR REPLACE INTO hold VALUES (?,?,?,?)", [(user, mailbox, s, until) for s in senders if s], many=True)


def held(user: str, mailbox: str) -> set:
    return {r[0] for r in _run("SELECT sender FROM hold WHERE user=? AND mailbox=? AND until>?", (user, mailbox, int(time.time())))}


# ── audit and state ─────────────────────────────────────────────────────────

def audit(user: str, mailbox: str, action: str, n: int = 0, note: str = "") -> None:
    """Counts and codes only: never an id list, a subject or an address."""
    _run("INSERT INTO audit VALUES (?,?,?,?,?,?)", (int(time.time()), user, mailbox, action, int(n), note[:60]), write=True)
    _run("DELETE FROM audit WHERE rowid <= (SELECT MAX(rowid) FROM audit) - ?", (AUDIT_KEEP,), write=True)


def audit_list(user: str, mailbox: str, limit: int = 50) -> List[Dict[str, Any]]:
    return [{"at": ts, "action": a, "n": n, "note": note} for ts, a, n, note in
            _run("SELECT ts, action, n, note FROM audit WHERE user=? AND mailbox=? ORDER BY ts DESC, rowid DESC LIMIT ?", (user, mailbox, int(limit)))]


def state_get(user: str, mailbox: str, k: str, default: str = "") -> str:
    r = _run("SELECT v FROM state WHERE user=? AND mailbox=? AND k=?", (user, mailbox, k))
    return r[0][0] if r else default


def state_set(user: str, mailbox: str, k: str, v: str) -> None:
    _run("INSERT OR REPLACE INTO state VALUES (?,?,?,?)", (user, mailbox, k, v), write=True)


def purge(now: Optional[float] = None) -> int:
    t = now if now is not None else time.time()
    n = len(_run("SELECT 1 FROM fact WHERE ts<?", (int(t - FACT_TTL_S),)))
    _run("DELETE FROM fact WHERE ts<?", (int(t - FACT_TTL_S),), write=True)
    _run("DELETE FROM counter WHERE day<?", (day_of(t - COUNTER_KEEP_DAYS * 86400),), write=True)
    _run("DELETE FROM hold WHERE until<?", (int(t),), write=True)
    return n
