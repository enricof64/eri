# SPDX-License-Identifier: MPL-2.0
"""Conversation history store: interface + SQLite implementation.

`HistoryStore` is the contract the rest of the code uses (service, routes,
end-of-conversation memory); `SqliteStore` is the only implementation for now.
A Postgres backend is a second class with the same public methods and the
same migration versions; `open_store()` picks it from the URL scheme.

Ownership filtering is NOT done here: the service (`service.py`) applies it,
since it knows the Principal. This module only reads and writes.

One database thread per file (`_DbThread`), with ONE persistent connection.
Until 2026-12 every operation opened a connection, ran `PRAGMA`, committed and
closed it, on the event loop: the close of the last WAL connection runs a
checkpoint, so each call cost a connect + fsync + checkpoint (2.9 ms on the
production disk, 7.6 ms on a Docker volume, ~10 calls a turn) and the loop
served nothing meanwhile. Now:

- every operation is a unit of work queued, in order (FIFO), to the database
  thread: reads see every write queued before them, whoever queued it;
- consecutive writes are grouped in ONE transaction (`BEGIN IMMEDIATE`, one
  commit, one fsync), each write in its own SAVEPOINT: a failing write is
  rolled back alone and its error goes to its caller, exactly as when it was a
  transaction of its own;
- an operation that returns something waits for its unit (same results, same
  exceptions as before); a write queued with `execute_later` (or inside
  `deferred()`) does not wait: its error is logged and counted. Only callers
  that never reacted to the error use it (the turn's bookkeeping);
- `flush()` waits for everything queued; `close()` flushes, checkpoints and
  stops the thread (the lifespan shutdown, `close_all`, and `atexit`). Nothing
  queued is dropped: a write queued after `close()` runs on the caller's thread.

WAL is enabled so readers on other connections (`_connect()`, which flushes
first) do not wait for the writer. `PRAGMA synchronous` is NOT changed.
"""
from __future__ import annotations

import atexit
import collections
import contextlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import migrations

log = logging.getLogger("brain-assist.history.store")

JSON_FIELDS = ("meta", "sender", "knowledge_folders")

# Origin of a conversation (SPEC §16.5). `chat` = threads started in the chat
# app / web (the chat app's default view); `assistant` = side-key Assist,
# voice, car and in-app quick requests; then WhatsApp, the secretary and the
# OpenAI-compatible API.
CATEGORIES = ("chat", "assistant", "whatsapp", "secretary", "api",
              # conversations imported from another tool (SPEC §17.5)
              "imported",
              # ERI Code sessions (SPEC §25), created by brain-assist only
              "code")
CHAT_CHANNELS = ("app", "chat", "web", "import")
#: A list filter, not a category (SPEC §78.4): quick requests plus spoken chats.
VOICE = "voice"


def category_for(channel: str, meta: Optional[Dict[str, Any]] = None) -> str:
    if (meta or {}).get("secretary"):
        return "secretary"
    if channel in ("whatsapp", "api", "code"):
        return channel
    return "chat" if channel in CHAT_CHANNELS else "assistant"


def _owners(owner: Any) -> List[str]:
    return [owner] if isinstance(owner, str) else list(owner)


class Reach(list):
    """Owners a listing covers, plus the shared folders (SPEC §805) whose
    `visibility='folder'` chats the viewer may also read. A plain list means
    no shared folder, so every older caller is unchanged."""
    extra_projects: Tuple[str, ...] = ()

    def __init__(self, owners: Iterable[str] = (), extra_projects: Iterable[str] = ()):
        super().__init__(owners)
        self.extra_projects = tuple(extra_projects)


def _extra(owner: Any) -> List[str]:
    return list(getattr(owner, "extra_projects", ()) or ())


def _owner_clause(owners: List[str], extra: List[str], a: str = "c") -> tuple:
    """`owner IN (...)`, or that OR a chat of a shared folder (SPEC §805.7)."""
    sql = f"{a}.owner IN ({','.join('?' * len(owners))})"
    args: List[Any] = list(owners)
    if extra:
        sql = (f"({sql} OR ({a}.project_id IN ({','.join('?' * len(extra))}) "
               f"AND {a}.visibility='folder'))")
        args += extra
    return sql, args


def attachment_public(r: Dict[str, Any]) -> Dict[str, Any]:
    """What a client sees of an attachment row (contract: SPEC attachment viewer)."""
    kind = r.get("kind") or "other"
    mime = r.get("mime") or ""
    if kind == "file" or kind not in ("image", "pdf", "text", "audio", "video", "other"):
        kind = "other"
    return {"id": r["id"], "name": r["name"], "mime": mime, "size": r["size"], "kind": kind,
            "available": bool(r.get("stored")), "thumb": bool(r.get("thumb")),
            "width": r.get("width"), "height": r.get("height")}


def new_id() -> str:
    return uuid.uuid4().hex


def vis_sql(vis: Optional[Dict[str, Any]], a: str = "c") -> tuple:
    """The space clause of a conversation listing (SPEC §54.2): `vis` None =
    no clause (internal callers); `{"space_id": None}` = the personal space
    (rows without a space); a work space adds the visibility rule — `private`
    rows only for their author, `project` rows (and those written before the
    column, NULL) for everyone, or, for a project-scoped member (`folders`),
    only those filed in the chat folders of their projects."""
    if vis is None:
        return "", []
    sid = vis.get("space_id")
    if not sid:
        return f"{a}.space_id IS NULL", []
    shared = f"COALESCE({a}.visibility, 'project') <> 'private'"
    args: List[Any] = [sid, vis.get("viewer") or ""]
    folders = vis.get("folders")
    if folders is not None:
        folders = list(folders)
        shared += (f" AND {a}.project_id IN ({','.join('?' * len(folders))})" if folders
                   else " AND 0")
        args.extend(folders)
    h = vis.get("history")
    if h:
        # SPEC §53.7: a member invited without the full history reads the chats created
        # after the invitation (their own chats always); the cutoff is per project folder
        # or space-wide («default»)
        me = vis.get("viewer") or ""
        if h.get("default") is not None:
            shared += f" AND ({a}.created_at >= ? OR {a}.author=?)"
            args.extend([h["default"], me])
        for fid, ts in sorted((h.get("folders") or {}).items()):
            shared += f" AND NOT ({a}.project_id=? AND {a}.created_at < ? AND COALESCE({a}.author,'')<>?)"
            args.extend([fid, ts, me])
    return (f"({a}.space_id IS NULL OR {a}.space_id=?) AND "
            f"(({a}.visibility='private' AND {a}.author=?) OR ({shared}))", args)


def folder_sql(vis: Optional[Dict[str, Any]], a: str = "p") -> tuple:
    """Same as `vis_sql` for chat folders: a project-scoped member sees only
    the folders of their projects."""
    if vis is None:
        return "", []
    sid = vis.get("space_id")
    if not sid:
        return f"{a}.space_id IS NULL", []
    out, args = f"({a}.space_id IS NULL OR {a}.space_id=?)", [sid]
    pids = vis.get("brain_projects")
    if pids is not None:
        pids = list(pids)
        out += (f" AND {a}.brain_project_id IN ({','.join('?' * len(pids))})" if pids else " AND 0")
        args.extend(pids)
    return out, args


def _decode(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    d = dict(row)
    for k in JSON_FIELDS:
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k]) if d[k] else None
            except ValueError:
                d[k] = None
    return d


def _enc(v: Any) -> Optional[str]:
    return None if v is None else json.dumps(v, ensure_ascii=False)


class HistoryStore:
    """Common base. The public methods of `SqliteStore` ARE the contract: a
    Postgres implementation must provide all of them with the same semantics.
    `execute`/`changed` take standard SQL with `?` placeholders (used by the
    end-of-conversation memory for its own table); a Postgres implementation
    translates them to `%s`."""

    def execute(self, sql: str, args: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def changed(self, sql: str, args: Sequence[Any] = ()) -> int:
        raise NotImplementedError


_READ_HEADS = ("select", "pragma", "explain", "values")
_WRITE_WORDS = re.compile(r"\b(insert|update|delete|replace|create|drop|alter)\b", re.I)


def is_read(sql: str) -> bool:
    """A statement that writes nothing (runs outside a write transaction)."""
    head = sql.lstrip().split(None, 1)[0].lower() if sql.strip() else ""
    if head in _READ_HEADS:
        return True
    return head == "with" and not _WRITE_WORDS.search(sql)


class _Job:
    __slots__ = ("fn", "write", "wait", "what", "done", "result", "exc")

    def __init__(self, fn, write: bool, wait: bool, what: str = ""):
        self.fn, self.write, self.wait, self.what = fn, write, wait, what
        self.done = threading.Event()
        self.result: Any = None
        self.exc: Optional[BaseException] = None


class _DbThread:
    """One thread, one connection, a FIFO of units of work (see the module
    docstring). Started on the first operation, stopped by `close()`, started
    again by the next operation."""

    MAX_BATCH = 64            # units taken from the queue at once
    IDLE_CHECKPOINT_S = 5.0   # an idle thread that wrote checkpoints the WAL (PASSIVE)

    def __init__(self, store: "SqliteStore"):
        self.store = store
        self._cv = threading.Condition()
        self._q: "collections.deque[_Job]" = collections.deque()
        self._thread: Optional[threading.Thread] = None
        self._stop = False
        self._conn: Optional[sqlite3.Connection] = None
        self._ino: Optional[Tuple[int, int]] = None
        self._dirty = False
        self._closed = False      # close() ran: a deferred write runs on the caller's thread
        self._running = False     # a batch is being written
        self.stats = {"units": 0, "batches": 0, "commits": 0, "deferred": 0,
                      "deferred_errors": 0, "max_queue": 0}

    # ── the caller's side ────────────────────────────────────────────────────
    def in_thread(self) -> bool:
        return threading.current_thread() is self._thread

    def submit(self, fn, write: bool, wait: bool = True, what: str = "") -> Any:
        if self.in_thread():                      # a unit that calls the store: run it inline
            return fn(self._conn)
        job = _Job(fn, write, wait, what)
        with self._cv:
            if not wait and self._closed:
                inline = True
            else:
                inline = False
                self._closed = False
                self._q.append(job)
                self.stats["max_queue"] = max(self.stats["max_queue"], len(self._q))
                if not wait:
                    self.stats["deferred"] += 1
                if self._thread is None or not self._thread.is_alive():
                    self._stop = False
                    self._thread = threading.Thread(target=self._loop, name="history-db", daemon=True)
                    self._thread.start()
                self._cv.notify()
        if inline:
            self._run_inline(job)
            return None
        if not wait:
            return None
        job.done.wait()
        if job.exc is not None:
            raise job.exc
        return job.result

    def _run_inline(self, job: _Job) -> None:
        """After `close()`: the unit runs at once on a connection of its own,
        like before this thread existed. Never dropped."""
        c = self.store._open_raw()
        try:
            c.isolation_level = None
            self._run_batch_on(c, [job])
        finally:
            c.close()

    def flush(self, timeout: Optional[float] = None) -> bool:
        """Wait until every unit queued before this call is done. True if so."""
        if self.in_thread():
            return True
        with self._cv:
            if not self._q and not self._busy():
                return True
        marker = _Job(lambda c: None, False, True, "flush")
        with self._cv:
            if self._thread is None or not self._thread.is_alive():
                return not self._q
            self._q.append(marker)
            self._cv.notify()
        return marker.done.wait(timeout)

    def pending(self) -> int:
        with self._cv:
            return len(self._q)

    def _busy(self) -> bool:
        return self._running

    def close(self, timeout: Optional[float] = None) -> bool:
        """Flush, checkpoint (TRUNCATE), close the connection, stop the thread.
        True when everything queued was written."""
        if self.in_thread():
            return False
        with self._cv:
            t = self._thread
            self._stop = True
            self._closed = True
            self._cv.notify()
        if t is None:
            return True
        t.join(timeout)
        ok = not t.is_alive()
        if not ok:
            log.warning("history: %d writes still queued at close", self.pending())
        return ok

    # ── the thread ───────────────────────────────────────────────────────────
    def _loop(self) -> None:
        try:
            while True:
                batch: List[_Job] = []
                with self._cv:
                    if not self._q and not self._stop:
                        self._cv.wait(self.IDLE_CHECKPOINT_S if self._dirty else None)
                    if not self._q and self._stop:
                        break
                    if self._q:
                        batch = [self._q.popleft() for _ in range(min(len(self._q), self.MAX_BATCH))]
                        self._running = True
                if not batch:
                    if self._dirty:               # idle after writing: fold the WAL back in
                        self._checkpoint("PASSIVE")
                    continue
                try:
                    self._run_batch(batch)
                finally:
                    with self._cv:
                        self._running = False
        finally:
            self._checkpoint("TRUNCATE")
            self._close_conn()
            with self._cv:
                if self._thread is threading.current_thread():
                    self._thread = None
                leftover = list(self._q)
                self._q.clear()
            for job in leftover:                  # queued during the very last instant of a close
                self._run_inline(job)

    def _connection(self) -> sqlite3.Connection:
        """The persistent connection, opened again if the file was replaced or
        deleted underneath (a restore, the tests)."""
        try:
            st = os.stat(self.store.path)
            ino: Optional[Tuple[int, int]] = (st.st_dev, st.st_ino)
        except OSError:
            ino = None
        if self._conn is not None and (ino is None or ino != self._ino):
            self._close_conn()
        if self._conn is None:
            c = self.store._open_raw()
            c.isolation_level = None              # transactions are opened and committed here
            self._conn = c
            try:
                st = os.stat(self.store.path)
                self._ino = (st.st_dev, st.st_ino)
            except OSError:
                self._ino = None
        return self._conn

    def _close_conn(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):
                self._conn.close()
        self._conn, self._ino = None, None

    def _checkpoint(self, mode: str) -> None:
        if self._conn is None:
            return
        try:
            self._conn.execute(f"PRAGMA wal_checkpoint({mode})")
            self._dirty = False
        except sqlite3.Error:
            pass

    def _run_batch(self, batch: List[_Job]) -> None:
        try:
            c = self._connection()
        except BaseException as e:  # noqa: BLE001 — every unit of the batch gets the error
            for job in batch:
                self._finish(job, None, e)
            return
        self._run_batch_on(c, batch)

    def _run_batch_on(self, c: sqlite3.Connection, batch: List[_Job]) -> None:
        """Runs of reads in autocommit; runs of writes in one transaction,
        one SAVEPOINT per unit. A unit's result is handed back only after the
        COMMIT that made it durable."""
        self.stats["batches"] += 1
        i = 0
        while i < len(batch):
            if not batch[i].write:
                job = batch[i]
                try:
                    res = job.fn(c)
                except BaseException as e:  # noqa: BLE001
                    self._finish(job, None, e)
                else:
                    self._finish(job, res, None)
                i += 1
                continue
            j = i
            while j < len(batch) and batch[j].write:
                j += 1
            self._run_writes(c, batch[i:j])
            i = j

    def _run_writes(self, c: sqlite3.Connection, jobs: List[_Job]) -> None:
        done: List[Tuple[_Job, Any, Optional[BaseException]]] = []
        try:
            c.execute("BEGIN IMMEDIATE")
        except BaseException as e:  # noqa: BLE001 — locked past the timeout, disk error
            for job in jobs:
                self._finish(job, None, e)
            return
        for job in jobs:
            try:
                c.execute("SAVEPOINT unit")
            except BaseException as e:  # noqa: BLE001
                done.append((job, None, e))
                continue
            try:
                res = job.fn(c)
            except BaseException as e:  # noqa: BLE001
                with contextlib.suppress(Exception):
                    c.execute("ROLLBACK TO unit")
                    c.execute("RELEASE unit")
                done.append((job, None, e))
            else:
                try:
                    c.execute("RELEASE unit")
                    done.append((job, res, None))
                except BaseException as e:  # noqa: BLE001
                    done.append((job, None, e))
        try:
            c.execute("COMMIT")
            self.stats["commits"] += 1
            self._dirty = True
        except BaseException as e:  # noqa: BLE001 — nothing of the batch is written
            with contextlib.suppress(Exception):
                c.execute("ROLLBACK")
            done = [(job, None, exc if exc is not None else e) for job, _, exc in done]
        for job, res, exc in done:
            self._finish(job, res, exc)

    def _finish(self, job: _Job, result: Any, exc: Optional[BaseException]) -> None:
        self.stats["units"] += 1
        job.result, job.exc = result, exc
        if exc is not None and not job.wait:
            self.stats["deferred_errors"] += 1
            log.error("history: a deferred write failed (%s): %s: %s", job.what or "write",
                      type(exc).__name__, exc)
        job.done.set()


class SqliteStore(HistoryStore):
    _migrated: Dict[str, bool] = {}
    _lock = threading.Lock()

    def __init__(self, path: str):
        self.path = path
        self._db = _DbThread(self)
        self._defer = threading.local()

    # ── connection ──────────────────────────────────────────────────────────
    def _open_raw(self) -> sqlite3.Connection:
        """A new connection, the schema migrated once per process and file."""
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        if not self._migrated.get(self.path):
            with self._lock:
                if not self._migrated.get(self.path):
                    c.execute("PRAGMA journal_mode=WAL")
                    migrations.migrate(c)
                    self._migrated[self.path] = True
        return c

    def _connect(self) -> sqlite3.Connection:
        """A connection of the caller's own (multi-statement transactions of
        other modules, the tests). Everything queued is written first, so it
        reads what the store wrote."""
        self.flush()
        return self._open_raw()

    def flush(self, timeout: Optional[float] = None) -> bool:
        """Wait until every queued operation is written. True if so."""
        return self._db.flush(timeout)

    def close(self, timeout: Optional[float] = None) -> bool:
        """Flush, checkpoint and close (the next operation opens it again)."""
        return self._db.close(timeout)

    def db_stats(self) -> Dict[str, Any]:
        return {**self._db.stats, "queued": self._db.pending()}

    @contextlib.contextmanager
    def deferred(self, what: str = ""):
        """Inside the block, on this thread, `execute` of a write statement is
        queued without waiting (`execute_later`) and returns `[]`; reads and
        `changed` still wait, and see the queued writes. Only for callers that
        never reacted to a write error (they logged it and went on)."""
        prev = getattr(self._defer, "what", None)
        self._defer.what = what or "deferred"
        try:
            yield self
        finally:
            self._defer.what = prev

    def run(self, fn, write: bool = True, wait: bool = True, what: str = "") -> Any:
        """A unit of work `fn(conn)` on the database thread (one SAVEPOINT of
        the batch's transaction when `write`). `conn` must not BEGIN/COMMIT."""
        return self._db.submit(fn, write, wait, what)

    def migrate(self) -> List[int]:
        """Apply missing migrations (even if already done in this process)."""
        self.flush()
        c = sqlite3.connect(self.path, timeout=10)
        try:
            applied = migrations.migrate(c)
            self._migrated[self.path] = True
            return applied
        finally:
            c.close()

    def version(self) -> int:
        return self.run(migrations.current_version, write=False)

    def execute(self, sql: str, args: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        args = tuple(args)
        if is_read(sql):
            return self.run(lambda c: [_decode(r) for r in c.execute(sql, args).fetchall()], write=False)
        what = getattr(self._defer, "what", None)
        if what is not None:
            self.execute_later(sql, args, what)
            return []
        return self.run(lambda c: [_decode(r) for r in c.execute(sql, args).fetchall()])

    def execute_later(self, sql: str, args: Sequence[Any] = (), what: str = "") -> None:
        """A write that does not wait (see the module docstring): queued in
        order, its error logged and counted, never raised."""
        args = tuple(args)
        self.run(lambda c: c.execute(sql, args) and None, wait=False, what=what or sql.split(None, 1)[0])

    def changed(self, sql: str, args: Sequence[Any] = ()) -> int:
        args = tuple(args)
        return self.run(lambda c: int(c.execute(sql, args).rowcount or 0))

    def one(self, sql: str, args: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        rows = self.execute(sql, args)
        return rows[0] if rows else None

    # ── projects ─────────────────────────────────────────────────────────────
    def create_project(self, owner: str, name: str, description: str = "", instructions: str = "",
                       icon: Optional[str] = None, color: Optional[str] = None,
                       kind: str = "user", space_id: Optional[str] = None,
                       brain_project_id: Optional[str] = None) -> Dict[str, Any]:
        pid, now = new_id(), time.time()
        if space_id or brain_project_id:      # SPEC §54: the space columns only when used
            self.execute("INSERT INTO projects (id, owner, name, description, instructions, icon, "
                         "color, kind, created_at, updated_at, space_id, brain_project_id) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (pid, owner, name, description, instructions, icon, color, kind, now, now,
                          space_id, brain_project_id))
        else:
            self.execute("INSERT INTO projects (id, owner, name, description, instructions, icon, "
                         "color, kind, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (pid, owner, name, description, instructions, icon, color, kind, now, now))
        return self.get_project(pid)  # type: ignore[return-value]

    def project_for_brain(self, owner: str, brain_project_id: str) -> Optional[Dict[str, Any]]:
        """The chat folder of a first-class project, if it has one (SPEC §54.3)."""
        return self.one("SELECT * FROM projects WHERE owner=? AND brain_project_id=?",
                        (owner, brain_project_id))

    def get_project(self, pid: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM projects WHERE id=?", (pid,))

    def system_project(self, owner: str, kind: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM projects WHERE owner=? AND kind=?", (owner, kind))

    def list_projects(self, owner: Any, archived: Optional[bool] = None,
                      viewer: Optional[str] = None,
                      vis: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Projects of `owner` (one user or several). System projects (the
        secretary's) are listed only for the `viewer` itself. `vis`: the
        space clause (`folder_sql`)."""
        owners, extra = _owners(owner), _extra(owner)
        if not owners:
            return []
        viewer = viewer or owners[0]
        own = f"p.owner IN ({','.join('?' * len(owners))})"
        oargs: List[Any] = list(owners)
        if extra:
            own = f"({own} OR p.id IN ({','.join('?' * len(extra))}))"
            oargs += extra
        where = [own, "(p.owner=? OR p.kind='user')"]
        args: List[Any] = [*oargs, viewer]
        fw, fa = folder_sql(vis)
        if fw:
            where.append(fw)
            args.extend(fa)
        if archived is not None:
            where.append("p.archived=?")
            args.append(1 if archived else 0)
        return self.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM conversations c WHERE c.project_id=p.id "
            "AND c.deleted_at IS NULL) AS conversation_count, "
            "COALESCE((SELECT s.pinned FROM project_user_state s WHERE s.project_id=p.id "
            "AND s.user_id=?), 0) AS pinned "
            f"FROM projects p WHERE {' AND '.join(where)} "
            "ORDER BY p.kind <> 'user', p.updated_at DESC", [viewer, *args])

    def project_pinned(self, pid: str, user_id: str) -> bool:
        r = self.one("SELECT pinned FROM project_user_state WHERE project_id=? AND user_id=?", (pid, user_id))
        return bool((r or {}).get("pinned"))

    def set_project_pinned(self, pid: str, user_id: str, pinned: bool) -> None:
        self.execute("INSERT INTO project_user_state (project_id, user_id, pinned, updated_at) VALUES (?,?,?,?) "
                     "ON CONFLICT(project_id, user_id) DO UPDATE SET pinned=excluded.pinned, "
                     "updated_at=excluded.updated_at", (pid, user_id, 1 if pinned else 0, time.time()))

    def update_project(self, pid: str, fields: Dict[str, Any]) -> None:
        allowed = ("name", "description", "instructions", "icon", "color", "archived",
                   "knowledge_folders", "default_agent_id", "brain_project_id", "default_style")
        sets = {k: (_enc(v) if k == "knowledge_folders" else v)
                for k, v in fields.items() if k in allowed}
        if not sets:
            return
        sets["updated_at"] = time.time()
        self.execute(f"UPDATE projects SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                     (*sets.values(), pid))

    def delete_project(self, pid: str, delete_conversations: bool,
                       by: Optional[str] = None) -> int:
        """`delete_conversations`: they go to the trash (SPEC §74), out of the
        folder that is deleted; a restore brings them back unfiled."""
        n = 0
        if delete_conversations:
            ids = [r["id"] for r in self.execute(
                "SELECT id FROM conversations WHERE project_id=? AND deleted_at IS NULL", (pid,))]
            n = sum(1 for cid in ids if self.trash_conversation(cid, by or ""))
        self.execute("DELETE FROM projects WHERE id=?", (pid,))
        return n

    # ── conversations ───────────────────────────────────────────────────────
    def create_conversation(self, owner: str, channel: str, cid: Optional[str] = None,
                            title: str = "", title_source: str = "none",
                            project_id: Optional[str] = None, channel_key: Optional[str] = None,
                            read_only: bool = False, model: Optional[str] = None,
                            meta: Optional[Dict[str, Any]] = None,
                            created_at: Optional[float] = None,
                            category: Optional[str] = None, space_id: Optional[str] = None,
                            author: Optional[str] = None,
                            visibility: Optional[str] = None) -> Dict[str, Any]:
        cid = cid or new_id()
        now = created_at or time.time()
        category = category if category in CATEGORIES else category_for(channel, meta)
        if space_id:
            # SPEC §54: a work-space conversation; personal rows keep the
            # statement (and the columns) they always had
            self.execute("INSERT INTO conversations (id, owner, project_id, title, title_source, "
                         "channel, channel_key, read_only, model, meta, created_at, updated_at, "
                         "category, space_id, author, visibility) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (cid, owner, project_id, title, title_source, channel, channel_key,
                          1 if read_only else 0, model, _enc(meta or {}), now, now, category,
                          space_id, author, visibility))
            return self.get_conversation(cid)  # type: ignore[return-value]
        self.execute("INSERT INTO conversations (id, owner, project_id, title, title_source, channel, "
                     "channel_key, read_only, model, meta, created_at, updated_at, category) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (cid, owner, project_id, title, title_source, channel, channel_key,
                      1 if read_only else 0, model, _enc(meta or {}), now, now, category))
        return self.get_conversation(cid)  # type: ignore[return-value]

    def get_conversation(self, cid: str) -> Optional[Dict[str, Any]]:
        """A conversation NOT in the trash (SPEC §74): everything that reads,
        continues or files a chat goes through here, so a trashed one is
        simply not there. `conversation_any` sees the trash too."""
        return self.one("SELECT * FROM conversations WHERE id=? AND deleted_at IS NULL", (cid,))

    def conversation_any(self, cid: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM conversations WHERE id=?", (cid,))

    def latest_by_key(self, owner: str, channel_key: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM conversations WHERE owner=? AND channel_key=? "
                        "AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 1", (owner, channel_key))

    def update_conversation(self, cid: str, fields: Dict[str, Any], touch: bool = False) -> None:
        allowed = ("title", "title_source", "project_id", "pinned", "archived", "model", "summary",
                   "summary_seq", "current_leaf_id", "meta", "read_only", "knowledge_folders",
                   "visibility")
        sets = {k: (_enc(v) if k in ("meta", "knowledge_folders") else v)
                for k, v in fields.items() if k in allowed}
        if touch:
            sets["updated_at"] = time.time()
        if not sets:
            return
        self.execute(f"UPDATE conversations SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                     (*sets.values(), cid))

    def delete_conversation(self, cid: str) -> None:
        """Permanent (internal callers: imports, retention, the purge)."""
        ids = self.conversation_attachment_ids(cid)
        self.execute("DELETE FROM conversations WHERE id=?", (cid,))
        self.execute("DELETE FROM turn_runs WHERE conversation_id=?", (cid,))
        _drop_files(ids)

    # ── the trash (SPEC §74) ─────────────────────────────────────────────────
    def trash_conversation(self, cid: str, by: str, now: Optional[float] = None) -> Optional[float]:
        """Into the trash; its deletion time, or None when it was not live. The
        end-of-conversation memory still pending for it is dropped (a trashed
        chat never feeds the memory), and so is its turn status."""
        now = now or time.time()
        if not self.changed("UPDATE conversations SET deleted_at=?, deleted_by=? "
                            "WHERE id=? AND deleted_at IS NULL", (now, by or None, cid)):
            return None
        self.execute("DELETE FROM memory_episodes WHERE conversation_id=? "
                     "AND status IN ('open', 'pending')", (cid,))
        self.execute("DELETE FROM turn_runs WHERE conversation_id=?", (cid,))
        return now

    def restore_conversation(self, cid: str) -> bool:
        return bool(self.changed("UPDATE conversations SET deleted_at=NULL, deleted_by=NULL "
                                 "WHERE id=? AND deleted_at IS NOT NULL", (cid,)))

    def purge_conversation(self, cid: str) -> bool:
        """Delete forever one that is in the trash (never a live one)."""
        ids = self.conversation_attachment_ids(cid)
        n = self.changed("DELETE FROM conversations WHERE id=? AND deleted_at IS NOT NULL", (cid,))
        if n:
            self.execute("DELETE FROM turn_runs WHERE conversation_id=?", (cid,))
            _drop_files(ids)
        return bool(n)

    def trashed_conversation(self, cid: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM conversations WHERE id=? AND deleted_at IS NOT NULL", (cid,))

    def list_trash(self, owner: Any, viewer: Optional[str] = None,
                   vis: Optional[Dict[str, Any]] = None, limit: int = 500) -> List[Dict[str, Any]]:
        """Trashed conversations of `owner` (one user or several), newest
        deletion first, with the space clause of the listings (`vis_sql`). The
        service filters who may restore each one."""
        owners, extra = _owners(owner), _extra(owner)
        if not owners:
            return []
        viewer = viewer or owners[0]
        ow, oa = _owner_clause(owners, extra)
        where = [ow, "(c.owner=? OR c.category <> 'secretary')", "c.deleted_at IS NOT NULL"]
        args: List[Any] = [*oa, viewer]
        vw, va = vis_sql(vis)
        if vw:
            where.append(vw)
            args.extend(va)
        return self.execute(f"SELECT c.* FROM conversations c WHERE {' AND '.join(where)} "
                            "ORDER BY c.deleted_at DESC, c.id DESC LIMIT ?", (*args, int(limit)))

    def purge_trash(self, cutoff: float) -> List[str]:
        """The daily purge: conversations trashed before `cutoff`; their ids."""
        ids = [r["id"] for r in self.execute(
            "SELECT id FROM conversations WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))]
        return [cid for cid in ids if self.purge_conversation(cid)]

    # Pinned/archived as seen by the viewer: the row's own flags for the
    # owner, the per-member state for a member of a shared owner.
    _EFF = ("CASE WHEN c.owner=? THEN c.{f} ELSE COALESCE(s.{f}, 0) END")

    def list_conversations(self, owner: Any, project_id: Optional[str] = None,
                           no_project: bool = False, pinned: Optional[bool] = None,
                           archived: Optional[bool] = False, channel: Optional[str] = None,
                           before: Optional[float] = None, limit: int = 50,
                           ids: Optional[Iterable[str]] = None, viewer: Optional[str] = None,
                           categories: Optional[Sequence[str]] = None,
                           vis: Optional[Dict[str, Any]] = None,
                           agents: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        """Conversations of `owner` (one user or several: the viewer and the
        shared accounts it belongs to). `pinned`/`archived` are the VIEWER's:
        per-member state for conversations it does not own. Secretary
        conversations are only ever listed for their owner. `vis`: the space
        clause (`vis_sql`)."""
        owners, extra = _owners(owner), _extra(owner)
        if not owners:
            return []
        viewer = viewer or owners[0]
        eff_p, eff_a = self._EFF.format(f="pinned"), self._EFF.format(f="archived")
        ow, oa = _owner_clause(owners, extra)
        where = [ow, "(c.owner=? OR c.category <> 'secretary')", "c.deleted_at IS NULL"]
        args: List[Any] = [*oa, viewer]
        vw, va = vis_sql(vis)
        if vw:
            where.append(vw)
            args.extend(va)
        if project_id:
            where.append("c.project_id=?")
            args.append(project_id)
        elif no_project:
            where.append("c.project_id IS NULL")
        if pinned is not None:
            where.append(f"{eff_p}=?")
            args += [viewer, 1 if pinned else 0]
        if archived is not None:
            where.append(f"{eff_a}=?")
            args += [viewer, 1 if archived else 0]
        if channel:
            where.append("c.channel=?")
            args.append(channel)
        if categories:
            cats = [c for c in categories if c != VOICE]
            clause = f"c.category IN ({','.join('?' * len(cats))})" if cats else ""
            if VOICE in categories:
                # SPEC §78.4: «Voce» = the assistant's quick requests and every chat
                # with a spoken turn (whatever channel it started on)
                voice = "c.category='assistant' OR (CASE WHEN json_valid(c.meta) THEN json_extract(c.meta, '$.voice') END) = 1"
                clause = f"({clause} OR {voice})" if clause else f"({voice})"
            where.append(clause)
            args.extend(cats)
        if agents:
            # SPEC §432: the agent a chat is bound to (`meta.agent_id`); `none` = the assistant itself
            ag = "(CASE WHEN json_valid(c.meta) THEN json_extract(c.meta, '$.agent_id') END)"
            named = [a for a in agents if a != "none"]
            parts = []
            if named:
                parts.append(f"{ag} IN ({','.join('?' * len(named))})")
                args.extend(named)
            if "none" in agents:
                parts.append(f"({ag} IS NULL OR {ag} = '')")
            where.append("(" + " OR ".join(parts) + ")")
        if before is not None:
            where.append("c.updated_at < ?")
            args.append(before)
        if ids is not None:
            ids = list(ids)
            if not ids:
                return []
            where.append(f"c.id IN ({','.join('?' * len(ids))})")
            args.extend(ids)
        rows = self.execute(
            f"SELECT c.*, {eff_p} AS eff_pinned, {eff_a} AS eff_archived FROM conversations c "
            "LEFT JOIN conversation_user_state s ON s.conversation_id=c.id AND s.user_id=? "
            f"WHERE {' AND '.join(where)} ORDER BY c.updated_at DESC, c.id DESC LIMIT ?",
            (viewer, viewer, viewer, *args, limit))
        for r in rows:
            r["pinned"], r["archived"] = r.pop("eff_pinned"), r.pop("eff_archived")
        return rows

    def unanswered_asks(self, owner: Any, newer_than: float, older_than: float,
                        limit: int = 30) -> List[Dict[str, Any]]:
        """SPEC §431: the question cards nobody answered. ONE indexed read (conversations by owner and
        `updated_at`, then the leaf message by primary key): the conversations whose current branch
        ENDS on an assistant message carrying `meta.ask`, asked between `newer_than` and `older_than`.
        Newest-asked first. Returns `{conversation_id, title, message_id, asked_at, ask}`."""
        owners = _owners(owner)
        if not owners:
            return []
        rows = self.execute(
            "SELECT c.id AS cid, c.title AS title, m.id AS mid, m.created_at AS asked_at, m.meta AS meta "
            f"FROM conversations c JOIN messages m ON m.id=c.current_leaf_id "
            f"WHERE c.owner IN ({','.join('?' * len(owners))}) AND c.deleted_at IS NULL "
            "AND c.updated_at>=? AND m.role='assistant' AND m.created_at>=? AND m.created_at<=? "
            "AND json_valid(m.meta) AND json_extract(m.meta, '$.ask') IS NOT NULL "
            "ORDER BY m.created_at DESC LIMIT ?",
            (*owners, newer_than, newer_than, older_than, limit))
        return [{"conversation_id": r["cid"], "title": r["title"] or "", "message_id": r["mid"],
                 "asked_at": r["asked_at"], "ask": (r["meta"] or {}).get("ask") if isinstance(r["meta"], dict)
                 else None} for r in rows]

    def category_counts(self, owner: Any, viewer: Optional[str] = None,
                        archived: Optional[bool] = False,
                        vis: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
        """{category: {count, last_updated_at}} for the UI tabs (same
        visibility rules as `list_conversations`)."""
        owners, extra = _owners(owner), _extra(owner)
        out: Dict[str, Dict[str, Any]] = {c: {"count": 0, "last_updated_at": None} for c in CATEGORIES}
        if not owners:
            return out
        viewer = viewer or owners[0]
        ow, oa = _owner_clause(owners, extra)
        where = [ow, "(c.owner=? OR c.category <> 'secretary')", "c.deleted_at IS NULL"]
        args: List[Any] = [*oa, viewer]
        vw, va = vis_sql(vis)
        if vw:
            where.append(vw)
            args.extend(va)
        if archived is not None:
            where.append(f"{self._EFF.format(f='archived')}=?")
            args += [viewer, 1 if archived else 0]
        for r in self.execute(
                "SELECT c.category AS category, COUNT(*) AS n, MAX(c.updated_at) AS last "
                "FROM conversations c LEFT JOIN conversation_user_state s "
                "ON s.conversation_id=c.id AND s.user_id=? "
                f"WHERE {' AND '.join(where)} GROUP BY c.category", (viewer, *args)):
            out[r["category"]] = {"count": int(r["n"]), "last_updated_at": r["last"]}
        return out

    # ── per-member state of shared conversations ─────────────────────────────
    def get_user_state(self, cid: str, user_id: str) -> Dict[str, int]:
        r = self.one("SELECT pinned, archived FROM conversation_user_state "
                     "WHERE conversation_id=? AND user_id=?", (cid, user_id))
        return {"pinned": int((r or {}).get("pinned") or 0),
                "archived": int((r or {}).get("archived") or 0)}

    def set_user_state(self, cid: str, user_id: str, fields: Dict[str, Any]) -> None:
        cur = self.get_user_state(cid, user_id)
        cur.update({k: 1 if v else 0 for k, v in fields.items() if k in ("pinned", "archived")})
        self.execute("INSERT INTO conversation_user_state (conversation_id, user_id, pinned, archived, "
                     "updated_at) VALUES (?,?,?,?,?) ON CONFLICT(conversation_id, user_id) DO UPDATE "
                     "SET pinned=excluded.pinned, archived=excluded.archived, "
                     "updated_at=excluded.updated_at",
                     (cid, user_id, cur["pinned"], cur["archived"], time.time()))

    # ── seen cursor (SPEC §16.10) ──────────────────────────────────────────────
    def mark_seen(self, cid: str, user_id: str, ts: float) -> float:
        """Move the person's seen cursor of `cid` forward to `ts`; never back. Returns the stored value."""
        self.execute("INSERT INTO conversation_seen (conversation_id, user_id, seen_at) VALUES (?,?,?) "
                     "ON CONFLICT(conversation_id, user_id) DO UPDATE SET seen_at=excluded.seen_at "
                     "WHERE excluded.seen_at > conversation_seen.seen_at", (cid, user_id, ts))
        return self.get_seen(cid, user_id) or ts

    def get_seen(self, cid: str, user_id: str) -> Optional[float]:
        r = self.one("SELECT seen_at FROM conversation_seen WHERE conversation_id=? AND user_id=?",
                     (cid, user_id))
        return float(r["seen_at"]) if r else None

    def seen_map(self, user_id: str, cids: Sequence[str]) -> Dict[str, float]:
        out: Dict[str, float] = {}
        cids = list(cids)
        for i in range(0, len(cids), 400):
            chunk = cids[i:i + 400]
            for r in self.execute("SELECT conversation_id, seen_at FROM conversation_seen WHERE user_id=? "
                                  f"AND conversation_id IN ({','.join('?' * len(chunk))})", (user_id, *chunk)):
                out[r["conversation_id"]] = float(r["seen_at"])
        return out

    # ── promote (move a slice of messages into a new conversation) ───────────
    def move_messages(self, src: str, dst: str, mids: Sequence[str], new_root: str,
                      reattach_to: Optional[str], dst_leaf: str) -> None:
        """Move `mids` from `src` to `dst` in one transaction. `new_root`
        becomes a root in `dst`; children left in `src` whose parent moved
        are re-attached to `reattach_to`. Counters, previews and the current
        leaves of both conversations are recomputed."""
        mids = list(mids)
        moved = set(mids)

        def unit(c: sqlite3.Connection) -> None:
            ph = ",".join("?" * len(mids))
            c.execute(f"UPDATE messages SET conversation_id=? WHERE conversation_id=? AND id IN ({ph})",
                      (dst, src, *mids))
            c.execute(f"UPDATE attachments SET conversation_id=? WHERE message_id IN ({ph})",
                      (dst, *mids))
            c.execute("UPDATE messages SET parent_id=NULL WHERE id=?", (new_root,))
            c.execute(f"UPDATE messages SET parent_id=? WHERE conversation_id=? AND parent_id IN ({ph})",
                      (reattach_to, src, *mids))
            for cid in (src, dst):
                row = c.execute("SELECT COUNT(*), MAX(seq) FROM messages WHERE conversation_id=?",
                                (cid,)).fetchone()
                last = c.execute("SELECT content FROM messages WHERE conversation_id=? AND "
                                 "content <> '' ORDER BY seq DESC LIMIT 1", (cid,)).fetchone()
                c.execute("UPDATE conversations SET message_count=?, next_seq=MAX(next_seq, ?), "
                          "preview=?, updated_at=? WHERE id=?",
                          (int(row[0]), int(row[1] or 0) + 1, (last[0] if last else "")[:200],
                           time.time(), cid))
            c.execute("UPDATE conversations SET current_leaf_id=? WHERE id=?", (dst_leaf, dst))
            cur = c.execute("SELECT current_leaf_id FROM conversations WHERE id=?", (src,)).fetchone()
            if cur and cur[0] in moved:
                leaf = reattach_to
                if leaf is None:
                    r = c.execute("SELECT id FROM messages WHERE conversation_id=? ORDER BY seq DESC "
                                  "LIMIT 1", (src,)).fetchone()
                    leaf = r[0] if r else None
                c.execute("UPDATE conversations SET current_leaf_id=? WHERE id=?", (leaf, src))

        self.run(unit)

    def search(self, owner: Any, fts_query: str, like: str, limit: int = 200) -> List[Dict[str, Any]]:
        """Conversations of `owner` (one user or several) matching the query
        in message text (FTS5) or title (LIKE). Per conversation: the
        best-scoring message and its snippet, with matches wrapped in
        \\x01…\\x02. Visibility rules are applied by the caller."""
        hits: Dict[str, Dict[str, Any]] = {}
        owners, extra = _owners(owner), _extra(owner)
        if not owners:
            return []
        ow, oa = _owner_clause(owners, extra)
        ow2, _ = _owner_clause(owners, extra, a="conversations")
        if fts_query:
            rows = self.execute(
                "SELECT m.conversation_id AS cid, m.id AS mid, "
                "snippet(messages_fts, 0, char(1), char(2), '…', 16) AS snip, "
                "bm25(messages_fts) AS score "
                "FROM messages_fts JOIN messages m ON m.pk = messages_fts.rowid "
                "JOIN conversations c ON c.id = m.conversation_id "
                f"WHERE messages_fts MATCH ? AND {ow} AND c.deleted_at IS NULL "
                "ORDER BY score LIMIT ?",
                (fts_query, *oa, limit * 5))
            for r in rows:
                if r["cid"] not in hits:
                    hits[r["cid"]] = {"conversation_id": r["cid"], "message_id": r["mid"],
                                      "snippet": r["snip"], "score": r["score"]}
        if like:
            for r in self.execute(f"SELECT id FROM conversations WHERE {ow2} AND title LIKE ? "
                                  "ESCAPE '\\' AND deleted_at IS NULL LIMIT ?", (*oa, like, limit)):
                h = hits.setdefault(r["id"], {"conversation_id": r["id"], "message_id": None,
                                              "snippet": None, "score": 0.0})
                h["title_match"] = True
                h["score"] = min(h["score"], -1000.0)        # title match ranks first
        return sorted(hits.values(), key=lambda h: h["score"])[:limit]

    # ── messages ─────────────────────────────────────────────────────────────
    def add_message(self, cid: str, role: str, content: str, parent_id: Optional[str],
                    channel: Optional[str] = None, model: Optional[str] = None,
                    sender: Optional[Dict[str, Any]] = None, meta: Optional[Dict[str, Any]] = None,
                    created_at: Optional[float] = None, mid: Optional[str] = None,
                    make_leaf: bool = True, preview: bool = True) -> Dict[str, Any]:
        """Append a message with the conversation's next `seq`, all in one
        transaction (seq, counters, current leaf)."""
        mid = mid or new_id()
        now = created_at or time.time()

        def unit(c: sqlite3.Connection) -> None:
            row = c.execute("SELECT next_seq FROM conversations WHERE id=?", (cid,)).fetchone()
            if row is None:
                raise KeyError(cid)
            seq = int(row[0])
            c.execute("INSERT INTO messages (id, conversation_id, seq, parent_id, role, content, "
                      "channel, model, sender, meta, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (mid, cid, seq, parent_id, role, content, channel, model, _enc(sender),
                       _enc(meta or {}), now))
            sets = ["next_seq=?", "message_count=message_count+1", "updated_at=?"]
            args: List[Any] = [seq + 1, now]
            if make_leaf:
                sets.append("current_leaf_id=?")
                args.append(mid)
            if preview and content:
                sets.append("preview=?")
                args.append(content[:200])
            c.execute(f"UPDATE conversations SET {', '.join(sets)} WHERE id=?", (*args, cid))

        self.run(unit)
        return self.get_message(mid)  # type: ignore[return-value]

    def get_message(self, mid: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM messages WHERE id=?", (mid,))

    def update_message_meta(self, mid: str, patch: Dict[str, Any]) -> bool:
        """Merge `patch` into a message's `meta` (content untouched)."""
        m = self.get_message(mid)
        if m is None:
            return False
        meta = dict(m.get("meta") or {})
        meta.update(patch)
        return self.changed("UPDATE messages SET meta=? WHERE id=?", (_enc(meta), mid)) > 0

    def find_user_message_by_turn(self, cid: str, turn_id: str) -> Optional[Dict[str, Any]]:
        """2026-10-25 (A3): find the user message in this conversation whose
        meta.turn_id matches, to deduplicate retransmissions. Scans the last
        50 messages for efficiency."""
        if not turn_id:
            return None
        rows = self.execute("SELECT * FROM messages WHERE conversation_id=? AND role='user' "
                           "ORDER BY seq DESC LIMIT 50", (cid,))
        for r in rows:
            meta = r.get("meta") or {}
            if isinstance(meta, str):
                try:
                    import json
                    meta = json.loads(meta)
                except (ValueError, TypeError):
                    continue
            if meta.get("turn_id") == turn_id:
                return r
        return None

    def branch(self, cid: str, leaf_id: Optional[str]) -> List[Dict[str, Any]]:
        """The branch from the root to `leaf_id` (inclusive), in order."""
        if not leaf_id:
            return []
        return self.execute(
            "WITH RECURSIVE up(id, parent_id, depth) AS ("
            " SELECT id, parent_id, 0 FROM messages WHERE id=? AND conversation_id=?"
            " UNION ALL SELECT m.id, m.parent_id, up.depth+1 FROM messages m JOIN up"
            " ON m.id = up.parent_id WHERE m.conversation_id=? AND up.depth < 100000)"
            " SELECT m.* FROM messages m JOIN up ON m.id = up.id ORDER BY m.seq",
            (leaf_id, cid, cid))

    def children(self, cid: str) -> Dict[Optional[str], List[str]]:
        """parent_id -> children in seq order (siblings = regenerations/edits)."""
        out: Dict[Optional[str], List[str]] = {}
        for r in self.execute("SELECT id, parent_id FROM messages WHERE conversation_id=? "
                              "ORDER BY seq", (cid,)):
            out.setdefault(r["parent_id"], []).append(r["id"])
        return out

    def messages_in_range(self, cid: str, from_seq: int, to_seq: Optional[int]) -> List[Dict[str, Any]]:
        if to_seq is None:
            return self.execute("SELECT * FROM messages WHERE conversation_id=? AND seq>=? "
                                "ORDER BY seq", (cid, from_seq))
        return self.execute("SELECT * FROM messages WHERE conversation_id=? AND seq BETWEEN ? AND ? "
                            "ORDER BY seq", (cid, from_seq, to_seq))

    def all_messages(self, cid: str) -> List[Dict[str, Any]]:
        return self.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY seq", (cid,))

    def max_seq(self, cid: str) -> int:
        r = self.one("SELECT MAX(seq) AS s FROM messages WHERE conversation_id=?", (cid,))
        return int((r or {}).get("s") or 0)

    # ── attachments (metadata only) ────────────────────────────────────────────
    def add_attachments(self, mid: str, cid: str, items: List[Dict[str, Any]],
                        trusted: bool = False) -> None:
        """`att_id` (32 hex, from `attachment_files.new_id`) is kept as the row id when
        the bytes were stored under it; `stored`/`width`/`height`/`thumb` describe that copy.
        Only `trusted` callers (the turn recorder) may set them: an import or any
        client-supplied list can never claim a stored copy."""
        now = time.time()
        for a in items:
            if not trusted:
                a = {k: v for k, v in a.items() if k not in ("att_id", "stored", "width", "height", "thumb")}
            aid = str(a.get("att_id") or "")
            if not re.fullmatch(r"[0-9a-f]{32}", aid):
                aid = new_id()
            self.execute("INSERT OR IGNORE INTO attachments (id, message_id, conversation_id, name, mime, "
                         "size, kind, created_at, stored, width, height, thumb) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (aid, mid, cid, str(a.get("name") or "")[:255],
                          str(a.get("mime") or "")[:128], a.get("size"),
                          str(a.get("kind") or "other")[:32], now,
                          1 if a.get("stored") else 0, a.get("width"), a.get("height"),
                          1 if a.get("thumb") else 0))

    def attachments_for(self, mids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        out: Dict[str, List[Dict[str, Any]]] = {}
        if not mids:
            return out
        for i in range(0, len(mids), 500):
            part = mids[i:i + 500]
            for r in self.execute("SELECT * FROM attachments WHERE message_id IN "
                                  f"({','.join('?' * len(part))}) ORDER BY created_at", part):
                out.setdefault(r["message_id"], []).append(attachment_public(r))
        return out

    def attachment(self, aid: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM attachments WHERE id=?", (aid,))

    def conversation_attachments(self, cid: str) -> List[Dict[str, Any]]:
        """Stored attachments of ONE conversation, oldest first (SPEC §868, `attachment_view`)."""
        return list(self.execute(
            "SELECT id, message_id, name, mime, size, kind, width, height, created_at FROM attachments "
            "WHERE conversation_id=? AND stored=1 ORDER BY created_at, rowid", (cid,)))

    def attachment_ids(self) -> List[str]:
        return [r["id"] for r in self.execute("SELECT id FROM attachments WHERE stored=1")]

    def conversation_attachment_ids(self, cid: str) -> List[str]:
        return [r["id"] for r in self.execute(
            "SELECT id FROM attachments WHERE conversation_id=? AND stored=1", (cid,))]

    # ── per-user settings ──────────────────────────────────────────────
    def get_settings(self, owner: str) -> Dict[str, Any]:
        out = {}
        for r in self.execute("SELECT key, value FROM settings WHERE owner=?", (owner,)):
            try:
                out[r["key"]] = json.loads(r["value"])
            except ValueError:
                pass
        return out

    def set_setting(self, owner: str, key: str, value: Any) -> None:
        if value is None:
            self.execute("DELETE FROM settings WHERE owner=? AND key=?", (owner, key))
            return
        self.execute("INSERT INTO settings (owner, key, value) VALUES (?,?,?) "
                     "ON CONFLICT(owner, key) DO UPDATE SET value=excluded.value",
                     (owner, key, json.dumps(value)))

    # ── condensed context (SPEC §34) ─────────────────────────────────────────

    def get_context(self, cid: str) -> Optional[Dict[str, Any]]:
        r = self.one("SELECT * FROM conversation_context WHERE conversation_id=?", (cid,))
        if r is not None:
            try:
                r["usage"] = json.loads(r["usage"]) if r.get("usage") else None
            except ValueError:
                r["usage"] = None
        return r

    def set_context_summary(self, cid: str, summary: str, upto_id: Optional[str]) -> None:
        now = time.time()
        self.execute("INSERT INTO conversation_context (conversation_id, summary, upto_id, "
                     "condensations, condensed_at, updated_at) VALUES (?,?,?,1,?,?) "
                     "ON CONFLICT(conversation_id) DO UPDATE SET summary=excluded.summary, "
                     "upto_id=excluded.upto_id, condensations=conversation_context.condensations+1, "
                     "condensed_at=excluded.condensed_at, updated_at=excluded.updated_at",
                     (cid, summary, upto_id, now, now))

    def set_context_backoff(self, cid: str, failures: int, retry_at: Optional[float]) -> None:
        self.execute("INSERT INTO conversation_context (conversation_id, condense_failures, "
                     "condense_retry_at, updated_at) VALUES (?,?,?,?) "
                     "ON CONFLICT(conversation_id) DO UPDATE SET "
                     "condense_failures=excluded.condense_failures, "
                     "condense_retry_at=excluded.condense_retry_at, updated_at=excluded.updated_at",
                     (cid, int(failures), retry_at, time.time()))

    # ── blocks of the summary (SPEC §851) ────────────────────────────────────

    def get_blocks(self, cid: str) -> List[Dict[str, Any]]:
        return self.execute("SELECT * FROM conversation_blocks WHERE conversation_id=? "
                            "ORDER BY created_at, block_id", (cid,))

    def put_block(self, cid: str, block_id: str, level: int, first_id: Optional[str],
                  last_id: Optional[str]) -> None:
        self.execute("INSERT INTO conversation_blocks (conversation_id, block_id, level, first_id, "
                     "last_id, created_at) VALUES (?,?,?,?,?,?) "
                     "ON CONFLICT(conversation_id, block_id) DO UPDATE SET level=excluded.level, "
                     "first_id=excluded.first_id, last_id=excluded.last_id, merged_into=NULL",
                     (cid, block_id, int(level), first_id, last_id, time.time()))

    def mark_merged(self, cid: str, children: Sequence[str], into: str) -> None:
        for b in children:
            if b != into:
                self.execute("UPDATE conversation_blocks SET merged_into=? WHERE conversation_id=? "
                             "AND block_id=?", (into, cid, b))

    def set_context_usage(self, cid: str, usage: Dict[str, Any]) -> None:
        self.execute("INSERT INTO conversation_context (conversation_id, usage, updated_at) "
                     "VALUES (?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET "
                     "usage=excluded.usage, updated_at=excluded.updated_at",
                     (cid, _enc(usage), time.time()))

    # ── turn lifecycle (SPEC §16.8) ──────────────────────────────────────────

    def set_turn_status(self, cid: str, user_id: str, turn_id: str, status: str,
                        error: Optional[str] = None) -> None:
        now = time.time()
        # 2026-10-25 (A4): a research-mode turn should not overwrite an error or
        # streaming status from a non-research turn
        where_clause = ""
        if turn_id.startswith("research-"):
            where_clause = " AND (turn_runs.status NOT IN ('error', 'streaming') OR turn_runs.turn_id LIKE 'research-%')"
        self.execute("INSERT INTO turn_runs (conversation_id, user_id, turn_id, status, error, "
                     "started_at, updated_at) VALUES (?,?,?,?,?,?,?) "
                     "ON CONFLICT(conversation_id) DO UPDATE SET user_id=excluded.user_id, "
                     "status=excluded.status, error=excluded.error, updated_at=excluded.updated_at, "
                     "started_at=CASE WHEN turn_runs.turn_id=excluded.turn_id "
                     "THEN turn_runs.started_at ELSE excluded.started_at END, "
                     "turn_id=excluded.turn_id "
                     f"WHERE 1=1{where_clause}",
                     (cid, user_id, turn_id, status, error, now, now))

    def get_turn_status(self, cid: str) -> Optional[Dict[str, Any]]:
        return self.one("SELECT * FROM turn_runs WHERE conversation_id=?", (cid,))

    def owners_with_conversations(self) -> List[str]:
        return [r["owner"] for r in self.execute("SELECT DISTINCT owner FROM conversations")]

    def purge_owner(self, owner: str, cutoff: float) -> int:
        """Delete NON-pinned conversations not updated since `cutoff` (a pin
        by any member of a shared owner also keeps it)."""
        return self.changed("DELETE FROM conversations WHERE owner=? AND pinned=0 AND updated_at < ? "
                            "AND NOT EXISTS (SELECT 1 FROM conversation_user_state s WHERE "
                            "s.conversation_id=conversations.id AND s.pinned=1)", (owner, cutoff))


def _drop_files(ids: List[str]) -> None:
    if ids:
        try:
            from .. import attachment_files
            attachment_files.delete(ids)
        except Exception:  # noqa: BLE001 — the orphan sweep catches what is left
            pass


_STORES: Dict[str, HistoryStore] = {}
_STORES_LOCK = threading.Lock()


def open_store(url: str) -> HistoryStore:
    """`/path/file.sqlite` or `sqlite:///path` -> SqliteStore.
    `postgres://…` is planned but not implemented yet."""
    if url.startswith(("postgres://", "postgresql://")):
        raise NotImplementedError("CHAT_HISTORY_STORE: Postgres is not implemented yet")
    path = url[len("sqlite://"):] if url.startswith("sqlite://") else url
    if path.startswith("//"):
        path = path[1:]
    st = _STORES.get(path)
    if st is None:
        with _STORES_LOCK:
            st = _STORES.get(path)
            if st is None:
                st = _STORES[path] = SqliteStore(path)
    return st


def flush_all(timeout: Optional[float] = None) -> bool:
    """Every queued history write written (before reading the files raw)."""
    return all([st.flush(timeout) for st in list(_STORES.values()) if isinstance(st, SqliteStore)])


def close_all(timeout: Optional[float] = None) -> Dict[str, Any]:
    """Shutdown: flush, checkpoint and close every history store. Returns
    what was left (`unwritten` > 0 only when the timeout ran out)."""
    left = 0
    t_end = None if timeout is None else time.monotonic() + max(0.0, timeout)
    for st in list(_STORES.values()):
        if isinstance(st, SqliteStore):
            rest = None if t_end is None else max(0.0, t_end - time.monotonic())
            if not st.close(rest):
                left += st._db.pending()
    if left:
        log.warning("history: %d writes not written at shutdown", left)
    return {"unwritten": left}


atexit.register(close_all, 5.0)
