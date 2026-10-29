"""Artifact store (SQLite): artifacts and their immutable versions.

An artifact belongs to ONE conversation (and to the conversation's owner, a
shared account for its members — SPEC §16.6). Every create/update adds a new
row in `artifact_versions`; versions are never rewritten. Access control is
NOT done here: `service.py` checks the conversation through the history API.

Separate database file from the history (`ARTIFACTS_STORE`, default next to
`CHAT_HISTORY_STORE`): artifacts are large blobs, and keeping them out of the
history database keeps its FTS index and backups lean.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS artifacts (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL,
        owner TEXT NOT NULL,
        type TEXT NOT NULL,
        language TEXT,
        title TEXT NOT NULL,
        latest_version INTEGER NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS artifacts_conv ON artifacts(conversation_id, created_at)",
    """CREATE TABLE IF NOT EXISTS artifact_versions (
        artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
        version INTEGER NOT NULL,
        type TEXT NOT NULL,
        language TEXT,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        size INTEGER NOT NULL,
        message_id TEXT,
        turn_id TEXT,
        created_at REAL NOT NULL,
        PRIMARY KEY (artifact_id, version))""",
    """CREATE TABLE IF NOT EXISTS artifact_reviews (
        artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
        version INTEGER NOT NULL,
        record TEXT NOT NULL,
        created_at REAL NOT NULL,
        PRIMARY KEY (artifact_id, version))""",
]


def default_path() -> str:
    explicit = os.getenv("ARTIFACTS_STORE", "").strip()
    if explicit:
        return explicit[len("sqlite:///"):] if explicit.startswith("sqlite:///") else explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "artifacts.sqlite")


def new_id() -> str:
    return "art_" + uuid.uuid4().hex[:16]


class ArtifactStore:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with self._conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            for s in SCHEMA:
                c.execute(s)
            # SPEC §54.5: the WORK space of an artifact (NULL = personal)
            have = {r[1] for r in c.execute("PRAGMA table_info(artifacts)").fetchall()}
            if "space_id" not in have:
                c.execute("ALTER TABLE artifacts ADD COLUMN space_id TEXT")
            # SPEC §81: the bytes of a binary version (a converted PDF); NULL = text
            vhave = {r[1] for r in c.execute("PRAGMA table_info(artifact_versions)").fetchall()}
            if "data" not in vhave:
                c.execute("ALTER TABLE artifact_versions ADD COLUMN data BLOB")

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    # ── reads ────────────────────────────────────────────────────────────────
    def get(self, aid: str) -> Optional[Dict[str, Any]]:
        with self._conn() as c:
            r = c.execute("SELECT * FROM artifacts WHERE id=?", (aid,)).fetchone()
        return dict(r) if r else None

    def versions(self, aid: str) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT artifact_id, version, type, language, title, size, message_id, created_at "
                "FROM artifact_versions WHERE artifact_id=? ORDER BY version", (aid,)).fetchall()
        return [dict(r) for r in rows]

    def version(self, aid: str, version: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._conn() as c:
            if version is None:
                r = c.execute("SELECT * FROM artifact_versions WHERE artifact_id=? "
                              "ORDER BY version DESC LIMIT 1", (aid,)).fetchone()
            else:
                r = c.execute("SELECT * FROM artifact_versions WHERE artifact_id=? AND version=?",
                              (aid, int(version))).fetchone()
        return dict(r) if r else None

    def by_conversation(self, cid: str) -> List[Dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM artifacts WHERE conversation_id=? ORDER BY created_at",
                             (cid,)).fetchall()
        return [dict(r) for r in rows]

    def by_owners(self, owners: Iterable[str], before: Optional[float] = None,
                  limit: int = 50, space_id: Any = "*") -> List[Dict[str, Any]]:
        """Artifacts of these owners, most recently updated first (`before` =
        `updated_at` cursor). `space_id`: None = personal only, a work space
        id = that space's (and the work scope's rows written before the
        column), "*" = no filter."""
        owners = list(owners)
        if not owners:
            return []
        where = [f"owner IN ({','.join('?' * len(owners))})"]
        args: List[Any] = list(owners)
        if space_id is None:
            where.append("space_id IS NULL")
        elif space_id != "*":
            where.append("(space_id=? OR space_id IS NULL)")
            args.append(space_id)
        if before is not None:
            where.append("updated_at < ?")
            args.append(float(before))
        with self._conn() as c:
            rows = c.execute(f"SELECT * FROM artifacts WHERE {' AND '.join(where)} "
                             "ORDER BY updated_at DESC LIMIT ?", (*args, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def count_conversation(self, cid: str) -> int:
        with self._conn() as c:
            return int(c.execute("SELECT COUNT(*) FROM artifacts WHERE conversation_id=?",
                                 (cid,)).fetchone()[0])

    def conversation_ids(self) -> List[str]:
        with self._conn() as c:
            return [r[0] for r in c.execute("SELECT DISTINCT conversation_id FROM artifacts")]

    # ── writes ───────────────────────────────────────────────────────────────
    def create(self, conversation_id: str, owner: str, type_: str, title: str, content: str,
               language: Optional[str] = None, turn_id: str = "",
               space_id: Optional[str] = None, data: Optional[bytes] = None) -> Dict[str, Any]:
        """`data`: the bytes of a binary artifact (SPEC §81); `content` is then
        its text summary and `size` the byte count."""
        now = time.time()
        aid = new_id()
        size = len(data) if data is not None else len(content.encode())
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO artifacts (id, conversation_id, owner, type, language, title, "
                      "latest_version, created_at, updated_at) VALUES (?,?,?,?,?,?,1,?,?)",
                      (aid, conversation_id, owner, type_, language, title, now, now))
            if space_id:
                c.execute("UPDATE artifacts SET space_id=? WHERE id=?", (space_id, aid))
            c.execute("INSERT INTO artifact_versions (artifact_id, version, type, language, title, "
                      "content, size, turn_id, created_at, data) VALUES (?,1,?,?,?,?,?,?,?,?)",
                      (aid, type_, language, title, content, size, turn_id, now,
                       sqlite3.Binary(data) if data is not None else None))
        return self.get(aid)  # type: ignore[return-value]

    def add_version(self, aid: str, type_: str, title: str, content: str,
                    language: Optional[str] = None, turn_id: str = "",
                    data: Optional[bytes] = None) -> Dict[str, Any]:
        now = time.time()
        size = len(data) if data is not None else len(content.encode())
        with self._lock, self._conn() as c:
            row = c.execute("SELECT latest_version FROM artifacts WHERE id=?", (aid,)).fetchone()
            if row is None:
                raise KeyError(aid)
            v = int(row[0]) + 1
            c.execute("INSERT INTO artifact_versions (artifact_id, version, type, language, title, "
                      "content, size, turn_id, created_at, data) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (aid, v, type_, language, title, content, size, turn_id, now,
                       sqlite3.Binary(data) if data is not None else None))
            c.execute("UPDATE artifacts SET latest_version=?, type=?, language=?, title=?, "
                      "updated_at=? WHERE id=?", (v, type_, language, title, now, aid))
        return self.get(aid)  # type: ignore[return-value]

    def link_message(self, refs: Iterable[Dict[str, Any]], message_id: str) -> None:
        """Record which assistant message produced each version (for the UI)."""
        with self._lock, self._conn() as c:
            for r in refs:
                c.execute("UPDATE artifact_versions SET message_id=? WHERE artifact_id=? "
                          "AND version=? AND message_id IS NULL",
                          (message_id, r["id"], int(r["version"])))

    def save_review(self, aid: str, version: int, record: Dict[str, Any]) -> None:
        """Save a quality review record for an artifact version (SPEC §111)."""
        now = time.time()
        with self._lock, self._conn() as c:
            c.execute("INSERT OR REPLACE INTO artifact_reviews (artifact_id, version, record, "
                      "created_at) VALUES (?,?,?,?)",
                      (aid, int(version), json.dumps(record, ensure_ascii=False), now))

    def get_review(self, aid: str, version: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Get the quality review record for an artifact version (latest if version is None)."""
        with self._conn() as c:
            if version is None:
                r = c.execute("SELECT record FROM artifact_reviews WHERE artifact_id=? "
                              "ORDER BY version DESC LIMIT 1", (aid,)).fetchone()
            else:
                r = c.execute("SELECT record FROM artifact_reviews WHERE artifact_id=? AND version=?",
                              (aid, int(version))).fetchone()
        if r is None:
            return None
        try:
            return json.loads(r[0])
        except ValueError:
            return None

    def delete_conversation(self, cid: str) -> int:
        with self._lock, self._conn() as c:
            return c.execute("DELETE FROM artifacts WHERE conversation_id=?", (cid,)).rowcount

    def delete(self, aid: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM artifacts WHERE id=?", (aid,))


_STORE: Dict[str, ArtifactStore] = {}


def store() -> ArtifactStore:
    path = default_path()
    st = _STORE.get(path)
    if st is None:
        st = _STORE[path] = ArtifactStore(path)
    return st
