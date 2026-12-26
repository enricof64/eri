# SPDX-License-Identifier: MPL-2.0
"""Attachment TEXT in the search index of one mailbox (SPEC §941.3.7): opt-in per mailbox, off by default.

    <mailbox dir>/att.db    sealed text per attachment content, a keyed word index, one link row per attachment of a message

Why a file of its own: `meta.db` and `fts.db` keep their schema (the Rust reader and writer know them), and turning the feature
off is one `unlink`. Nothing here is read unless the person switched it on for THIS mailbox and the operator allows it.

What is stored, and how it is protected:

- the TEXT of an attachment (extracted in the attachment sandbox, never in this process) is sealed with AES-256-GCM under the
  mailbox's data key, associated data = mailbox + the content hash: the same protection as a message body in `full` mode.
  It is stored once per content (sha-256), so a PDF received twice is one text;
- the word index holds KEYED HASHES of whole words (`crypto.mac`), not words: the file never contains an indexed word in clear,
  and without the key a hash cannot be tried against a dictionary. The price is stated: whole-word matches only (no prefix, no
  stemming), and the NUMBER of distinct words of a text is visible;
- a link row (message row, attachment id, state, a reason CODE, a keyed signature of name + size) says what was indexed.
  No name, no address and no text is in a link row.

Who can search it: only the person's own web search, by the operator `attachment:word`. The store method that reads it
(`MailStore.att_rows`) is called from the two search routes and from nowhere else (a test scans the source); the assistant's mail
tools, the agent views and the MCP servers never reach the store. `scope_allows` is the one place that decides what a token
may do, and it never reads a missing or empty capability list as «everything».

Removal: a message that leaves the store, a mailbox that is deleted, an attachment that changes or the person turning the
feature off removes its text, its words and its links. A text whose last link goes is removed with it.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import crypto

FLAG_ENV = "MAIL_ATTACHMENT_TEXT"
SCOPE = "mail.attachment_text"
FILE = "att.db"
MAX_TRIES = 3
MAX_WORDS_PER_TEXT = 20000
MAX_ROWS = 100_000
STATES = ("pending", "done", "skipped", "failed")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS text (sha TEXT PRIMARY KEY, enc BLOB NOT NULL, chars INTEGER NOT NULL DEFAULT 0, cut INTEGER NOT NULL DEFAULT 0, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tok (h TEXT NOT NULL, sha TEXT NOT NULL, PRIMARY KEY (h, sha)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS tok_sha ON tok(sha);
CREATE TABLE IF NOT EXISTS link (row INTEGER NOT NULL, aid TEXT NOT NULL, sig TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
  reason TEXT NOT NULL DEFAULT '', sha TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0, ts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (row, aid));
CREATE INDEX IF NOT EXISTS link_state ON link(state, row);
CREATE INDEX IF NOT EXISTS link_sha ON link(sha) WHERE sha <> '';
"""


def operator_on() -> bool:
    """The operator's switch (`MAIL_ATTACHMENT_TEXT`). Off by default: with it off no mailbox can be switched on and nothing runs."""
    return os.getenv(FLAG_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def scope_allows(capabilities: Optional[Sequence[str]], *, person_session: bool = False) -> bool:
    """May this caller read attachment text? The person's own interactive session: yes. Any other caller (an agent token, an MCP
    client, the service credential): only when its capability list names `mail.attachment_text` LITERALLY. A missing list, an
    empty list and a wildcard are not a grant."""
    if person_session:
        return True
    return isinstance(capabilities, (list, tuple, set, frozenset)) and SCOPE in capabilities


_WORD = re.compile(r"\w{2,40}", re.UNICODE)


def fold(s: str) -> str:
    """Lower case, accents removed (as the message index does): `Assurance` and `assurance` are one word."""
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def words(text: str, limit: int = MAX_WORDS_PER_TEXT) -> List[str]:
    """The distinct whole words of a text, folded, at most `limit` of them."""
    seen: Set[str] = set()
    out: List[str] = []
    for m in _WORD.finditer(fold(text)):
        w = m.group(0)
        if w not in seen:
            seen.add(w)
            out.append(w)
            if len(out) >= limit:
                break
    return out


def query_words(raw: Iterable[str]) -> List[str]:
    out: List[str] = []
    for v in raw:
        out += _WORD.findall(fold(str(v)))
    return out[:12]


def att_sig(key: bytes, name: str, size: int, mime: str) -> str:
    return crypto.mac(key, f"att|{name}|{int(size or 0)}|{mime}")


class AttIndex:
    """One mailbox's `att.db`. Every method runs under the owning store's lock (the store passes it in)."""

    def __init__(self, directory: str, key: bytes, mailbox: str, lock: Any):
        self.path = os.path.join(directory, FILE)
        self.key, self.mailbox, self.lock = key, mailbox, lock
        self._c: Optional[sqlite3.Connection] = None

    # ── plumbing ───────────────────────────────────────────────────────────
    @property
    def c(self) -> sqlite3.Connection:
        if self._c is None:
            c = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
            c.row_factory = sqlite3.Row
            try:
                c.execute("PRAGMA auto_vacuum=INCREMENTAL")
                c.execute("PRAGMA journal_mode=WAL")
            except sqlite3.Error:
                pass
            c.executescript(_SCHEMA)
            self._c = c
        return self._c

    def exists(self) -> bool:
        return os.path.isfile(self.path)

    def close(self) -> None:
        with self.lock:
            if self._c is not None:
                try:
                    self._c.close()
                except sqlite3.Error:
                    pass
                self._c = None

    def drop(self) -> None:
        """Remove the whole index: the file and its WAL and SHM. The text is gone, not hidden."""
        self.close()
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + suffix)
            except OSError:
                pass

    def size(self) -> int:
        n = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                n += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return n

    # ── links ──────────────────────────────────────────────────────────────
    def link_message(self, row: int, atts: Sequence[Tuple[str, str, int, str]]) -> int:
        """Bring the links of one message in step with its attachments `(id, name, size, mime)`: a new one is pending, one whose
        signature changed is pending again (and its old text may go), one that vanished is removed. Returns the pending count."""
        with self.lock:
            c = self.c
            have = {r["aid"]: r for r in c.execute("SELECT aid, sig, sha FROM link WHERE row=?", (row,))}
            want = {a[0]: att_sig(self.key, a[1], a[2], a[3]) for a in atts[:50]}
            for aid in set(have) - set(want):
                self._unlink(row, aid)
            for aid, sig in want.items():
                cur = have.get(aid)
                if cur is not None and cur["sig"] == sig:
                    continue
                if cur is not None:
                    self._unlink(row, aid)
                c.execute("INSERT INTO link(row, aid, sig, state, ts) VALUES (?,?,?,'pending',?)", (row, aid, sig, int(time.time())))
            c.commit()
            return c.execute("SELECT COUNT(*) FROM link WHERE row=? AND state='pending'", (row,)).fetchone()[0]

    def _unlink(self, row: int, aid: str) -> None:
        c = self.c
        r = c.execute("SELECT sha FROM link WHERE row=? AND aid=?", (row, aid)).fetchone()
        c.execute("DELETE FROM link WHERE row=? AND aid=?", (row, aid))
        if r is not None and r["sha"]:
            self._gc(r["sha"])

    def _gc(self, sha: str) -> None:
        """Remove a text nobody links to any more (its words go with it)."""
        c = self.c
        if c.execute("SELECT 1 FROM link WHERE sha=? LIMIT 1", (sha,)).fetchone() is None:
            c.execute("DELETE FROM tok WHERE sha=?", (sha,))
            c.execute("DELETE FROM text WHERE sha=?", (sha,))

    def forget_rows(self, rows: Iterable[int]) -> None:
        """A message left the store: its links, and the texts only it used."""
        with self.lock:
            if not self.exists():
                return
            c = self.c
            for row in rows:
                shas = [r["sha"] for r in c.execute("SELECT DISTINCT sha FROM link WHERE row=? AND sha<>''", (row,))]
                c.execute("DELETE FROM link WHERE row=?", (row,))
                for s in shas:
                    self._gc(s)
            c.commit()

    def prune(self, live_rows: Iterable[int]) -> int:
        """Drop the links of rows no message holds any more (a crash between the two databases). Returns how many rows."""
        with self.lock:
            live = set(live_rows)
            gone = [r[0] for r in self.c.execute("SELECT DISTINCT row FROM link") if r[0] not in live]
        if gone:
            self.forget_rows(gone)
        return len(gone)

    # ── work queue ─────────────────────────────────────────────────────────
    def pending(self, limit: int) -> List[Tuple[int, str]]:
        with self.lock:
            return [(r["row"], r["aid"]) for r in self.c.execute(
                "SELECT row, aid FROM link WHERE state='pending' ORDER BY row DESC LIMIT ?", (int(limit),))]

    def mark(self, row: int, aid: str, state: str, reason: str = "", sha: str = "") -> None:
        if state not in STATES:
            raise ValueError(state)
        with self.lock:
            self.c.execute("UPDATE link SET state=?, reason=?, sha=?, ts=?, tries=tries+? WHERE row=? AND aid=?",
                           (state, re.sub(r"[^a-z0-9_.:-]", "", reason.lower())[:40], sha, int(time.time()),
                            1 if state == "pending" else 0, row, aid))
            self.c.commit()

    def retry_or_fail(self, row: int, aid: str, reason: str) -> None:
        """A transient failure: stays pending until `MAX_TRIES`, then failed (with the reason code)."""
        with self.lock:
            r = self.c.execute("SELECT tries FROM link WHERE row=? AND aid=?", (row, aid)).fetchone()
            if r is not None and r["tries"] + 1 >= MAX_TRIES:
                self.mark(row, aid, "failed", reason)
            else:
                self.mark(row, aid, "pending", reason)

    def requeue(self, states: Sequence[str] = ("failed",)) -> int:
        with self.lock:
            q = ",".join("?" * len(states))
            n = self.c.execute(f"UPDATE link SET state='pending', tries=0, reason='' WHERE state IN ({q})", list(states)).rowcount
            self.c.commit()
            return n

    # ── text ───────────────────────────────────────────────────────────────
    def has_text(self, sha: str) -> bool:
        with self.lock:
            return self.c.execute("SELECT 1 FROM text WHERE sha=?", (sha,)).fetchone() is not None

    def put_text(self, sha: str, text: str, cut: bool = False) -> int:
        """Seal the text and index its words. Returns the number of words. Idempotent per content."""
        ws = words(text)
        with self.lock:
            c = self.c
            sealed = crypto.seal(self.key, self.mailbox, "att|" + sha, text.encode("utf-8"))
            c.execute("INSERT OR REPLACE INTO text(sha, enc, chars, cut, ts) VALUES (?,?,?,?,?)",
                      (sha, sealed, len(text), int(bool(cut)), int(time.time())))
            c.execute("DELETE FROM tok WHERE sha=?", (sha,))
            c.executemany("INSERT OR IGNORE INTO tok(h, sha) VALUES (?,?)", [(crypto.mac(self.key, "atok|" + w), sha) for w in ws])
            c.commit()
        return len(ws)

    def get_text(self, sha: str) -> Optional[str]:
        with self.lock:
            r = self.c.execute("SELECT enc FROM text WHERE sha=?", (sha,)).fetchone()
        if r is None:
            return None
        try:
            return crypto.open_sealed(self.key, self.mailbox, "att|" + sha, r["enc"]).decode("utf-8")
        except crypto.StoreUnavailable:
            return None

    def texts_of(self, row: int) -> List[Tuple[str, str]]:
        """(attachment id, text) of the indexed attachments of one message: for the person's own use (the proposals of ERI Files)."""
        with self.lock:
            links = [(r["aid"], r["sha"]) for r in self.c.execute("SELECT aid, sha FROM link WHERE row=? AND state='done' AND sha<>''", (row,))]
        out = []
        for aid, sha in links:
            t = self.get_text(sha)
            if t:
                out.append((aid, t))
        return out

    # ── search ─────────────────────────────────────────────────────────────
    def rows_matching(self, raw_words: Sequence[str]) -> Set[int]:
        """Message rows whose indexed attachments contain EVERY one of the words (whole words, folded)."""
        ws = query_words(raw_words)
        if not ws:
            return set()
        with self.lock:
            out: Optional[Set[int]] = None
            for w in ws:
                h = crypto.mac(self.key, "atok|" + w)
                got = {r[0] for r in self.c.execute(
                    "SELECT row FROM link WHERE state='done' AND sha IN (SELECT sha FROM tok WHERE h=?) LIMIT ?", (h, MAX_ROWS))}
                out = got if out is None else out & got
                if not out:
                    return set()
            return out or set()

    # ── what the person sees ───────────────────────────────────────────────
    def counts(self) -> Dict[str, Any]:
        with self.lock:
            by = {r[0]: r[1] for r in self.c.execute("SELECT state, COUNT(*) FROM link GROUP BY state")}
            skipped = {r[0] or "other": r[1] for r in self.c.execute("SELECT reason, COUNT(*) FROM link WHERE state IN ('skipped','failed') GROUP BY reason")}
            texts = self.c.execute("SELECT COUNT(*) FROM text").fetchone()[0]
        return {"indexed": by.get("done", 0), "pending": by.get("pending", 0), "skipped": by.get("skipped", 0), "failed": by.get("failed", 0),
                "reasons": skipped, "texts": texts}


def state_of(*, enabled: bool, operator: bool, gate: bool, counts: Optional[Dict[str, Any]], running: bool, why: str = "") -> Dict[str, Any]:
    """The visible state of the feature for one mailbox, codes only: `off | unavailable | indexing | waiting | ready`."""
    base = {"enabled": bool(enabled), "operator": bool(operator), "gate": bool(gate)}
    if not enabled:
        return {"state": "off", **base}
    if not operator:
        return {"state": "unavailable", "reason": "operator_off", **base, **(counts or {})}
    if not gate:
        return {"state": "unavailable", "reason": why or "gate_not_configured", **base, **(counts or {})}
    c = counts or {}
    st = "indexing" if running else "waiting" if c.get("pending") else "ready"
    return {"state": st, **base, **c}
