# SPDX-License-Identifier: MPL-2.0
"""Shared task lists for a household (SPEC §36.9).

A shared list is a Nextcloud calendar shared with other people of the same
install (native `oc:share`, read or write). Everything here works for any
household: people come from the user registry and from THEIR connectors,
never from names in code.

- **Members**: the owner + the people the owner's calendar is shared with,
  mapped back to Second Brain users through their own CalDAV connectors
  (same server). Only humans of this install; a Nextcloud account that is
  nobody here shows up without `user_id` and never receives anything.
- **Household lists** (`create_household_list`): one step to create a list in
  the owner's store and share it write-enabled with chosen members. A member
  who has not linked Nextcloud yet gets a **pending share**, applied by
  `apply_pending()` (worker every minute, and at once when that person opens
  ERI Task) as soon as their connector exists.
- **Notifications** (opt-in per list and per person, `prefs`): when somebody
  adds / completes / assigns a task through ERI (app or assistant), the OTHER
  members who opted in get a push on their OWN devices only — the route is
  `checkins.own_route(..., pref="push")`, the same rule as the check-ins
  (a person of the registry, their own app registrations; never a group,
  the shared account, an agent). Batched: at most one notification per list
  per person every `TASKS_NOTIFY_BATCH_S` (300 s); what happens meanwhile is
  sent together when the window ends (`sweep()`). Sent to ERI Task's own push
  registration (`app="tasks"`), falling back to Second Brain when ERI Task is
  not installed / registered; the tap opens the list (or the task) in ERI Task.
- **Changes made outside ERI** (Nextcloud web, Tasks.org, Apple Reminders):
  found, attributed and notified by `external.py` (§36.9.1), polled by the
  same worker.

Store: `TASKS_SHARED_STORE` (default `/data/tasks_shared.sqlite`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from brain_core import sqlite_migrate as _sqlite_migrate
from .. import brain, workers
from .. import notify as notify_mod
from ..auth import Principal
from ..errors import ApiError
from . import resolve
from .backend import can_share
from .model import Task, TaskList

log = logging.getLogger("brain-assist.tasks.shared")

MEMBERS_TTL_S = 300.0
LISTS_TTL_S = 60.0
NOTIFY_KINDS = ("added", "completed", "assigned", "deleted")
# who did it when the watcher cannot tell (§36.9.1): «da un'altra app»
OTHER_APP = ""

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS task_pending_shares (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, list_key TEXT NOT NULL, owner_list_id TEXT NOT NULL,
  list_name TEXT NOT NULL, target TEXT NOT NULL, write INTEGER NOT NULL, created REAL NOT NULL,
  created_by TEXT NOT NULL, applied REAL, error TEXT)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS task_pending_one ON task_pending_shares (list_key, target)",
    """CREATE TABLE IF NOT EXISTS task_notify_prefs (
  user_id TEXT NOT NULL, list_key TEXT NOT NULL, enabled INTEGER NOT NULL, updated REAL NOT NULL,
  PRIMARY KEY (user_id, list_key))""",
    """CREATE TABLE IF NOT EXISTS task_notify_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, list_key TEXT NOT NULL, list_name TEXT NOT NULL,
  recipient TEXT NOT NULL, actor TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
  assignee TEXT, at REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS task_notify_sent (
  recipient TEXT NOT NULL, list_key TEXT NOT NULL, last_at REAL NOT NULL, ok INTEGER NOT NULL,
  channel TEXT, PRIMARY KEY (recipient, list_key))""",
    # §36.9.1 — changes made outside ERI (external.py)
    """CREATE TABLE IF NOT EXISTS task_ext_state (
  list_key TEXT PRIMARY KEY, viewer TEXT NOT NULL, list_id TEXT NOT NULL, token TEXT, ctag TEXT,
  polled REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS task_ext_objects (
  list_key TEXT NOT NULL, name TEXT NOT NULL, uid TEXT, etag TEXT NOT NULL, title TEXT,
  done INTEGER NOT NULL, PRIMARY KEY (list_key, name))""",
    """CREATE TABLE IF NOT EXISTS task_eri_writes (
  name TEXT NOT NULL, etag TEXT NOT NULL, at REAL NOT NULL, done INTEGER, PRIMARY KEY (name, etag))""",
    """CREATE TABLE IF NOT EXISTS task_ext_attrib (
  list_key TEXT NOT NULL, uid TEXT NOT NULL, created_by TEXT, created_ext INTEGER NOT NULL DEFAULT 0,
  completed_by TEXT, completed_ext INTEGER NOT NULL DEFAULT 0, changed_by TEXT,
  changed_ext INTEGER NOT NULL DEFAULT 0, at REAL NOT NULL, PRIMARY KEY (list_key, uid))""",
    """CREATE TABLE IF NOT EXISTS task_ext_version (list_key TEXT PRIMARY KEY, v INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS task_ext_cursor (
  viewer TEXT PRIMARY KEY, last_id INTEGER, available INTEGER NOT NULL, checked REAL NOT NULL)""",
]
# columns added after the first release (ALTER is a no-op when present)
_COLUMNS = [("task_notify_events", "uid", "TEXT")]
_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql=";\n".join(_SCHEMA)),
    _sqlite_migrate.Migration(2, "notify_uid", fn=lambda c: [
        _sqlite_migrate.add_column(c, t, col, typ) for t, col, typ in _COLUMNS]),
]
_EXPECT = {"task_pending_shares": ("id", "owner", "list_key", "target"),
           "task_notify_prefs": ("user_id", "list_key", "enabled"),
           "task_notify_events": ("id", "list_key", "recipient", "kind", "uid"),
           "task_notify_sent": ("recipient", "list_key", "last_at"),
           "task_ext_state": ("list_key", "viewer", "list_id"), "task_ext_objects": ("list_key", "name", "etag"),
           "task_eri_writes": ("name", "etag", "at"), "task_ext_attrib": ("list_key", "uid"),
           "task_ext_version": ("list_key", "v"), "task_ext_cursor": ("viewer", "available")}
EXT_TABLES = ("task_ext_state", "task_ext_objects", "task_eri_writes", "task_ext_attrib",
              "task_ext_version", "task_ext_cursor")
_LOCK = threading.Lock()


def path() -> str:
    return os.getenv("TASKS_SHARED_STORE", "/data/tasks_shared.sqlite")


def batch_s() -> float:
    try:
        return max(0.0, float(os.getenv("TASKS_NOTIFY_BATCH_S", "300")))
    except ValueError:
        return 300.0


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)
    return c


def _rows(sql: str, args: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _db()
        try:
            return [dict(r) for r in c.execute(sql, tuple(args)).fetchall()]
        finally:
            c.close()


# ── caches ──────────────────────────────────────────────────────────────────

_MEMBERS: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_LISTS: Dict[str, Tuple[float, List[TaskList]]] = {}


def reset_cache() -> None:
    _MEMBERS.clear()
    _LISTS.clear()


def forget(key: Optional[str] = None, user_id: Optional[str] = None) -> None:
    if key:
        _MEMBERS.pop(key, None)
    if user_id:
        _LISTS.pop(user_id, None)
    if not key and not user_id:
        reset_cache()


# ── people ──────────────────────────────────────────────────────────────────

async def humans() -> Dict[str, Dict[str, Any]]:
    """Humans of the registry (never the shared account, agents, services)."""
    reg = await brain.registry()
    shared_scope = (os.getenv("BRAIN_SHARED_SCOPE") or "family").strip().lower()
    return {uid: u for uid, u in (reg.get("users") or {}).items()
            if (u.get("kind") or "human") == "human" and uid not in (shared_scope, "secretary")}


async def display_name(user_id: Optional[str]) -> str:
    if not user_id:
        return ""
    u = (await humans()).get(user_id) or {}
    return u.get("display_name") or user_id.capitalize()


async def is_admin(p: Principal) -> bool:
    """authz (SPEC §39.5): a person administrator, or a service token (the
    lists of a household are managed by integrations too)."""
    from .. import authz
    return await authz.can_administer(p)


async def caldav_account(user_id: str) -> Optional[Tuple[str, str]]:
    """(server origin, account) of a person's CalDAV task store, or None."""
    try:
        r = await resolve.resolve(user_id)
    except ApiError:
        return None
    b = r.backend
    if b is None or not can_share(b):
        return None
    return getattr(b, "origin", ""), getattr(b, "user", "")


async def principal_map(origin: str) -> Dict[str, str]:
    """task-server account → Second Brain user, for the humans on `origin`."""
    people = list(await humans())
    accts = await asyncio.gather(*(caldav_account(u) for u in people))
    return {a[1]: uid for uid, a in zip(people, accts) if a and a[0] == origin and a[1]}


def initials(name: str) -> str:
    parts = [p for p in (name or "").replace(".", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper() if len(parts[0]) > 1 else parts[0].upper()
    return (parts[0][0] + parts[-1][0]).upper()


async def match_person(text: str, among: Optional[Iterable[str]] = None) -> Optional[str]:
    """«Bob», «bob», «a Bob» → user id (only humans; `among` limits)."""
    from .service import fold
    f = fold(text).removeprefix("a ").removeprefix("con ").strip()
    if not f:
        return None
    people = await humans()
    if among is not None:
        allowed = set(among)
        people = {k: v for k, v in people.items() if k in allowed}
    exact = [uid for uid, u in people.items() if f in (fold(uid), fold(u.get("display_name") or ""))]
    if len(exact) == 1:
        return exact[0]
    first = [uid for uid, u in people.items()
             if fold(u.get("display_name") or uid).split(" ")[0] == f or fold(uid).startswith(f)]
    return first[0] if len(set(first)) == 1 else None


# ── lists and members ───────────────────────────────────────────────────────

def is_shared(tl: Optional[TaskList]) -> bool:
    return bool(tl and (tl.shared or tl.shared_out) and tl.key)


async def user_lists(ctx, fresh: bool = False) -> List[TaskList]:
    hit = _LISTS.get(ctx.user_id)
    if hit and hit[0] > time.time() and not fresh:
        return hit[1]
    ls = await ctx.backend.lists()
    _LISTS[ctx.user_id] = (time.time() + LISTS_TTL_S, ls)
    return ls


async def list_info(ctx, list_id: str) -> Optional[TaskList]:
    ls = await user_lists(ctx)
    hit = next((tl for tl in ls if tl.id == list_id), None)
    if hit is None:
        ls = await user_lists(ctx, fresh=True)
        hit = next((tl for tl in ls if tl.id == list_id), None)
    return hit


async def _owner_ctx(owner_uid: str):
    from . import service
    return await service.for_user(owner_uid)


async def members(ctx, tl: TaskList) -> List[Dict[str, Any]]:
    """`[{user_id, display_name, initials, owner, write, pending}]` of a shared
    list, owner first. Read from the OWNER's calendar (only the owner sees
    the full share list on Nextcloud); cached `MEMBERS_TTL_S`."""
    if not is_shared(tl) or not can_share(ctx.backend):
        return []
    hit = _MEMBERS.get(tl.key)       # type: ignore[arg-type]
    if hit and hit[0] > time.time():
        return hit[1]
    origin = getattr(ctx.backend, "origin", "")
    pmap = await principal_map(origin)
    owner_uid = pmap.get(tl.owner_principal or "")
    shares = []
    try:
        if tl.shared_out:
            shares = await ctx.backend.shares(tl.id)
        elif owner_uid:
            octx = await _owner_ctx(owner_uid)
            shares = await octx.backend.shares(octx.backend.list_id_for(tl.base_uri))
    except ApiError as e:
        log.warning("members of %s: %s", tl.key, e.code)
    people = await humans()

    def row(uid: Optional[str], disp: str, owner: bool, write: bool, pending: bool = False) -> Dict[str, Any]:
        name = (people.get(uid) or {}).get("display_name") if uid else None
        name = name or disp or (uid or "?")
        return {"user_id": uid, "display_name": name, "initials": initials(name), "owner": owner,
                "write": write, "pending": pending}

    out = [row(owner_uid, tl.owner or tl.owner_principal or "", True, True)]
    seen = {owner_uid}
    for s in shares:
        uid = pmap.get(s.principal)
        if uid in seen and uid is not None:
            continue
        seen.add(uid)
        out.append(row(uid, s.display or s.principal, False, s.write))
    for p in _rows("SELECT target, write FROM task_pending_shares WHERE list_key=? AND applied IS NULL",
                   (tl.key,)):
        if p["target"] not in seen:
            out.append(row(p["target"], "", False, bool(p["write"]), pending=True))
    _MEMBERS[tl.key] = (time.time() + MEMBERS_TTL_S, out)   # type: ignore[index]
    return out


def active_ids(ms: List[Dict[str, Any]]) -> List[str]:
    return [m["user_id"] for m in ms if m.get("user_id") and not m.get("pending")]


async def decorate(ctx, lists: List[TaskList]) -> List[TaskList]:
    """Fill `members` and `notify` of the shared lists (never fails a listing)."""
    shared = [tl for tl in lists if is_shared(tl)]
    if not shared:
        return lists

    from . import external

    async def one(tl: TaskList) -> None:
        try:
            tl.members = await asyncio.wait_for(members(ctx, tl), timeout=10)
        except (ApiError, asyncio.TimeoutError) as e:
            log.warning("members of %s: %s", tl.key, getattr(e, "code", type(e).__name__))
        tl.notify = notify_enabled(ctx.user_id, tl.key or "")
        # who did what outside ERI lives in a sidecar store: its version is
        # part of the ctag the apps see, so they pull the list when it changes
        external.ctag_suffix(tl)
    await asyncio.gather(*(one(tl) for tl in shared))
    _LISTS[ctx.user_id] = (time.time() + LISTS_TTL_S, lists)
    return lists


def attribute(tl: Optional[TaskList], tasks: List[Task]) -> List[Task]:
    """Merge who changed what OUTSIDE ERI (§36.9.1) into tasks of a shared list."""
    if is_shared(tl):
        from . import external
        external.apply(tl.key, tasks)            # type: ignore[union-attr]
    return tasks


async def check_assignee(ctx, list_id: str, assignee: Optional[str]) -> None:
    """An assignee is the caller, or an active member of THIS shared list."""
    if not assignee or assignee == ctx.user_id:
        return
    tl = await list_info(ctx, list_id)
    if not is_shared(tl) or assignee not in active_ids(await members(ctx, tl)):   # type: ignore[arg-type]
        raise ApiError(422, "tasks.invalid_assignee",
                       "a task can be assigned only to a member of its shared list")


# ── household lists and pending shares ─────────────────────────────────────

async def create_household_list(p: Principal, name: str, member_ids: List[str], *,
                                owner: Optional[str] = None, color: Optional[str] = None,
                                write: bool = True, notify: bool = False) -> Dict[str, Any]:
    """«Crea lista condivisa»: a list in `owner`'s store (default the caller)
    shared with `member_ids` in one step. Someone else as owner: admins only.
    Members not linked yet → pending share, applied when they link."""
    people = await humans()
    caller = p.user_id
    owner = (owner or caller).strip().lower()
    if owner != caller and not await is_admin(p):
        raise ApiError(403, "tasks.forbidden", "only an admin can create a list for somebody else")
    if owner not in people:
        raise ApiError(404, "tasks.unknown_person", "the owner is not a person of this install")
    targets: List[str] = []
    for m in member_ids or []:
        m = str(m or "").strip().lower()
        if not m or m == owner or m in targets:
            continue
        if m not in people:
            raise ApiError(404, "tasks.unknown_person", f"no such person in this install: {m}")
        targets.append(m)
    if not targets:
        raise ApiError(422, "tasks.invalid", "choose at least one other person")
    if owner != caller and caller not in targets and not await is_admin(p):
        raise ApiError(403, "tasks.forbidden", "you must be a member of the list")
    octx = await _owner_ctx(owner)
    if not octx.backend.capabilities.sharing:
        raise ApiError(409, "tasks.owner_cannot_share",
                       "the owner's task server has no shared lists (a task server with sharing, e.g. Nextcloud, is needed)")
    tl = await octx.backend.create_list(name, color)
    origin = getattr(octx.backend, "origin", "")
    out_members = [{"user_id": owner, "status": "owner"}]
    for t in targets:
        acct = await caldav_account(t)
        if acct and acct[0] == origin:
            await octx.backend.share(tl.id, acct[1], write)
            out_members.append({"user_id": t, "status": "shared"})
        else:
            add_pending(owner, tl, t, write, caller)
            out_members.append({"user_id": t, "status": "pending"})
    if notify:
        set_notify(caller, tl.key or "", True)
    forget(tl.key, owner)
    for t in targets:
        forget(user_id=t)
    log.info("household list %s created by %s (owner %s, members %s)", tl.key, caller, owner,
             ",".join(f"{m['user_id']}:{m['status']}" for m in out_members))
    tl = next((x for x in await user_lists(octx, fresh=True) if x.id == tl.id), tl)
    if caller == owner:
        await decorate(octx, [tl])
    return {"list": tl.to_json() if caller == owner else {"name": tl.name, "key": tl.key},
            "members": out_members}


def add_pending(owner: str, tl: TaskList, target: str, write: bool, by: str) -> None:
    _rows("INSERT INTO task_pending_shares (id, owner, list_key, owner_list_id, list_name, target, write, "
          "created, created_by) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(list_key, target) DO UPDATE SET "
          "write=excluded.write, applied=NULL, error=NULL",
          (uuid.uuid4().hex[:12], owner, tl.key or "", tl.id, tl.name[:100], target, 1 if write else 0,
           time.time(), by))
    forget(tl.key)


def drop_pending(list_key: str, target: str) -> int:
    n = len(_rows("SELECT id FROM task_pending_shares WHERE list_key=? AND target=? AND applied IS NULL",
                  (list_key, target)))
    _rows("DELETE FROM task_pending_shares WHERE list_key=? AND target=? AND applied IS NULL", (list_key, target))
    forget(list_key)
    return n


def pending_for_list(list_key: str) -> List[Dict[str, Any]]:
    return [{"user_id": r["target"], "write": bool(r["write"]), "since": r["created"]}
            for r in _rows("SELECT * FROM task_pending_shares WHERE list_key=? AND applied IS NULL",
                           (list_key,))]


def has_pending(target: str) -> bool:
    return bool(_rows("SELECT 1 FROM task_pending_shares WHERE target=? AND applied IS NULL LIMIT 1", (target,)))


async def apply_pending(target: Optional[str] = None) -> int:
    """Apply the pending shares whose target has linked a task store on the
    owner's server. With `target`: only that person's. Returns how many."""
    if target:
        rows = _rows("SELECT * FROM task_pending_shares WHERE target=? AND applied IS NULL", (target,))
    else:
        rows = _rows("SELECT * FROM task_pending_shares WHERE applied IS NULL")
    done = 0
    for r in rows:
        acct = await caldav_account(r["target"])
        if not acct:
            continue
        try:
            octx = await _owner_ctx(r["owner"])
            origin = getattr(octx.backend, "origin", "")
            if acct[0] != origin:
                _rows("UPDATE task_pending_shares SET error=? WHERE id=?",
                      ("the person's task store is on another server", r["id"]))
                continue
            await octx.backend.share(r["owner_list_id"], acct[1], bool(r["write"]))
        except ApiError as e:
            _rows("UPDATE task_pending_shares SET error=? WHERE id=?", (f"{e.code}: {e.message}"[:200], r["id"]))
            log.warning("pending share %s → %s: %s", r["list_key"], r["target"], e.code)
            continue
        _rows("UPDATE task_pending_shares SET applied=?, error=NULL WHERE id=?", (time.time(), r["id"]))
        forget(r["list_key"], r["target"])
        forget(user_id=r["owner"])
        done += 1
        log.info("pending share applied: list %s → %s", r["list_key"], r["target"])
    return done


# ── notifications ───────────────────────────────────────────────────────────

def notify_enabled(user_id: str, list_key: str) -> bool:
    r = _rows("SELECT enabled FROM task_notify_prefs WHERE user_id=? AND list_key=?", (user_id, list_key))
    return bool(r and r[0]["enabled"])


def set_notify(user_id: str, list_key: str, enabled: bool) -> None:
    if not list_key:
        return
    _rows("INSERT INTO task_notify_prefs (user_id, list_key, enabled, updated) VALUES (?,?,?,?) "
          "ON CONFLICT(user_id, list_key) DO UPDATE SET enabled=excluded.enabled, updated=excluded.updated",
          (user_id, list_key, 1 if enabled else 0, time.time()))


def events_of(ctx_user: str, tl: TaskList, before: Optional[Task], after: Task,
              completed: bool = False) -> List[Tuple[str, Optional[str]]]:
    """(kind, assignee) of what `ctx_user` just did to `after`."""
    out: List[Tuple[str, Optional[str]]] = []
    if before is None:
        out.append(("added", None))
    elif completed or (after.done and not before.done):
        out.append(("completed", None))
    if after.assigned_to and after.assigned_to != ctx_user and (
            before is None or before.assigned_to != after.assigned_to):
        out.append(("assigned", after.assigned_to))
    return out


async def after_write(ctx, list_id: str, before: Optional[Task], after: Task,
                      completed: bool = False) -> None:
    """Called by service.create/update: fan out to the OTHER members of a
    shared list who opted in. Never raises (a write never fails on this)."""
    try:
        tl = await list_info(ctx, list_id)
        if not is_shared(tl):
            return
        evs = events_of(ctx.user_id, tl, before, after, completed)    # type: ignore[arg-type]
        if not evs:
            return
        ms = await members(ctx, tl)                                    # type: ignore[arg-type]
        recipients = [u for u in active_ids(ms) if u != ctx.user_id]
        for kind, assignee in evs:
            for r in recipients:
                await record_event(tl.key or "", tl.name, r, ctx.user_id, kind, after.title, assignee,
                                   uid=after.uid)
    except Exception:  # noqa: BLE001
        log.exception("shared list notification after a write by %s", ctx.user_id)


async def after_delete(ctx, list_id: str, task: Optional[Task]) -> None:
    """A task of a shared list deleted through ERI: the other members who
    opted in hear «X ha eliminato …». Never raises."""
    if task is None:
        return
    try:
        tl = await list_info(ctx, list_id)
        if not is_shared(tl):
            return
        for r in active_ids(await members(ctx, tl)):              # type: ignore[arg-type]
            if r != ctx.user_id:
                await record_event(tl.key or "", tl.name, r, ctx.user_id, "deleted", task.title,  # type: ignore[union-attr]
                                   uid=task.uid)
    except Exception:  # noqa: BLE001
        log.exception("shared list notification after a delete by %s", ctx.user_id)


async def record_event(list_key: str, list_name: str, recipient: str, actor: str, kind: str,
                       title: str, assignee: Optional[str] = None, now: Optional[float] = None,
                       uid: Optional[str] = None) -> None:
    """`actor` = a person's user id, or `OTHER_APP` («da un'altra app», §36.9.1)."""
    if recipient == actor or kind not in NOTIFY_KINDS or not notify_enabled(recipient, list_key):
        return
    now = time.time() if now is None else now
    _rows("INSERT INTO task_notify_events (list_key, list_name, recipient, actor, kind, title, assignee, at, uid) "
          "VALUES (?,?,?,?,?,?,?,?,?)", (list_key, list_name[:100], recipient, actor or OTHER_APP, kind,
                                         title[:200], assignee, now, uid or None))
    last = _rows("SELECT last_at FROM task_notify_sent WHERE recipient=? AND list_key=?", (recipient, list_key))
    if not last or last[0]["last_at"] + batch_s() <= now:
        await flush(recipient, list_key, now)


async def _text(rows: List[Dict[str, Any]], recipient: str) -> str:
    lines = []
    for r in rows[:6]:
        t = r["title"]
        if not r["actor"]:                       # made in another app, person unknown
            done = {"added": "aggiunto", "completed": "completato", "deleted": "eliminato"}.get(r["kind"], "modificato")
            lines.append(f"«{t}» {done} da un'altra app")
            continue
        who = await display_name(r["actor"])
        if r["kind"] == "added":
            lines.append(f"{who} ha aggiunto «{t}»")
        elif r["kind"] == "completed":
            lines.append(f"{who} ha completato «{t}»")
        elif r["kind"] == "deleted":
            lines.append(f"{who} ha eliminato «{t}»")
        else:
            to = "te" if r["assignee"] == recipient else await display_name(r["assignee"])
            lines.append(f"{who} ha assegnato «{t}» a {to}")
    if len(rows) > 6:
        lines.append(f"…e altre {len(rows) - 6} modifiche")
    return "\n".join(lines)


async def flush(recipient: str, list_key: str, now: Optional[float] = None) -> Dict[str, Any]:
    """Send the pending events of (recipient, list) as ONE push on the
    recipient's own devices. Route refused → nothing is sent (logged)."""
    from .. import checkins
    now = time.time() if now is None else now
    rows = _rows("SELECT * FROM task_notify_events WHERE recipient=? AND list_key=? ORDER BY id",
                 (recipient, list_key))
    if not rows:
        return {"sent": False, "reason": "nothing"}
    _rows("DELETE FROM task_notify_events WHERE recipient=? AND list_key=? AND id<=?",
          (recipient, list_key, rows[-1]["id"]))
    try:
        route = await checkins.own_route(recipient, pref="push")
    except checkins.Refused as e:
        log.warning("shared list %s: no own route for %s (%s): not sent", list_key, recipient, e)
        _rows("INSERT INTO task_notify_sent (recipient, list_key, last_at, ok, channel) VALUES (?,?,?,?,?) "
              "ON CONFLICT(recipient, list_key) DO UPDATE SET last_at=excluded.last_at, ok=0, channel=NULL",
              (recipient, list_key, now, 0, None))
        return {"sent": False, "reason": str(e)}
    title = f"Lista «{rows[-1]['list_name']}»"
    body = await _text(rows, recipient)
    link = deep_link(list_key, rows)
    # one exit (SPEC §769): archived, ERI Task's own registration (Second Brain when it has
    # none), and the recipient's iPhone / browser too. No WhatsApp: the route is the
    # person's own push device.
    ok = False
    used = None
    try:
        res = await notify_mod.notify(route.target, {"type": "system", "title": title, "body": body[:1000],
                                                  "deep_link": link},
                                  channel="push", category="message", source="tasks:shared",
                                  app=PUSH_APP, fallback=False, app_fallback=False)
        ok = res.delivered
        used = (res.channels.get("push") or {}).get("app") or res.app
    except Exception:  # noqa: BLE001
        log.exception("shared list push to %s", recipient)
    _rows("INSERT INTO task_notify_sent (recipient, list_key, last_at, ok, channel) VALUES (?,?,?,?,?) "
          "ON CONFLICT(recipient, list_key) DO UPDATE SET last_at=excluded.last_at, ok=excluded.ok, "
          "channel=excluded.channel", (recipient, list_key, now, 1 if ok else 0, route.channel))
    log.info("shared list %s: %d event(s) to %s via %s (app %s) ok=%s", list_key, len(rows), recipient,
             route.masked, used, ok)
    return {"sent": ok, "events": len(rows), "route": route.masked, "app": used}


PUSH_APP = "tasks"


def deep_link(list_key: str, rows: List[Dict[str, Any]]) -> str:
    """`brain://tasks/list/<key>` — the same list in every member's ERI Task —
    plus `/task/<uid>` when the batch is about one task still there."""
    from urllib.parse import quote
    link = f"brain://tasks/list/{quote(list_key, safe='')}"
    uids = {r.get("uid") for r in rows}
    if len(uids) == 1 and None not in uids and rows[-1]["kind"] != "deleted":
        link += f"/task/{quote(str(rows[-1]['uid']), safe='')}"
    return link[:512]


async def sweep(now: Optional[float] = None) -> int:
    """Send the batches whose window has ended. Returns how many."""
    now = time.time() if now is None else now
    due = _rows("SELECT DISTINCT e.recipient, e.list_key FROM task_notify_events e LEFT JOIN task_notify_sent s "
                "ON s.recipient=e.recipient AND s.list_key=e.list_key "
                "WHERE s.last_at IS NULL OR s.last_at + ? <= ?", (batch_s(), now))
    n = 0
    for d in due:
        await flush(d["recipient"], d["list_key"], now)
        n += 1
    return n


# ── worker ──────────────────────────────────────────────────────────────────

_TASK: Optional[asyncio.Task] = None


def start_worker() -> None:
    global _TASK
    if os.getenv("TASKS_SHARED_WORKER", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    if _TASK is None or _TASK.done():
        _TASK = workers.supervise("tasks_shared", _loop, stale_after=900)


async def stop_worker() -> None:
    global _TASK
    if _TASK is not None:
        _TASK.cancel()
        try:
            await _TASK
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _TASK = None


async def _loop() -> None:
    from . import external
    tick = 0
    last_ext = 0.0
    while True:
        await asyncio.sleep(60)
        workers.beat("tasks_shared")
        tick += 1
        try:
            if external.enabled() and time.time() - last_ext >= external.poll_s() - 5:
                last_ext = time.time()
                await external.poll()      # before the sweep: what it found goes out in this batch
            await sweep()
            if tick % 5 == 1:          # pending shares: every 5 minutes is plenty
                await apply_pending()
        except Exception:  # noqa: BLE001
            log.exception("shared lists worker")
