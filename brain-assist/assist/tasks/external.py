# SPDX-License-Identifier: AGPL-3.0-only
"""Changes made OUTSIDE ERI on shared lists (SPEC §36.9.1).

Somebody adds «latte» from the Nextcloud web Tasks app, ticks it in Tasks.org
(DAVx5) or deletes it in Apple Reminders: the change reaches every member's
ERI Task through the normal sync, but ERI never saw it happen. This watcher
finds those changes, attributes them and notifies like ERI's own writes.

- **Detect** — a background pass (`poll()`, the shared-lists worker, every
  `TASKS_EXTERNAL_POLL_S`, default 60 s) over every shared list of the
  install, once per list (`key`), read from the OWNER's account when the owner
  is a person here (else any member's). Cheap and incremental: the list's
  ctag (one PROPFIND per person for all their lists) says whether anything
  moved; if so a WebDAV `sync-collection` REPORT (RFC 6578) with the token
  stored for that list returns only the changed / deleted objects, and a
  `calendar-multiget` fetches just those. Diffed against a snapshot
  (`task_ext_objects`: name → uid, etag, title, done) → added / completed /
  changed (incl. reopened) / deleted. The first pass of a list is a baseline
  (nothing is "new"); a forgotten token → one full listing diffed against the
  snapshot.
- **Not ERI** — every PUT/DELETE ERI makes is noted with its resulting ETag
  (`note_eri_write`, called by the CalDAV adapter for app, assistant, agents,
  migrations alike); an object whose current (name, etag) ERI wrote is
  ERI's — already attributed in X-ERI-* and already notified (`shared.after_write`)
  — and is only absorbed into the snapshot.
- **Attribute** — Nextcloud's Activity app (OCS
  `/ocs/v2.php/apps/activity/api/v2/activity/calendar_todo`, read with the
  owner's connector) says which Nextcloud account last touched that to-do
  (matched by UID, newer than the previous pass); the account maps to a
  person of this install through each person's own connector (same server,
  same username: `shared.principal_map`). Activity app disabled, no matching
  activity, or an account that is nobody here → **«da un'altra app»**: never a
  guessed person.
- **Where attribution lives** — in this sidecar store (`task_ext_attrib`), NOT
  written back into the VTODO's X-ERI-* properties: writing back would bump
  the ETag of an object another client just wrote, make every CalDAV client
  (DAVx5, Apple, every member's ERI Task) download it again and race with the
  person still editing it (412s, sync churn, and a write ERI then has to
  recognise as its own). The API merges it into the task JSON (`apply`), and
  the list's ctag sent to the apps carries an attribution version
  (`ctag_suffix`), so a phone that already pulled the change pulls the list
  again to see who did it.
- **Notify** — added / completed / deleted (plain edits are not news, as in
  §36.9) go through `shared.record_event`: the OTHER members who opted in to
  that list, their own routes only, batched, never the actor.

Store: the shared-lists SQLite (`TASKS_SHARED_STORE`).
"""
from __future__ import annotations

import collections
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

from ..errors import ApiError
from . import shared
from .model import Task, TaskList

log = logging.getLogger("brain-assist.tasks.external")

ERI_WRITES_KEEP_S = 2 * 86400.0
ACTIVITY_RETRY_S = 3600.0          # Activity app missing: look again after an hour
ACTIVITY_SLACK_S = 30.0            # clock skew between ERI and Nextcloud
ACTIVITY_PAGES = 10
RECENT_MAX = 1000
NOTIFIED = ("added", "completed", "deleted")


def enabled() -> bool:
    return os.getenv("TASKS_EXTERNAL", "1").strip().lower() not in ("0", "false", "no", "off")


def poll_s() -> float:
    try:
        return max(30.0, float(os.getenv("TASKS_EXTERNAL_POLL_S", "60")))
    except ValueError:
        return 60.0


def _etag(e: Optional[str]) -> str:
    e = (e or "").strip()
    if e.startswith("W/"):
        e = e[2:]
    return e.strip('"')


# ── ERI's own writes ────────────────────────────────────────────────────────

def note_eri_write(task_id: str, etag: Optional[str], done: Optional[bool] = None,
                   now: Optional[float] = None) -> None:
    """ERI just wrote `task_id` (resource name) and the server now has `etag`
    (None = ERI deleted it); `done` = the task's state after the write. The
    resource name and ETag are the same in every member's view of a shared
    calendar."""
    if not task_id:
        return
    shared._rows("INSERT INTO task_eri_writes (name, etag, at, done) VALUES (?,?,?,?) ON CONFLICT(name, etag) "
                 "DO UPDATE SET at=excluded.at, done=excluded.done",
                 (task_id, _etag(etag) if etag else "-", time.time() if now is None else now,
                  None if done is None else int(done)))


def _last_eri_write(task_id: str) -> Optional[Dict[str, Any]]:
    r = shared._rows("SELECT * FROM task_eri_writes WHERE name=? AND etag != '-' ORDER BY at DESC LIMIT 1",
                     (task_id,))
    return r[0] if r else None


def is_eri_write(task_id: str, etag: Optional[str]) -> bool:
    return bool(shared._rows("SELECT 1 FROM task_eri_writes WHERE name=? AND etag=?",
                             (task_id, _etag(etag) if etag else "-")))


def _prune(now: float) -> None:
    shared._rows("DELETE FROM task_eri_writes WHERE at < ?", (now - ERI_WRITES_KEEP_S,))


# ── attribution (sidecar) ───────────────────────────────────────────────────

def version(list_key: str) -> int:
    r = shared._rows("SELECT v FROM task_ext_version WHERE list_key=?", (list_key,))
    return int(r[0]["v"]) if r else 0


def _bump(list_key: str) -> None:
    shared._rows("INSERT INTO task_ext_version (list_key, v) VALUES (?, 1) ON CONFLICT(list_key) "
                 "DO UPDATE SET v = v + 1", (list_key,))


SUFFIX = "~eri"


def ctag_suffix(tl: TaskList) -> None:
    """The ctag the apps see: the server's, plus the attribution version of
    the list, so a change of attribution alone makes the apps pull it again.
    Idempotent."""
    if not tl.ctag or not tl.key:
        return
    raw = tl.ctag.split(SUFFIX, 1)[0]
    v = version(tl.key)
    tl.ctag = f"{raw}{SUFFIX}{v}" if v else raw


def _attrib_rows(list_key: str) -> Dict[str, Dict[str, Any]]:
    return {r["uid"]: r for r in shared._rows("SELECT * FROM task_ext_attrib WHERE list_key=?", (list_key,))}


def apply(list_key: Optional[str], tasks: Iterable[Task]) -> None:
    """Merge the sidecar attribution of external changes into `tasks` (in place).
    X-ERI-CREATED-BY wins over the sidecar for who created a task; for who
    completed it the sidecar is the more recent fact (ERI's own completions
    clear it at the next pass)."""
    if not list_key:
        return
    rows = _attrib_rows(list_key)
    if not rows:
        return
    for t in tasks:
        r = rows.get(t.uid)
        if not r:
            continue
        if not t.created_by:
            if r["created_by"]:
                t.created_by = r["created_by"]
            elif r["created_ext"]:
                t.created_ext = True
        if t.done and (r["completed_by"] or r["completed_ext"]):
            t.completed_by = r["completed_by"] or None
            t.completed_ext = not r["completed_by"]
        if r["changed_by"] or r["changed_ext"]:
            t.changed_by = r["changed_by"] or None
            t.changed_ext = not r["changed_by"]


def _set_attrib(list_key: str, uid: str, now: float, **cols: Any) -> None:
    if not uid:
        return
    keys = list(cols)
    shared._rows(
        f"INSERT INTO task_ext_attrib (list_key, uid, at, {', '.join(keys)}) VALUES (?,?,?{',?' * len(keys)}) "
        f"ON CONFLICT(list_key, uid) DO UPDATE SET at=excluded.at, "
        + ", ".join(f"{k}=excluded.{k}" for k in keys),
        (list_key, uid, now, *[cols[k] for k in keys]))


def _drop_attrib(list_key: str, uid: str) -> None:
    shared._rows("DELETE FROM task_ext_attrib WHERE list_key=? AND uid=?", (list_key, uid))


# ── Activity (who) ──────────────────────────────────────────────────────────

# viewer → the latest activities read (kept across passes, so a change seen
# one pass after its activity was read is still attributed)
_RECENT: Dict[str, Deque[Dict[str, Any]]] = {}


def reset() -> None:
    _RECENT.clear()


def todo_uid(a: Dict[str, Any]) -> Optional[str]:
    """The to-do UID of an Activity entry (`subject_rich[1].todo.id`)."""
    rich = a.get("subject_rich")
    if isinstance(rich, list) and len(rich) > 1 and isinstance(rich[1], dict):
        for k in ("todo", "object"):
            p = rich[1].get(k)
            if isinstance(p, dict) and p.get("id"):
                return str(p["id"])
    return None


def actor_of(a: Dict[str, Any]) -> Optional[str]:
    """The Nextcloud account that made the change (`user`; the rich `actor`
    parameter when present)."""
    rich = a.get("subject_rich")
    if isinstance(rich, list) and len(rich) > 1 and isinstance(rich[1], dict):
        p = rich[1].get("actor")
        if isinstance(p, dict) and p.get("type") == "user" and p.get("id"):
            return str(p["id"])
    u = a.get("user")
    return str(u) if u else None


def _ts(a: Dict[str, Any]) -> Optional[float]:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(a.get("datetime") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


async def _read_activities(viewer: str, backend, now: float) -> bool:
    """Read the new Activity entries of `viewer` into `_RECENT`. False when
    the Activity app is not usable for this account."""
    cur = shared._rows("SELECT * FROM task_ext_cursor WHERE viewer=?", (viewer,))
    c = cur[0] if cur else None
    if c and not c["available"] and c["checked"] + ACTIVITY_RETRY_S > now:
        return False
    since: Optional[int] = c["last_id"] if c and c["available"] else None
    got: List[Dict[str, Any]] = []
    for _ in range(ACTIVITY_PAGES):
        res = await backend.activities(since)
        if res is None:
            shared._rows("INSERT INTO task_ext_cursor (viewer, last_id, available, checked) VALUES (?,?,0,?) "
                         "ON CONFLICT(viewer) DO UPDATE SET available=0, checked=excluded.checked",
                         (viewer, since, now))
            log.info("activity app not available for %s: external changes attributed to «another app»", viewer)
            return False
        page, last = res
        got += page
        first_ever = since is None
        since = last
        if first_ever or len(page) < 100:
            break
    shared._rows("INSERT INTO task_ext_cursor (viewer, last_id, available, checked) VALUES (?,?,1,?) "
                 "ON CONFLICT(viewer) DO UPDATE SET last_id=excluded.last_id, available=1, checked=excluded.checked",
                 (viewer, since, now))
    dq = _RECENT.setdefault(viewer, collections.deque(maxlen=RECENT_MAX))
    known = {a.get("activity_id") for a in dq}
    for a in sorted(got, key=lambda x: x.get("activity_id") or 0):
        if a.get("activity_id") not in known:
            dq.append(a)
    return True


def _match(viewer: str, uid: str, after: Optional[float]) -> Optional[Dict[str, Any]]:
    best = None
    for a in _RECENT.get(viewer, ()):
        if a.get("type") not in (None, "calendar_todo") or todo_uid(a) != uid:
            continue
        ts = _ts(a)
        if after is not None and ts is not None and ts < after - ACTIVITY_SLACK_S:
            continue
        if best is None or (a.get("activity_id") or 0) > (best.get("activity_id") or 0):
            best = a
    return best


@dataclass
class Change:
    kind: str                  # added | completed | changed | deleted
    uid: str
    title: str
    name: str
    reopened: bool = False
    actor: Optional[str] = None        # Second Brain user id, None = another app / unknown


async def attribute(ctx, tl: TaskList, changes: List[Change], since: Optional[float], now: float) -> None:
    """Fill `actor` of each change from the Activity stream of the list's
    owner (if a person here) or of the viewer. Unknown → stays None."""
    if not changes:
        return
    origin = getattr(ctx.backend, "origin", "")
    pmap = await shared.principal_map(origin)
    actx = ctx
    owner_uid = pmap.get(tl.owner_principal or "")
    if owner_uid and owner_uid != ctx.user_id:
        try:
            from . import service
            actx = await service.for_user(owner_uid)
        except ApiError:
            actx = ctx
    if not hasattr(actx.backend, "activities"):
        return
    viewer = actx.user_id
    # always read what is new first: the LATEST activity of a to-do is the
    # change just seen (an older one may be kept from the previous pass)
    if not await _read_activities(viewer, actx.backend, now):
        return
    for ch in changes:
        a = _match(viewer, ch.uid, since)
        nc = actor_of(a) if a else None
        ch.actor = pmap.get(nc) if nc else None


# ── the pass ────────────────────────────────────────────────────────────────

async def poll_list(ctx, tl: TaskList, now: Optional[float] = None) -> List[Change]:
    """Diff one shared list against its snapshot; attribute and notify what
    another app did. Returns the external changes found."""
    from .caldav import SyncTokenInvalid
    now = time.time() if now is None else now
    key = tl.key or ""
    st_rows = shared._rows("SELECT * FROM task_ext_state WHERE list_key=?", (key,))
    st = st_rows[0] if st_rows else None
    same_view = bool(st and st["viewer"] == ctx.user_id and st["list_id"] == tl.id)
    raw_ctag = (tl.ctag or "").split(SUFFIX, 1)[0] or None
    if same_view and raw_ctag and st["ctag"] == raw_ctag:          # type: ignore[index]
        return []
    token = (st["token"] or "") if same_view else ""               # type: ignore[index]
    try:
        new_token, changed, deleted = await ctx.backend.sync_collection(tl.id, token)
    except SyncTokenInvalid:
        token = ""
        new_token, changed, deleted = await ctx.backend.sync_collection(tl.id, "")
    snap = {r["name"]: r for r in shared._rows("SELECT * FROM task_ext_objects WHERE list_key=?", (key,))}
    baseline = st is None
    if not token:                       # a full listing: what is gone was deleted
        deleted = set(snap) - set(changed)
    changed = {n: e for n, e in changed.items() if n not in snap or _etag(snap[n]["etag"]) != _etag(e)}
    deleted = {n for n in deleted if n in snap}
    tasks = await ctx.backend.multiget(tl.id, sorted(changed)) if changed else []
    out: List[Change] = []
    attrib_changed = False
    for t in tasks:
        prev = snap.get(t.id)
        shared._rows("INSERT INTO task_ext_objects (list_key, name, uid, etag, title, done) VALUES (?,?,?,?,?,?) "
                     "ON CONFLICT(list_key, name) DO UPDATE SET uid=excluded.uid, etag=excluded.etag, "
                     "title=excluded.title, done=excluded.done",
                     (key, t.id, t.uid, _etag(t.etag), t.title[:200], 1 if t.done else 0))
        if baseline:
            continue
        if is_eri_write(t.id, t.etag):
            # ERI's own write: X-ERI-* say who; a completion or a reopening by
            # ERI makes an older "completed by another app" obsolete
            if t.uid and (not t.done or t.completed_by):
                r = _attrib_rows(key).get(t.uid)
                if r and (r["completed_by"] or r["completed_ext"]):
                    _set_attrib(key, t.uid, now, completed_by=None, completed_ext=0)
                    attrib_changed = True
            continue
        if prev is None:
            # made by ERI after the last pass, then changed by another app
            # before this one: not «added», compare with ERI's version
            e = _last_eri_write(t.id)
            if e is not None:
                prev = {"done": e["done"] or 0}
        if prev is None:
            kind = "added"
        elif t.done and not prev["done"]:
            kind = "completed"
        else:
            kind = "changed"
        out.append(Change(kind, t.uid, t.title, t.id, reopened=bool(prev and prev["done"] and not t.done)))
    for n in sorted(deleted):
        prev = snap[n]
        shared._rows("DELETE FROM task_ext_objects WHERE list_key=? AND name=?", (key, n))
        if prev["uid"]:
            _drop_attrib(key, prev["uid"])
        if baseline or is_eri_write(n, None):
            continue
        out.append(Change("deleted", prev["uid"] or "", prev["title"] or "", n))
    shared._rows("INSERT INTO task_ext_state (list_key, viewer, list_id, token, ctag, polled) VALUES (?,?,?,?,?,?) "
                 "ON CONFLICT(list_key) DO UPDATE SET viewer=excluded.viewer, list_id=excluded.list_id, "
                 "token=excluded.token, ctag=excluded.ctag, polled=excluded.polled",
                 (key, ctx.user_id, tl.id, new_token or None, raw_ctag, now))
    if out:
        await attribute(ctx, tl, out, st["polled"] if st else None, now)
        for ch in out:
            who = {"by": ch.actor, "ext": 0 if ch.actor else 1}
            if ch.kind == "added":
                _set_attrib(key, ch.uid, now, created_by=who["by"], created_ext=who["ext"])
            elif ch.kind == "completed":
                _set_attrib(key, ch.uid, now, completed_by=who["by"], completed_ext=who["ext"],
                            changed_by=who["by"], changed_ext=who["ext"])
            elif ch.kind == "changed":
                cols: Dict[str, Any] = {"changed_by": who["by"], "changed_ext": who["ext"]}
                if ch.reopened:
                    cols.update(completed_by=None, completed_ext=0)
                _set_attrib(key, ch.uid, now, **cols)
            if ch.kind != "deleted":
                attrib_changed = True
        log.info("shared list %s: %d change(s) made outside ERI (%s)", key, len(out),
                 ", ".join(f"{c.kind}:{c.actor or 'other app'}" for c in out))
        await _notify(ctx, tl, out)
    if attrib_changed or deleted:
        _bump(key)
    return out


async def _notify(ctx, tl: TaskList, changes: List[Change]) -> None:
    news = [c for c in changes if c.kind in NOTIFIED]
    if not news:
        return
    try:
        recipients = shared.active_ids(await shared.members(ctx, tl))
    except ApiError as e:
        log.warning("members of %s: %s", tl.key, e.code)
        return
    for c in news:
        for r in recipients:
            if c.actor and r == c.actor:
                continue
            await shared.record_event(tl.key or "", tl.name, r, c.actor or "", c.kind, c.title, uid=c.uid)


async def poll(now: Optional[float] = None) -> Dict[str, int]:
    """One pass over every shared list of the install. Never raises."""
    from . import service
    now = time.time() if now is None else now
    views: Dict[str, List[Tuple[Any, TaskList]]] = {}
    for uid in await shared.humans():
        if not await shared.caldav_account(uid):
            continue
        try:
            ctx = await service.for_user(uid)
            for tl in await ctx.backend.lists():
                if shared.is_shared(tl):
                    views.setdefault(tl.key or "", []).append((ctx, tl))
        except ApiError as e:
            log.warning("external changes: lists of %s: %s", uid, e.code)
    stats = {"lists": 0, "changes": 0}
    for key, vs in views.items():
        ctx, tl = next(((c, t) for c, t in vs if not t.shared), vs[0])
        try:
            found = await poll_list(ctx, tl, now)
        except ApiError as e:
            log.warning("external changes of %s: %s", key, e.code)
            continue
        except Exception:  # noqa: BLE001
            log.exception("external changes of %s", key)
            continue
        stats["lists"] += 1
        stats["changes"] += len(found)
    _prune(now)
    return stats
