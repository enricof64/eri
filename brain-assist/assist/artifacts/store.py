# SPDX-License-Identifier: MPL-2.0
"""Artifact store (SQLite): artifacts and their immutable versions.

An artifact belongs to ONE conversation (and to the conversation's owner, a
shared account for its members — SPEC §16.6). A create/update adds a new row
in `artifact_versions`, except that further updates in the SAME turn amend the
version that turn made (SPEC §116: one version per turn, like commits squashed
into one). Only the latest version can be amended: older ones never change.
Past the version cap the oldest versions (never v1) are pruned. Access control is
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

from brain_core import sqlite_migrate as _sqlite_migrate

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


MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql=";\n".join(SCHEMA)),
    # SPEC §54.5: the WORK space of an artifact (NULL = personal)
    _sqlite_migrate.Migration(2, "space", fn=lambda c: _sqlite_migrate.add_column(c, "artifacts", "space_id", "TEXT")),
    # SPEC §81: the bytes of a binary version (a converted PDF); NULL = text
    _sqlite_migrate.Migration(3, "data", fn=lambda c: _sqlite_migrate.add_column(c, "artifact_versions", "data", "BLOB")),
    # SPEC §116: in-turn amends (count of edits folded in, time of the last)
    _sqlite_migrate.Migration(4, "edits", fn=lambda c: (
        _sqlite_migrate.add_column(c, "artifact_versions", "edits", "INTEGER"),
        _sqlite_migrate.add_column(c, "artifact_versions", "updated_at", "REAL"))),
    # SPEC §867: a file handed over by `send_file`: its original name, its sniffed MIME and a raster preview
    # (the first page of a PDF, a re-encoded image) shown on the card; all NULL for every other artifact
    _sqlite_migrate.Migration(5, "send_file", fn=lambda c: [
        _sqlite_migrate.add_column(c, "artifact_versions", col, decl)
        for col, decl in (("filename", "TEXT"), ("mime", "TEXT"), ("preview", "BLOB"), ("preview_mime", "TEXT"))]),
]
EXPECT = {"artifacts": ("id", "conversation_id", "owner", "latest_version", "space_id"),
          "artifact_versions": ("artifact_id", "version", "content", "data", "edits", "updated_at", "filename",
                                "mime", "preview", "preview_mime"),
          "artifact_reviews": ("artifact_id", "version", "record")}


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
        c = self._conn()
        try:
            c.execute("PRAGMA journal_mode=WAL")
            _sqlite_migrate.migrate(c, MIGRATIONS, expect=EXPECT)
            c.commit()
        finally:
            c.close()

    _uri = False

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10, uri=self._uri)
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
                "SELECT artifact_id, version, type, language, title, size, message_id, created_at, "
                "edits, updated_at, filename, mime FROM artifact_versions WHERE artifact_id=? ORDER BY version", (aid,)).fetchall()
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

    def previous(self, aid: str, version: int) -> Optional[Dict[str, Any]]:
        """The newest version before `version` (None = it is the first left)."""
        with self._conn() as c:
            r = c.execute("SELECT * FROM artifact_versions WHERE artifact_id=? AND version<? "
                          "ORDER BY version DESC LIMIT 1", (aid, int(version))).fetchone()
        return dict(r) if r else None

    def count_versions(self, aid: str) -> int:
        with self._conn() as c:
            return int(c.execute("SELECT COUNT(*) FROM artifact_versions WHERE artifact_id=?",
                                 (aid,)).fetchone()[0])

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
               space_id: Optional[str] = None, data: Optional[bytes] = None,
               filename: Optional[str] = None, mime: Optional[str] = None,
               preview: Optional[bytes] = None, preview_mime: Optional[str] = None) -> Dict[str, Any]:
        """`data`: the bytes of a binary artifact (SPEC §81); `content` is then
        its text summary and `size` the byte count. `filename`, `mime`, `preview`: SPEC §867 (`send_file`)."""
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
                      "content, size, turn_id, created_at, data, filename, mime, preview, preview_mime) "
                      "VALUES (?,1,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (aid, type_, language, title, content, size, turn_id, now,
                       sqlite3.Binary(data) if data is not None else None, filename, mime,
                       sqlite3.Binary(preview) if preview else None, preview_mime if preview else None))
        return self.get(aid)  # type: ignore[return-value]

    def add_version(self, aid: str, type_: str, title: str, content: str,
                    language: Optional[str] = None, turn_id: str = "",
                    data: Optional[bytes] = None,
                    max_versions: Optional[int] = None) -> Dict[str, Any]:
        """A new latest version. `max_versions`: when the artifact already has
        that many, the oldest ones except v1 are deleted first (SPEC §116) so
        the new one fits; numbers keep growing, so a list may have gaps."""
        now = time.time()
        size = len(data) if data is not None else len(content.encode())
        with self._lock, self._conn() as c:
            row = c.execute("SELECT latest_version FROM artifacts WHERE id=?", (aid,)).fetchone()
            if row is None:
                raise KeyError(aid)
            v = int(row[0]) + 1
            if max_versions is not None:
                self._prune(c, aid, max(1, int(max_versions)) - 1)
            c.execute("INSERT INTO artifact_versions (artifact_id, version, type, language, title, "
                      "content, size, turn_id, created_at, data) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (aid, v, type_, language, title, content, size, turn_id, now,
                       sqlite3.Binary(data) if data is not None else None))
            c.execute("UPDATE artifacts SET latest_version=?, type=?, language=?, title=?, "
                      "updated_at=? WHERE id=?", (v, type_, language, title, now, aid))
        return self.get(aid)  # type: ignore[return-value]

    @staticmethod
    def _prune(c: sqlite3.Connection, aid: str, keep: int) -> int:
        """Delete the oldest versions but v1 until at most `keep` are left
        (v1 always stays: the original the user asked for)."""
        nums = [int(r[0]) for r in c.execute(
            "SELECT version FROM artifact_versions WHERE artifact_id=? ORDER BY version", (aid,))]
        extra = len(nums) - max(keep, 1)
        if extra <= 0:
            return 0
        gone = nums[1:][:extra]
        for n in gone:
            c.execute("DELETE FROM artifact_versions WHERE artifact_id=? AND version=?", (aid, n))
            c.execute("DELETE FROM artifact_reviews WHERE artifact_id=? AND version=?", (aid, n))
        return len(gone)

    def amend_version(self, aid: str, version: int, type_: str, title: str, content: str,
                      language: Optional[str] = None) -> Dict[str, Any]:
        """Rewrite the LATEST version in place (SPEC §116: a further update in
        the turn that made it). Keeps its number, turn and message link."""
        now = time.time()
        size = len(content.encode())
        with self._lock, self._conn() as c:
            row = c.execute("SELECT latest_version FROM artifacts WHERE id=?", (aid,)).fetchone()
            if row is None:
                raise KeyError(aid)
            if int(row[0]) != int(version):
                raise ValueError(f"only the latest version can be amended ({aid} v{version})")
            c.execute("UPDATE artifact_versions SET type=?, language=?, title=?, content=?, size=?, "
                      "data=NULL, edits=COALESCE(edits, 1) + 1, updated_at=? "
                      "WHERE artifact_id=? AND version=?",
                      (type_, language, title, content, size, now, aid, int(version)))
            c.execute("UPDATE artifacts SET type=?, language=?, title=?, updated_at=? WHERE id=?",
                      (type_, language, title, now, aid))
        return self.get(aid)  # type: ignore[return-value]

    def delete_review(self, aid: str, version: int) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM artifact_reviews WHERE artifact_id=? AND version=?",
                      (aid, int(version)))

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


class _MemoryStore(ArtifactStore):
    """SPEC §713: the artifacts of temporary chats. A shared-cache in-memory SQLite database: no file, ever. One connection is
    held open so the database lives as long as the process; each artifact belongs to a conversation id `eph-<session id>` and
    is deleted when that session ends."""
    PATH = "file:eri_ephemeral_artifacts?mode=memory&cache=shared"

    def __init__(self):
        self._uri = True
        self._hold = sqlite3.connect(self.PATH, uri=True, check_same_thread=False)
        super().__init__(self.PATH)


EPH_PREFIX = "eph-"
_MEM: Optional[_MemoryStore] = None


def ephemeral_store() -> ArtifactStore:
    global _MEM
    if _MEM is None:
        _MEM = _MemoryStore()
    return _MEM


def is_ephemeral(conversation_id: str) -> bool:
    return str(conversation_id or "").startswith(EPH_PREFIX)


def store_for(aid: str) -> ArtifactStore:
    """The store that holds artifact `aid`: the in-memory one for a temporary chat's, else the normal one."""
    if _MEM is not None and _MEM.get(aid) is not None:
        return _MEM
    return store()


def drop_ephemeral(session_id: str) -> int:
    """The temporary chat's artifacts go with its session."""
    return _MEM.delete_conversation(EPH_PREFIX + session_id) if _MEM is not None else 0


_STORE: Dict[str, ArtifactStore] = {}


def store() -> ArtifactStore:
    from .. import ephemeral
    if ephemeral.QUIET.get():
        return ephemeral_store()          # SPEC §713: a temporary chat's turn never reaches the on-disk store
    path = default_path()
    st = _STORE.get(path)
    if st is None:
        st = _STORE[path] = ArtifactStore(path)
    return st
