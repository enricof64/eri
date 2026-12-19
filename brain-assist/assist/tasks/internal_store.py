# SPDX-License-Identifier: MPL-2.0
"""ERI's own task store: the `internal` task provider (SPEC §989).

For a person (or an install) with no CalDAV server and no Vikunja: tasks live in a SQLite file of
brain-assist, next to the chat history. Same contract as every other store (`backend.TaskBackend`,
`tests/test_tasks_contract.py` runs against it): lists, tasks with every field of `model.Task`,
strong ETags and `If-Match`, the usual error codes. What only a server of its own has (shared lists,
who-changed-it) is declared off in `capabilities`; the apps hide it and the tools say why.

Chosen per person: connector `tasks`, `backend = internal`. Nothing is created until somebody uses it,
and nothing else reads or writes this file: moving to CalDAV later is `tasks/migrate.py`'s job.

Why SQLite here and not eri-brain-api's Postgres (as for notes, SPEC §243): a task is small and
personal, brain-assist already keeps this kind of state in SQLite files on the versioned runner
(`brain_core.sqlite_migrate`), and a store that needs no second service is what a minimal install wants.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import uuid
from dataclasses import asdict
from typing import Any, Dict, List, Optional

from brain_core import sqlite_migrate as _sqlite_migrate

from ..errors import ApiError
from .backend import SHARING_UNSUPPORTED, Capabilities, ConflictError, Share
from .model import Reminder, Task, TaskList, apply_changes, iso_utc, utc_now
from .registry import BuildCtx, StoreSpec

_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql="""
        CREATE TABLE IF NOT EXISTS task_lists (
            user_id TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, color TEXT,
            created REAL NOT NULL, PRIMARY KEY (user_id, id));
        CREATE TABLE IF NOT EXISTS tasks (
            user_id TEXT NOT NULL, list_id TEXT NOT NULL, id TEXT NOT NULL, rev INTEGER NOT NULL,
            data TEXT NOT NULL, PRIMARY KEY (user_id, list_id, id));
        CREATE INDEX IF NOT EXISTS tasks_list ON tasks (user_id, list_id);
    """),
]
_EXPECT = {"task_lists": ("user_id", "id", "name", "color", "created"),
           "tasks": ("user_id", "list_id", "id", "rev", "data")}

DEFAULT_LIST = "Inbox"
LISTS_MAX = 200
TASKS_MAX = 20_000                      # per person
_TRANSIENT = ("id", "list_id", "etag")  # carried by the row, not by the JSON


def default_path() -> str:
    explicit = os.getenv("TASKS_STORE", "").strip()
    if explicit:
        return explicit[len("sqlite:///"):] if explicit.startswith("sqlite:///") else explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "tasks.sqlite")


def _etag(rev: int, data: str) -> str:
    return hashlib.sha1(f"{rev}|{data}".encode()).hexdigest()[:20]


def _strip(x: str) -> str:
    return (x or "").strip().strip('"')


class _Db:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)

    def conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c


_DBS: Dict[str, _Db] = {}
_DBS_LOCK = threading.Lock()


def db(path: Optional[str] = None) -> _Db:
    p = path or default_path()
    with _DBS_LOCK:
        if p not in _DBS:
            _DBS[p] = _Db(p)
        return _DBS[p]


def reset() -> None:
    """Forget the open files (tests: a new `TASKS_STORE` per test)."""
    with _DBS_LOCK:
        _DBS.clear()


def _task_of(row: sqlite3.Row) -> Task:
    d = json.loads(row["data"])
    d["reminders"] = [Reminder(**r) for r in d.get("reminders") or []]
    return Task(**{**d, "id": row["id"], "list_id": row["list_id"], "etag": _etag(row["rev"], row["data"])})


def _dump(t: Task) -> str:
    d = asdict(t)
    for k in _TRANSIENT:
        d.pop(k, None)
    d["reminders"] = [r.to_json() for r in t.reminders]
    return json.dumps(d, ensure_ascii=False, sort_keys=True)


class InternalTasks:
    """The `TaskBackend` over ERI's own SQLite file, for one person."""

    name = "internal"
    capabilities = Capabilities(sharing=False, attribution=False)

    def __init__(self, user: str, path: Optional[str] = None):
        self.user = user
        self.db = db(path)

    # ── lists ───────────────────────────────────────────────────────────────
    def _lists(self, c: sqlite3.Connection) -> List[sqlite3.Row]:
        return c.execute("SELECT * FROM task_lists WHERE user_id=? ORDER BY created, id", (self.user,)).fetchall()

    def _ctag(self, c: sqlite3.Connection, list_id: str) -> str:
        rows = c.execute("SELECT id, rev, data FROM tasks WHERE user_id=? AND list_id=? ORDER BY id",
                         (self.user, list_id)).fetchall()
        return hashlib.sha1("|".join(f"{r['id']}:{_etag(r['rev'], r['data'])}" for r in rows).encode()).hexdigest()[:16]

    @staticmethod
    def _list(c: sqlite3.Connection, r: sqlite3.Row, ctag: str) -> TaskList:
        return TaskList(id=r["id"], name=r["name"], color=r["color"], ctag=ctag)

    async def lists(self) -> List[TaskList]:
        with self.db.lock, self.db.conn() as c:
            rows = self._lists(c)
            if not rows:                      # a person's first look: there is always a place for a task
                c.execute("INSERT INTO task_lists (user_id, id, name, color, created) VALUES (?,?,?,?,?)",
                          (self.user, uuid.uuid4().hex[:12], DEFAULT_LIST, None, utc_now().timestamp()))
                rows = self._lists(c)
            return [self._list(c, r, self._ctag(c, r["id"])) for r in rows]

    async def create_list(self, name: str, color: Optional[str] = None) -> TaskList:
        name = " ".join((name or "").split())[:100]
        if not name:
            raise ApiError(422, "tasks.invalid", "a list needs a name")
        with self.db.lock, self.db.conn() as c:
            if c.execute("SELECT COUNT(*) FROM task_lists WHERE user_id=?", (self.user,)).fetchone()[0] >= LISTS_MAX:
                raise ApiError(422, "tasks.invalid", "too many lists")
            lid = uuid.uuid4().hex[:12]
            c.execute("INSERT INTO task_lists (user_id, id, name, color, created) VALUES (?,?,?,?,?)",
                      (self.user, lid, name, color, utc_now().timestamp()))
        return TaskList(id=lid, name=name, color=color, ctag=hashlib.sha1(b"").hexdigest()[:16])

    async def update_list(self, list_id: str, *, name: Optional[str] = None,
                          color: Optional[str] = None) -> TaskList:
        with self.db.lock, self.db.conn() as c:
            r = c.execute("SELECT * FROM task_lists WHERE user_id=? AND id=?", (self.user, list_id)).fetchone()
            if r is None:
                raise ApiError(404, "tasks.not_found", "list not found")
            nm = " ".join((name or "").split())[:100] or r["name"]
            col = color if color is not None else r["color"]
            c.execute("UPDATE task_lists SET name=?, color=? WHERE user_id=? AND id=?", (nm, col, self.user, list_id))
            return TaskList(id=list_id, name=nm, color=col, ctag=self._ctag(c, list_id))

    def _need_list(self, c: sqlite3.Connection, list_id: str) -> None:
        if c.execute("SELECT 1 FROM task_lists WHERE user_id=? AND id=?", (self.user, list_id)).fetchone() is None:
            raise ApiError(404, "tasks.not_found", "list not found")

    # ── tasks ───────────────────────────────────────────────────────────────
    async def tasks(self, list_id: str) -> List[Task]:
        with self.db.lock, self.db.conn() as c:
            self._need_list(c, list_id)
            return [_task_of(r) for r in c.execute(
                "SELECT * FROM tasks WHERE user_id=? AND list_id=? ORDER BY rowid", (self.user, list_id))]

    def _row(self, c: sqlite3.Connection, list_id: str, task_id: str) -> Optional[sqlite3.Row]:
        return c.execute("SELECT * FROM tasks WHERE user_id=? AND list_id=? AND id=?",
                         (self.user, list_id, task_id)).fetchone()

    async def get(self, list_id: str, task_id: str) -> Task:
        with self.db.lock, self.db.conn() as c:
            r = self._row(c, list_id, task_id)
        if r is None:
            raise ApiError(404, "tasks.not_found", "task not found")
        return _task_of(r)

    async def create(self, list_id: str, task: Task) -> Task:
        now = iso_utc(utc_now())
        uid = task.uid or uuid.uuid4().hex
        tid = uid                                          # the id IS the uid: a retried create is the same task
        t = Task(**{**asdict(task), "reminders": list(task.reminders), "labels": list(task.labels)})
        t.id, t.list_id, t.uid, t.created, t.modified = tid, list_id, uid, t.created or now, now
        data = _dump(t)
        with self.db.lock, self.db.conn() as c:
            self._need_list(c, list_id)
            have = self._row(c, list_id, tid)
            if have is not None:                           # same uid again in this list: idempotent, never a twin
                return _task_of(have)
            if c.execute("SELECT COUNT(*) FROM tasks WHERE user_id=?", (self.user,)).fetchone()[0] >= TASKS_MAX:
                raise ApiError(422, "tasks.invalid", "too many tasks")
            c.execute("INSERT INTO tasks (user_id, list_id, id, rev, data) VALUES (?,?,?,?,?)",
                      (self.user, list_id, tid, 1, data))
        t.etag = _etag(1, data)
        return t

    async def update(self, list_id: str, task_id: str, changes: Dict[str, Any],
                     if_match: Optional[str] = None) -> Task:
        with self.db.lock, self.db.conn() as c:
            r = self._row(c, list_id, task_id)
            if r is None:
                raise ApiError(404, "tasks.not_found", "task not found")
            cur = _task_of(r)
            if if_match and _strip(if_match) != cur.etag:
                raise ConflictError(cur)
            new = apply_changes(cur, changes)
            new.modified = iso_utc(utc_now())
            data, rev = _dump(new), r["rev"] + 1
            c.execute("UPDATE tasks SET rev=?, data=? WHERE user_id=? AND list_id=? AND id=?",
                      (rev, data, self.user, list_id, task_id))
        new.etag = _etag(rev, data)
        return new

    async def delete(self, list_id: str, task_id: str, if_match: Optional[str] = None) -> None:
        with self.db.lock, self.db.conn() as c:
            r = self._row(c, list_id, task_id)
            if r is None:
                return
            if if_match and _strip(if_match) != _task_of(r).etag:
                raise ConflictError(_task_of(r))
            c.execute("DELETE FROM tasks WHERE user_id=? AND list_id=? AND id=?", (self.user, list_id, task_id))

    async def delete_list(self, list_id: str) -> None:
        with self.db.lock, self.db.conn() as c:
            self._need_list(c, list_id)
            c.execute("DELETE FROM tasks WHERE user_id=? AND list_id=?", (self.user, list_id))
            c.execute("DELETE FROM task_lists WHERE user_id=? AND id=?", (self.user, list_id))

    # ── sharing: not here ───────────────────────────────────────────────────
    async def shares(self, list_id: str) -> List[Share]:
        return []

    async def share(self, list_id: str, principal: str, write: bool) -> None:
        raise ApiError(501, "tasks.unsupported", SHARING_UNSUPPORTED.replace("task server", "built-in task store"))

    async def unshare(self, list_id: str, principal: str) -> None:
        raise ApiError(501, "tasks.unsupported", SHARING_UNSUPPORTED.replace("task server", "built-in task store"))


async def _build(ctx: BuildCtx) -> Optional[InternalTasks]:
    """Only a person who chose it (connector `tasks`, `backend = internal`) gets it: the resolver
    reaches this builder through that choice, never as a fallback for somebody who linked nothing."""
    return InternalTasks(ctx.user_id)


STORE = StoreSpec("internal", "ERI (built-in)", _build, order=5)
