# SPDX-License-Identifier: MPL-2.0
"""The move log of the filing assistant (SPEC §999.6): `filing_log.sqlite` in `FILING_LOG_DIR` (WAL, mode 0600).

NO document text and no folder name in clear in a row: ids, hashes and evidence codes only. The two names a row needs (the original name,
the name it got) are SEALED with the mail store's master key (AES-GCM, associated data = person + row id), because undo has to restore
the original name. Without that key nothing is logged and the executor refuses (fail closed: an action that cannot be undone is not done).

A row is written BEFORE the effect (`planned`) and settled after (`done`, `failed`, or `unknown` when the answer was lost and the Files
journal must be asked). Habits live here too: a habit is evidence for the next decision, never a rule.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..mailclient import crypto

STATES = ("planned", "done", "undone", "failed", "unknown")
KINDS = ("save", "move", "rename", "copy_delete", "mkdir")
DAY = 86400

_SCHEMA = """
CREATE TABLE IF NOT EXISTS move_log (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, ts INTEGER NOT NULL, source TEXT NOT NULL, source_ref TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL, space_from TEXT, parent_from_uid TEXT, name_from BLOB, space_to TEXT NOT NULL, parent_to_uid TEXT, name_to BLOB,
  item_uid TEXT NOT NULL, item_uid_new TEXT, content_hash TEXT NOT NULL DEFAULT '', op_ids TEXT NOT NULL DEFAULT '[]', trash_id INTEGER,
  mode TEXT NOT NULL, decided_by TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 0, evidence TEXT NOT NULL DEFAULT '[]',
  state TEXT NOT NULL, undo_of TEXT, note TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS move_log_person_ts ON move_log(person, ts);
CREATE INDEX IF NOT EXISTS move_log_item ON move_log(item_uid, ts);
CREATE TABLE IF NOT EXISTS habit (
  person TEXT NOT NULL, domain TEXT NOT NULL, doc_type TEXT NOT NULL, folder_uid TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
  last_ts INTEGER NOT NULL, corrected_ts INTEGER, PRIMARY KEY(person, domain, doc_type, folder_uid));
"""


def log_dir() -> str:
    return os.getenv("FILING_LOG_DIR", "/data/filing")


class FilingLog:
    def __init__(self, directory: Optional[str] = None):
        self.dir = directory or log_dir()
        self.path = os.path.join(self.dir, "filing_log.sqlite")

    # ── plumbing ────────────────────────────────────────────────────────────
    def _c(self) -> sqlite3.Connection:
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        new = not os.path.exists(self.path)
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        if new:
            os.chmod(self.path, 0o600)
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(_SCHEMA)
        return c

    def _key(self) -> bytes:
        m = crypto.load_master()                             # StoreUnavailable when the mail store key is not configured: fail closed
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"eri-filing-log/v1", info=b"names").derive(m.wrap_key)

    def seal(self, person: str, row: str, name: Optional[str]) -> Optional[bytes]:
        return None if name is None else crypto.seal(self._key(), f"filing:{person}", row, name.encode("utf-8"))

    def unseal(self, person: str, row: str, blob: Optional[bytes]) -> Optional[str]:
        return None if blob is None else crypto.open_sealed(self._key(), f"filing:{person}", row, blob).decode("utf-8")

    # ── rows ────────────────────────────────────────────────────────────────
    def plan(self, person: str, *, kind: str, source: str, source_ref: str = "", space_from: Optional[str], parent_from_uid: Optional[str],
             name_from: Optional[str], space_to: str, parent_to_uid: Optional[str], name_to: Optional[str], item_uid: str, content_hash: str,
             op_ids: Sequence[str], mode: str, decided_by: str, confidence: float, evidence: Sequence[str], undo_of: Optional[str] = None,
             now: Optional[float] = None) -> str:
        if kind not in KINDS:
            raise ValueError("kind")
        rid = secrets.token_urlsafe(12)
        sealed_from, sealed_to = self.seal(person, rid, name_from), self.seal(person, rid, name_to)   # raises before anything is written
        c = self._c()
        try:
            c.execute("INSERT INTO move_log(id,person,ts,source,source_ref,kind,space_from,parent_from_uid,name_from,space_to,parent_to_uid,name_to,item_uid,"
                      "content_hash,op_ids,mode,decided_by,confidence,evidence,state,undo_of) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (rid, person, int(now if now is not None else time.time()), source, source_ref, kind, space_from, parent_from_uid, sealed_from,
                       space_to, parent_to_uid, sealed_to, item_uid, content_hash, json.dumps(list(op_ids)), mode, decided_by, float(confidence),
                       json.dumps(list(evidence)), "planned", undo_of))
            c.commit()
        finally:
            c.close()
        return rid

    def settle(self, rid: str, state: str, *, item_uid_new: Optional[str] = None, trash_id: Optional[int] = None, note: str = "",
               op_ids: Optional[Sequence[str]] = None, content_hash: Optional[str] = None) -> None:
        if state not in STATES:
            raise ValueError("state")
        c = self._c()
        try:
            sets, args = ["state=?", "note=?"], [state, note[:200]]
            if item_uid_new is not None:
                sets.append("item_uid_new=?")
                args.append(item_uid_new)
            if trash_id is not None:
                sets.append("trash_id=?")
                args.append(trash_id)
            if content_hash is not None:
                sets.append("content_hash=?")
                args.append(content_hash)
            if op_ids is not None:
                sets.append("op_ids=?")
                args.append(json.dumps(list(op_ids)))
            c.execute(f"UPDATE move_log SET {', '.join(sets)} WHERE id=?", (*args, rid))
            c.commit()
        finally:
            c.close()

    def get(self, rid: str) -> Optional[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return None
        c = self._c()
        try:
            r = c.execute("SELECT * FROM move_log WHERE id=?", (rid,)).fetchone()
            return self._row(r) if r else None
        finally:
            c.close()

    def _row(self, r: sqlite3.Row) -> Dict[str, Any]:
        d = dict(r)
        d["op_ids"], d["evidence"] = json.loads(d["op_ids"]), json.loads(d["evidence"])
        return d

    def rows(self, person: str, limit: int = 50) -> List[Dict[str, Any]]:
        """The person's own rows, newest first, WITHOUT the sealed names (those are for undo, not for a listing)."""
        if not os.path.exists(self.path):
            return []
        c = self._c()
        try:
            out = []
            for r in c.execute("SELECT * FROM move_log WHERE person=? ORDER BY ts DESC, rowid DESC LIMIT ?", (person, max(1, min(limit, 200)))):
                d = self._row(r)
                d.pop("name_from", None)
                d.pop("name_to", None)
                out.append(d)
            return out
        finally:
            c.close()

    def find_name(self, person: str, query: str, limit: int = 8) -> List[Dict[str, Any]]:
        """«Where did you put it?»: the person's own `done` rows whose (sealed) final name contains every word of `query`, newest first.
        Names are opened here and nowhere else; the caller shows them to the same person only."""
        words = [w for w in query.casefold().split() if len(w) >= 2][:6]
        if not words or not os.path.exists(self.path):
            return []
        c = self._c()
        out: List[Dict[str, Any]] = []
        try:
            for r in c.execute("SELECT * FROM move_log WHERE person=? AND state='done' AND undo_of IS NULL AND kind IN ('move','save','copy_delete') "
                               "ORDER BY ts DESC, rowid DESC LIMIT 2000", (person,)):
                name = self.unseal(person, r["id"], r["name_to"]) or ""
                if name and all(w in name.casefold() for w in words):
                    d = self._row(r)
                    d["name"] = name
                    d.pop("name_from", None)
                    d.pop("name_to", None)
                    out.append(d)
                    if len(out) >= limit:
                        break
            return out
        finally:
            c.close()

    def auto_filings(self, person: str, space: str, since: float) -> Dict[str, int]:
        """The filer's own acts (not the person's taps) into one space since `since`: `{filings, bad}`. A filing is bad when the person undid it or
        moved it themselves afterwards: the numbers of the circuit breaker (SPEC §999.7)."""
        if not os.path.exists(self.path):
            return {"filings": 0, "bad": 0}
        c = self._c()
        try:
            rows = c.execute("SELECT state, note FROM move_log WHERE person=? AND space_to=? AND ts>=? AND undo_of IS NULL AND decided_by!='person' "
                             "AND state IN ('done','undone')", (person, space, int(since))).fetchall()
        finally:
            c.close()
        return {"filings": len(rows), "bad": sum(1 for r in rows if r["state"] == "undone" or r["note"] == "moved_by_person")}

    def done_since(self, person: str, since: float, *, auto_only: bool = False) -> List[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return []
        c = self._c()
        try:
            q = "SELECT id, space_to, decided_by, kind FROM move_log WHERE person=? AND ts>=? AND undo_of IS NULL AND state='done'"
            if auto_only:
                q += " AND decided_by!='person'"
            return [dict(r) for r in c.execute(q, (person, int(since)))]
        finally:
            c.close()

    def mark_human_moved(self, rid: str) -> None:
        c = self._c()
        try:
            c.execute("UPDATE move_log SET note='moved_by_person' WHERE id=? AND note=''", (rid,))
            c.commit()
        finally:
            c.close()

    def placed_by_person_since(self, item_uid: str, since: float) -> bool:
        """Did a PERSON (not a filer's own decision) place this item after `since`? Then the audit leaves it where it is."""
        if not os.path.exists(self.path):
            return False
        c = self._c()
        try:
            return c.execute("SELECT 1 FROM move_log WHERE (item_uid=? OR item_uid_new=?) AND ts>=? AND state='done' AND decided_by='person' LIMIT 1",
                             (item_uid, item_uid, int(since))).fetchone() is not None
        finally:
            c.close()

    def count_since(self, person: str, since: float) -> int:
        if not os.path.exists(self.path):
            return 0
        c = self._c()
        try:
            return int(c.execute("SELECT COUNT(*) FROM move_log WHERE person=? AND ts>=? AND state IN ('planned','done','unknown') AND undo_of IS NULL",
                                 (person, int(since))).fetchone()[0])
        finally:
            c.close()

    def filer_moved_since(self, item_uid: str, since: float) -> bool:
        """The loop guard: did ANY person's filer place this item after `since`? (an undo does not count: it is how a person takes it back)"""
        if not os.path.exists(self.path):
            return False
        c = self._c()
        try:
            return c.execute("SELECT 1 FROM move_log WHERE (item_uid=? OR item_uid_new=?) AND ts>=? AND undo_of IS NULL AND state IN ('done','unknown') LIMIT 1",
                             (item_uid, item_uid, int(since))).fetchone() is not None
        finally:
            c.close()

    def used_folder(self, person: str, parent_to_uid: str) -> bool:
        if not os.path.exists(self.path):
            return False
        c = self._c()
        try:
            return c.execute("SELECT 1 FROM move_log WHERE person=? AND parent_to_uid=? AND state='done' AND undo_of IS NULL LIMIT 1",
                             (person, parent_to_uid)).fetchone() is not None
        finally:
            c.close()

    def used_folders(self, person: str) -> frozenset:
        """Every folder the filer (or the person's tap) has put something into: the «first filing into a folder always asks» rule."""
        if not os.path.exists(self.path):
            return frozenset()
        c = self._c()
        try:
            return frozenset(r[0] for r in c.execute("SELECT DISTINCT parent_to_uid FROM move_log WHERE person=? AND state='done' AND undo_of IS NULL AND parent_to_uid IS NOT NULL", (person,)))
        finally:
            c.close()

    # ── habits ──────────────────────────────────────────────────────────────
    def learn(self, person: str, domain: str, doc_type: str, folder_uid: str, now: Optional[float] = None) -> None:
        t = int(now if now is not None else time.time())
        c = self._c()
        try:
            c.execute("INSERT INTO habit(person,domain,doc_type,folder_uid,count,last_ts) VALUES (?,?,?,?,1,?) "
                      "ON CONFLICT(person,domain,doc_type,folder_uid) DO UPDATE SET count=count+1,last_ts=?", (person, domain, doc_type, folder_uid, t, t))
            c.commit()
        finally:
            c.close()

    def correct(self, person: str, domain: str, doc_type: str, folder_uid: str, now: Optional[float] = None) -> None:
        """A correction (an undo, another folder chosen) zeroes the habit that led there: it counts for nothing for 90 days."""
        c = self._c()
        try:
            c.execute("UPDATE habit SET corrected_ts=? WHERE person=? AND domain=? AND doc_type=? AND folder_uid=?",
                      (int(now if now is not None else time.time()), person, domain, doc_type, folder_uid))
            c.commit()
        finally:
            c.close()

    def habits(self, person: str, now: Optional[float] = None) -> List[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return []
        t = now if now is not None else time.time()
        c = self._c()
        try:
            out = []
            for r in c.execute("SELECT * FROM habit WHERE person=?", (person,)):
                ago = None if r["corrected_ts"] is None else int((t - r["corrected_ts"]) // DAY)
                out.append({"domain": r["domain"], "doc_type": r["doc_type"], "folder_uid": r["folder_uid"], "count": r["count"],
                            "corrected_days_ago": ago if ago is not None and ago < 90 else None})
            return out
        finally:
            c.close()
