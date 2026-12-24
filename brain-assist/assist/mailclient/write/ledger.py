# SPDX-License-Identifier: MPL-2.0
"""The journal of the client's OWN writes to a provider (ERI Mail hardening, A7 and B10).

One row per message per organising operation, written BEFORE the provider is asked (`pending`) and settled after (`done`, `failed`
or, after a crash between the two, `unknown`). It lives in `ledger.db` beside the store, a file of its own opened with
`synchronous=FULL`: a row that was acknowledged survives a power cut, which is the whole point of a write-ahead record. Ids and stable
codes only, never a subject, an address or a label name (same rule as `action_audit`).

Two readers: a restart finds the `pending` rows (`recover`) instead of redoing the call blindly, and the sync asks `echo(ids)`, so what
the provider reports back about a message WE just changed is not taken for something the person did (a message we trashed is not
«deleted elsewhere»). Nothing here reaches a provider and nothing reads mail content.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from typing import Dict, Iterable, List, Sequence, Set, Tuple

ECHO_WINDOW_S = 6 * 3600          # how long the provider's report of our own change is still recognised as ours
KEEP_S = 30 * 24 * 3600
_SCHEMA = """
CREATE TABLE IF NOT EXISTS own_write (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, op TEXT NOT NULL, mid TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '', actor TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'pending', code TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS own_write_mid ON own_write(mid, ts);
CREATE INDEX IF NOT EXISTS own_write_state ON own_write(state, ts);
"""
_OPEN: Dict[str, "Ledger"] = {}
_OPEN_LOCK = threading.Lock()


class Ledger:
    def __init__(self, directory: str):
        self.path = os.path.join(directory, "ledger.db")
        self.lock = threading.RLock()
        c = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=FULL")
        c.executescript(_SCHEMA)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self.conn = c

    def begin(self, rows: Sequence[Tuple[str, str, str, str]]) -> List[int]:
        """(op, mid, target, actor) per message, `pending`, durable before this returns. Returns the row ids."""
        now = int(time.time())
        with self.lock:
            ids = []
            for op, mid, target, actor in rows:
                cur = self.conn.execute("INSERT INTO own_write(ts, op, mid, target, actor) VALUES (?,?,?,?,?)",
                                        (now, op[:20], mid[:300], (target or "")[:64], actor[:60]))
                ids.append(int(cur.lastrowid))
            self.conn.commit()
            return ids

    def settle(self, outcomes: Iterable[Tuple[int, str, str]]) -> None:
        """(row id, state, code): `done`, `failed`."""
        with self.lock:
            self.conn.executemany("UPDATE own_write SET state=?, code=? WHERE id=?", [(s, c[:40], i) for i, s, c in outcomes])
            self.conn.commit()

    def recover(self, older_than_s: int = 120) -> int:
        """`pending` rows that nothing settled (the process died between the request and its answer) become `unknown`: the message is
        looked at again at the provider, the call is not repeated from here. Returns how many."""
        with self.lock:
            cur = self.conn.execute("UPDATE own_write SET state='unknown' WHERE state='pending' AND ts<?", (int(time.time()) - older_than_s,))
            self.conn.commit()
            return cur.rowcount

    def echo(self, mids: Iterable[str], window_s: int = ECHO_WINDOW_S) -> Set[str]:
        """Those of `mids` that WE wrote (or were about to write) in the window: the provider's report of them is an echo."""
        ids = list(dict.fromkeys(mids))
        out: Set[str] = set()
        since = int(time.time()) - window_s
        with self.lock:
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                q = "SELECT DISTINCT mid FROM own_write WHERE ts>=? AND state IN ('pending','done','unknown') AND mid IN (%s)" % ",".join("?" * len(part))
                out |= {r["mid"] for r in self.conn.execute(q, [since] + part)}
        return out

    def prune(self, keep_s: int = KEEP_S) -> int:
        with self.lock:
            cur = self.conn.execute("DELETE FROM own_write WHERE ts<?", (int(time.time()) - keep_s,))
            self.conn.commit()
            return cur.rowcount

    def tail(self, limit: int = 100) -> List[Dict[str, object]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute("SELECT ts, op, mid, target, actor, state, code FROM own_write ORDER BY id DESC LIMIT ?",
                                                       (max(1, min(limit, 1000)),))]


def of(st) -> "Ledger | None":
    """The ledger of a store (None for a live mailbox, which has no store directory). One connection per directory."""
    d = getattr(st, "dir", None)
    if not d or not os.path.isdir(d):
        return None
    with _OPEN_LOCK:
        led = _OPEN.get(d)
        if led is None or not os.path.exists(led.path):
            try:
                led = _OPEN[d] = Ledger(d)
            except sqlite3.Error:
                return None
        return led
