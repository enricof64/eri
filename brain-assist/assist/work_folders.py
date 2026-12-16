# SPDX-License-Identifier: MPL-2.0
"""ERI Work projects and their ERI Chat folders, one to one (ticket #43, SPEC §98).

A project of a work space (eri-brain-api `brain_projects`, SPEC §51) has exactly one
chat folder in the history (`projects` row with `owner` = the space's work
scope, `space_id`, `brain_project_id`, SPEC §54.3). Before this module the
folder was created on first use (§95.8); now it is kept aligned with the
project:

* **sync** (`sync_space`): every project the person reads gets its folder;
  the folder's name, colour and archived state follow the project's
  (`status == "archived"`); a folder whose project is gone (deleted, or moved
  to another space without its folder) is archived — never deleted, its chats
  stay. Only a person who reads the WHOLE space (project scope `all`) can
  conclude that a project is gone. Run before the chat apps list folders
  (`GET /v1/history/spaces/projects`, `GET /v1/history/projects` in a work
  space), at most once per `WORK_FOLDERS_SYNC_TTL_S` per (space, person), and
  right after a project is created or changed through the apps' gateway.
* **one-time reconciliation** (`reconcile_all`): at startup, once per data
  directory (a marker file next to the history store), every active person's
  work spaces are synced; idempotent, logged with counts. Also a command:
  ``python -m assist.work_folders`` (dry run) / ``--apply``.
* **managed folders**: a work folder's name, colour, archived state and
  folders are the project's; the history routes refuse to change them
  (`403 history.project_managed`) and the lists flag the folder `managed`.
* **«Trasforma in progetto ERI Work»** (`POST /v1/history/projects/{id}/convert`):
  a personal folder becomes a project of a work space. The folder is linked
  to a new project of the person's personal space (§54.3, M4), which is then
  moved into the target space with the audited move of SPEC §57 — dry run,
  blockers, `plan_id`, private or shared chats — so the chats, their ERI Code
  sessions and schedules travel exactly as with «Sposta in…».

Nothing here touches a personal folder, and no chat is ever deleted.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import brain, spaces
from .auth import Principal, require_principal
from .errors import ApiError, body

log = logging.getLogger("brain-assist.work_folders")

router = APIRouter()

#: brain project id -> `capabilities` (code, architecture, maps, tickets, board) as eri-brain-api derived them
#: from the project's links (`brain_core.scopes.spaces.project_capabilities`), refreshed by every sync.
#: Unknown (just restarted, old eri-brain-api) = absent from the folder row: the apps then show everything.
CAPS: Dict[str, Dict[str, bool]] = {}

#: the fields of a managed folder that belong to its project
MANAGED_FIELDS = ("name", "color", "archived", "knowledge_folders")

_recent: Dict[Tuple[str, str], float] = {}
_locks: Dict[str, asyncio.Lock] = {}
_WS_ID = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")


def ttl_s() -> float:
    try:
        return max(0.0, float(os.getenv("WORK_FOLDERS_SYNC_TTL_S", "") or 30))
    except ValueError:
        return 30.0


def managed(pr: Optional[Dict[str, Any]]) -> bool:
    """The chat folder of a work project: its links are ERI Work's."""
    return bool(pr and pr.get("space_id") and pr.get("brain_project_id"))


def forget(space_id: Optional[str] = None) -> None:
    """Drop the throttle (a project was just created or changed)."""
    if space_id is None:
        _recent.clear()
        return
    for k in [k for k in _recent if k[0] == space_id]:
        _recent.pop(k, None)


@dataclass
class Counts:
    created: int = 0
    renamed: int = 0
    archived: int = 0
    unarchived: int = 0
    recolored: int = 0
    unchanged: int = 0

    def add(self, o: "Counts") -> None:
        for k, v in asdict(o).items():
            setattr(self, k, getattr(self, k) + v)

    def changed(self) -> bool:
        return bool(self.created or self.renamed or self.archived or self.unarchived or self.recolored)


def plan(folders: List[Dict[str, Any]], projects: List[Dict[str, Any]],
         whole_space: bool) -> List[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
    """The actions that align `folders` (the space's chat folders with a
    project) with `projects` (what the person reads): `(action, target,
    fields)` with action `create` (target = the project), `update` (target =
    the folder). Pure: the dry run and the tests use it as it is."""
    by_project = {f["brain_project_id"]: f for f in folders if f.get("brain_project_id")}
    out: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    seen = set()
    for p in projects:
        pid = str(p.get("id") or "")
        if not pid:
            continue
        seen.add(pid)
        name = " ".join(str(p.get("name") or p.get("slug") or "").split())[:120] or pid
        archived = 1 if p.get("status") == "archived" else 0
        f = by_project.get(pid)
        if f is None:
            fields = {"name": name, "archived": archived}
            # include colour if the project has the key and a valid #rrggbb value
            if "color" in p:
                color = p.get("color")
                if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    fields["color"] = color
                else:
                    fields["color"] = None
            out.append(("create", p, fields))
            continue
        fields: Dict[str, Any] = {}
        if f.get("name") != name:
            fields["name"] = name
        if int(bool(f.get("archived"))) != archived:
            fields["archived"] = archived
        # handle colour: only if the project dict has the key
        if "color" in p:
            new_color = p.get("color")
            if isinstance(new_color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", new_color):
                new_color_val = new_color
            else:
                new_color_val = None
            if (f.get("color") or None) != new_color_val:
                fields["color"] = new_color_val
        out.append(("update", f, fields))
    if whole_space:
        for pid, f in by_project.items():
            if pid not in seen and not f.get("archived"):
                out.append(("update", f, {"archived": 1, "_gone": True}))
    return out


def _folders(st: Any, scope: str, space_id: str) -> List[Dict[str, Any]]:
    return st.execute("SELECT * FROM projects WHERE owner=? AND space_id=? AND "
                      "brain_project_id IS NOT NULL AND COALESCE(kind, 'user')='user'",
                      (scope, space_id))


def apply(st: Any, scope: str, space_id: str,
          actions: List[Tuple[str, Dict[str, Any], Dict[str, Any]]], dry_run: bool) -> Counts:
    c = Counts()
    for action, target, fields in actions:
        if action == "create":
            c.created += 1
            if dry_run:
                continue
            try:
                pr = st.create_project(scope, fields["name"], space_id=space_id,
                                       brain_project_id=target["id"],
                                       color=fields.get("color"))
            except sqlite3.IntegrityError:         # created meanwhile (unique per owner)
                c.created -= 1
                c.unchanged += 1
                continue
            if fields.get("archived"):
                st.update_project(pr["id"], {"archived": 1})
            continue
        fields = {k: v for k, v in fields.items() if not k.startswith("_")}
        if not fields:
            c.unchanged += 1
            continue
        if "name" in fields:
            c.renamed += 1
        if "archived" in fields:
            if fields["archived"]:
                c.archived += 1
            else:
                c.unarchived += 1
        if "color" in fields:
            c.recolored += 1
        if not dry_run:
            st.update_project(target["id"], fields)
    return c


async def sync_space(space_id: str, scope: str, person: str, whole_space: bool, *,
                     dry_run: bool = False, force: bool = False) -> Optional[Counts]:
    """Align the chat folders of `space_id` (owned by the work `scope`) with the
    projects `person` reads there. None when skipped (throttled, spaces off, or
    eri-brain-api unreachable: a listing never fails because of this)."""
    from .history import service as hsvc
    if not spaces.enabled() or not _WS_ID.fullmatch(space_id or "") or not scope or not person:
        return None
    key = (space_id, person)
    now = time.time()
    if not force and not dry_run and _recent.get(key, 0) > now:
        return None
    lock = _locks.setdefault(space_id, asyncio.Lock())
    async with lock:
        if not force and not dry_run and _recent.get(key, 0) > time.time():
            return None
        try:
            projects = await brain.space_projects(space_id, person)
        except ApiError as e:
            log.debug("work folders: projects of %s unreadable (%s)", space_id, e.code)
            return None
        for pr_ in projects:
            if isinstance(pr_, dict) and pr_.get("id") and isinstance(pr_.get("capabilities"), dict):
                CAPS[pr_["id"]] = pr_["capabilities"]
        st = hsvc.store()
        actions = plan(_folders(st, scope, space_id), projects, whole_space)
        c = await asyncio.to_thread(apply, st, scope, space_id, actions, dry_run)
        if not dry_run:
            if len(_recent) > 2000:
                _recent.clear()
            _recent[key] = time.time() + ttl_s()
        if c.changed():
            # ids and counts only: never a project or chat name in the log
            log.info("work folders%s: space=%s by=%s created=%d renamed=%d archived=%d unarchived=%d recolored=%d",
                     " (dry run)" if dry_run else "", space_id, person, c.created, c.renamed,
                     c.archived, c.unarchived, c.recolored)
        return c


async def sync_reach(acc: Any) -> None:
    """`sync_space` for a work reach of the history (`service.Access`)."""
    if getattr(acc, "space_id", None) and getattr(acc, "person", ""):
        await sync_space(acc.space_id, acc.user_id, acc.person, acc.projects is None)


# ── the one-time reconciliation ─────────────────────────────────────────────

def marker_path() -> str:
    explicit = os.getenv("WORK_FOLDERS_MARKER", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "work_folders_reconciled.json")


async def reconcile_all(dry_run: bool = False) -> Dict[str, Any]:
    """Every active person's work spaces, synced. A space read by a person
    with the whole project list is reconciled «whole» (gone projects archive
    their folder); the others only add and align what that person reads."""
    reg = await brain.registry()
    people = sorted(u for u, d in (reg.get("users") or {}).items()
                    if (d.get("kind") or "human") == "human" and d.get("active", True))
    total, spaces_seen, failed = Counts(), set(), 0
    # space id → (scope, [(person, whole)]): each space is synced ONCE by a
    # person who reads all of it (an owner/admin first), else by each member
    # with their own projects
    found: Dict[str, Tuple[str, List[Tuple[int, str, bool]]]] = {}
    for person in people:
        try:
            rows = await brain.person_spaces(person)
        except ApiError:
            failed += 1
            continue
        for s in rows:
            sid = str((s or {}).get("id") or "")
            if (s or {}).get("kind") != "work" or (s or {}).get("status", "active") != "active":
                continue
            whole = s.get("project_scope") == "all"
            rank = (0 if whole else 2) + (0 if s.get("role") in ("owner", "admin") else 1)
            found.setdefault(sid, (str(s.get("scope_id") or ""), []))[1].append((rank, person, whole))
    for sid, (scope, who) in sorted(found.items()):
        who.sort()
        readers = [who[0]] if who[0][2] else who
        for _, person, whole in readers:
            c = await sync_space(sid, scope, person, whole, dry_run=dry_run, force=True)
            if c is not None:
                spaces_seen.add(sid)
                total.add(c)
    out = {"dry_run": dry_run, "people": len(people), "spaces": len(spaces_seen),
           "unreachable": failed, **asdict(total)}
    log.info("work folders reconciliation%s: people=%d spaces=%d created=%d renamed=%d "
             "archived=%d unarchived=%d recolored=%d unchanged=%d", " (dry run)" if dry_run else "",
             out["people"], out["spaces"], total.created, total.renamed, total.archived,
             total.unarchived, total.recolored, total.unchanged)
    return out


async def reconcile_once() -> Optional[Dict[str, Any]]:
    """At startup: `reconcile_all` unless it already ran on this data
    (`WORK_FOLDERS_RECONCILE`: `once`, the default; `always`; `off`)."""
    mode = (os.getenv("WORK_FOLDERS_RECONCILE", "once") or "once").strip().lower()
    if mode == "off" or not spaces.enabled():
        return None
    path = marker_path()
    if mode != "always" and os.path.exists(path):
        return None
    out = await reconcile_all(dry_run=False)
    if out["people"] and not out["unreachable"]:
        try:
            tmp = f"{path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"done_at": time.time(), **out}, fh)
            os.replace(tmp, path)
        except OSError:
            log.warning("work folders: could not write the reconciliation marker")
    return out


_task: Optional[asyncio.Task] = None


def start() -> None:
    """Run `reconcile_once` in the background (eri-brain-api may still be starting)."""
    global _task

    async def run() -> None:
        for delay in (5, 30, 120):
            await asyncio.sleep(delay)
            try:
                out = await reconcile_once()
            except Exception:  # noqa: BLE001 — never takes the server down
                log.exception("work folders reconciliation")
                continue
            if out is None or (out["people"] and not out["unreachable"]):
                return

    if _task is None or _task.done():
        _task = asyncio.get_running_loop().create_task(run())


async def stop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        _task = None


# ── «Trasforma in progetto ERI Work» ────────────────────────────────────────

class ConvertIn(BaseModel):
    target_space_id: str = Field(min_length=3, max_length=80)
    dry_run: bool = True
    share_chats: bool = False
    plan_id: Optional[str] = Field(default=None, max_length=80)


def _fail(status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None) -> JSONResponse:
    return JSONResponse({**body(code, message), **(extra or {})}, status_code=status,
                        headers={"X-Error-Code": code})


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")[:56] or "chat-folder"


def _own_plan(pr: Dict[str, Any], target: str, chats: int, share: bool) -> str:
    raw = json.dumps({"f": pr["id"], "t": target, "c": chats, "k": len(pr.get("knowledge_folders") or []),
                      "s": bool(share)}, sort_keys=True)
    return "cv_" + hashlib.sha256(raw.encode()).hexdigest()[:24]


async def _target(person: str, target_space_id: str) -> Dict[str, Any]:
    """A work space the person administers (a move needs owner/admin)."""
    try:
        rows = await brain.person_spaces(person)
    except ApiError:
        raise ApiError(502, "upstream.unreachable", "spaces unreachable")
    s = next((x for x in rows if (x or {}).get("id") == target_space_id), None)
    if s is None or s.get("kind") != "work":
        raise ApiError(404, "space.not_found", "space not found")
    if s.get("role") not in ("owner", "admin"):
        raise ApiError(403, "move.forbidden", "only an owner or admin of the space can add a project")
    return s


async def _create_personal_project(person: str, pr: Dict[str, Any]) -> str:
    """A project of the person's personal space for the folder (the source of
    the move), with a free slug."""
    sid = f"{spaces.PERSONAL_PREFIX}{person}"
    base = _slugify(pr["name"])
    last: Optional[ApiError] = None
    for i in range(1, 10):
        slug = base if i == 1 else f"{base}-{i}"
        try:
            d = await brain.create_space_project(sid, person, {
                "name": pr["name"][:120], "slug": slug,
                "description": (pr.get("description") or "")[:4000] or None})
        except ApiError as e:
            if e.status_code == 409:              # slug taken (here or in the legacy registry)
                last = e
                continue
            raise
        return str(d["id"])
    raise last or ApiError(409, "project.slug_taken", "no free slug for this project")


@router.post("/v1/history/projects/{pid}/convert")
async def convert(pid: str, req: ConvertIn, p: Principal = Depends(require_principal)):
    """«Trasforma in progetto ERI Work»: one of my personal chat folders becomes
    a project of a work space, its chats with it (dry run first)."""
    from . import project_move
    from .history import service as hsvc
    if not spaces.enabled():
        raise ApiError(404, "spaces.disabled", "spaces are not enabled on this server")
    if getattr(p, "space", None) is not None:
        raise ApiError(422, "history.personal_only", "convert from the personal context (no X-Brain-Space)")
    if p.unrestricted:
        raise ApiError(403, "move.person_only", "a folder is converted by a person")
    person = p.user_id
    st = hsvc.store()
    pr = st.get_project(pid)
    if pr is None or pr["owner"] != person or pr.get("space_id"):
        raise ApiError(404, "history.project_not_found", "project not found")
    if (pr.get("kind") or "user") != "user":
        raise ApiError(409, "history.system_project", "system folders cannot become projects")
    if not _WS_ID.fullmatch(req.target_space_id):
        raise ApiError(404, "space.not_found", "space not found")
    target = await _target(person, req.target_space_id)
    personal_sid = f"{spaces.PERSONAL_PREFIX}{person}"
    lock = project_move._locks.setdefault(f"convert:{pid}", asyncio.Lock())
    async with lock:
        pr = st.get_project(pid) or pr
        bpid = pr.get("brain_project_id")
        created = False
        if not bpid:
            chats = len(st.execute("SELECT id FROM conversations WHERE project_id=? AND "
                                   "deleted_at IS NULL", (pid,)))
            own = _own_plan(pr, target["id"], chats, req.share_chats)
            preview = {"folder": hsvc.public_project(pr), "target": {"id": target["id"],
                       "name": target.get("name") or ""},
                       "counts": {"chat_folders": 1, "chats": chats,
                                  "knowledge_folders": len(pr.get("knowledge_folders") or [])},
                       "blockers": {}, "creates_project": True,
                       "options": {"share_chats": bool(req.share_chats)}, "plan_id": own}
            if req.dry_run:
                return {"dry_run": True, **preview}
            if req.plan_id != own:
                return _fail(409, "convert.plan_changed", "the folder changed since the preview: check it again",
                             {"convert": {"dry_run": True, **preview}})
            bpid = await _create_personal_project(person, pr)
            st.update_project(pid, {"brain_project_id": bpid})
            created = True
            log.info("convert: folder=%s linked to new personal project=%s by=%s", pid, bpid, person)
        mv_lock = project_move._locks.setdefault(bpid, asyncio.Lock())
        async with mv_lock:
            try:
                first = await project_move._run(personal_sid, bpid, project_move.MoveIn(
                    target_space_id=target["id"], dry_run=True, share_chats=req.share_chats), p, person)
                if isinstance(first, JSONResponse):
                    return first
                if req.dry_run:
                    return {**first, "creates_project": False}
                plan_id = first["plan_id"] if created else req.plan_id
                done = await project_move._run(personal_sid, bpid, project_move.MoveIn(
                    target_space_id=target["id"], dry_run=False, share_chats=req.share_chats,
                    plan_id=plan_id), p, person)
            except project_move._Upstream as e:
                return _fail(e.status, e.code, e.message)
        if isinstance(done, JSONResponse):
            return done
        forget(target["id"])
        log.info("convert: folder=%s now project=%s of space=%s by=%s", pid, bpid, target["id"], person)
        moved = st.get_project(pid) or {}
        return {**done, "converted": True, "folder_id": pid, "brain_project_id": bpid,
                "space_id": moved.get("space_id") or target["id"]}


# ── the command: python -m assist.work_folders [--apply] ───────────────────

def _main(argv: List[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    import sys
    out = asyncio.run(reconcile_all(dry_run="--apply" not in argv))
    sys.stdout.write(json.dumps(out, indent=2) + "\n")     # counts only
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
