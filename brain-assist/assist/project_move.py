# SPDX-License-Identifier: MPL-2.0
"""Moving a project to another space — the brain-assist half and the
orchestration (Phase 1 PR 10, SPEC §57; design spaces-and-work §2.8 M5, §3.7,
owner decision 11).

    POST /v1/spaces/{space_id}/projects/{project_id}/move
         {target_space_id, dry_run = true, share_chats = false, plan_id?}

The person moves a project of `space_id` into `target_space_id`. They must be
an owner or admin of BOTH spaces (eri-brain-api decides, as the person). A dry run
answers what would move, per kind, and what blocks the move; the real run
needs the dry run's `plan_id`, so what is moved is what the person saw.

What moves:

* Postgres (eri-brain-api, ``project_move.py``): the project row (its links ride
  along), its memories, journal and coding-journal entries and «labels» (the
  slug among the tags) of the source space's scope, the graph cache, the
  project members of a work source; the move record; an audit row in both
  spaces.
* here, the SQLite stores: the project's chat folder and its chats, the
  ERI Code sessions of the project and their chats, the artifacts of those
  chats, the schedules bound to the project or to its chats (their stored
  principal rebuilt for the new space), ended follow-ups of its chats; the
  open end-of-conversation memory episodes of those chats are closed
  (``moved``): nothing of a moved chat is distilled afterwards, in either space.

What does not move, and why (SPEC §57.4):

* memories of a household group or of an agent scope tagged with the project
  (they are not the space's to give away): counted as «left behind»;
* agentmemory sessions: counted when reachable, never moved — agentmemory has
  no way to change a session's namespace, and ERI Code in a work space never
  reads the owner's agentmemory lessons (SPEC §55.4);
* background tasks and notifications: logs of work already done.

Fail-closed (``409 move.blocked``, with the counts):

* a chat, ERI Code session or schedule whose author would not be a member of
  the target (another person's work chat cannot be carried into someone's
  personal space, and it cannot be left in a space it no longer belongs to);
* an ERI Code session still open in code-runner (it keeps the space it was
  started in: its tools and its graph); a turn being answered, an approval
  waiting, a follow-up still active, a schedule run in progress, an
  end-of-conversation memory being distilled.

Personal chats moved into a work space become **private to their author**
unless `share_chats` is set: they were written for one person.

Resumable: eri-brain-api keeps the move record (``started`` → ``pg_done`` →
``done``); the rows planned here are saved under the move id BEFORE anything
is applied (``PROJECT_MOVES_STORE``). Running the same move again after a
crash finishes it; every update sets fixed values on fixed ids.

Reversible: moving the project back (the same operation) restores every row
from the record of the move it reverses — personal → work → personal gives
back the very same rows.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import posixpath
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import http, spaces
from .config import settings
from .errors import ApiError, body

router = APIRouter()

#: turn statuses that mean «being answered right now» (history.turn_runs);
#: older than this many seconds = a stale row from a restart, not a turn
_STREAMING_S = 15 * 60
_CODE_CLOSED = ("finished", "discarded", "denied", "deleted")
#: blocking statuses `close_idle` may close on the person's behalf (SPEC
#: §129): nobody is working in an `idle` session, and an `error` one is
#: stuck, not running — closing either keeps the branch and worktree, it only
#: ends the session row. `queued`/`running`/`waiting_approval` (ACTIVE) and
#: `pending_approval` still block, exactly as before.
_CODE_CLOSEABLE = ("idle", "error")
_locks: Dict[str, asyncio.Lock] = {}


# ── the log of the rows moved here (resume + the way back) ──────────────────

def store_path() -> str:
    explicit = os.getenv("PROJECT_MOVES_STORE", "").strip()
    if explicit:
        return explicit[len("sqlite:///"):] if explicit.startswith("sqlite:///") else explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "project_moves.sqlite")


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS moves (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, "
    "source_space_id TEXT NOT NULL, target_space_id TEXT NOT NULL, person TEXT NOT NULL, "
    "status TEXT NOT NULL, counts TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, "
    "updated REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS move_rows (move_id TEXT NOT NULL, store TEXT NOT NULL, "
    "tbl TEXT NOT NULL, row_id TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL, "
    "PRIMARY KEY (move_id, store, tbl, row_id))",
)
_log_lock = threading.Lock()


def _log() -> sqlite3.Connection:
    path = store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=10)
    c.row_factory = sqlite3.Row
    for s in _SCHEMA:
        c.execute(s)
    return c


def saved_rows(move_id: str) -> Optional[List[Dict[str, Any]]]:
    c = _log()
    try:
        if not c.execute("SELECT 1 FROM moves WHERE id=?", (move_id,)).fetchone():
            return None
        return [{"store": r["store"], "table": r["tbl"], "id": r["row_id"],
                 "before": json.loads(r["before"]), "after": json.loads(r["after"])}
                for r in c.execute("SELECT * FROM move_rows WHERE move_id=? ORDER BY store, tbl, row_id",
                                   (move_id,))]
    finally:
        c.close()


def save_rows(move_id: str, pl: Dict[str, Any], person: str, rows: List[Dict[str, Any]],
              counts: Dict[str, Any]) -> None:
    with _log_lock:
        c = _log()
        try:
            with c:
                now = time.time()
                c.execute("INSERT OR IGNORE INTO moves (id, project_id, source_space_id, target_space_id, "
                          "person, status, counts, created, updated) VALUES (?,?,?,?,?,?,?,?,?)",
                          (move_id, pl["project"]["id"], pl["source"]["id"], pl["target"]["id"], person,
                           "planned", json.dumps(counts), now, now))
                for r in rows:
                    c.execute("INSERT OR IGNORE INTO move_rows (move_id, store, tbl, row_id, before, after) "
                              "VALUES (?,?,?,?,?,?)", (move_id, r["store"], r["table"], r["id"],
                                                        json.dumps(r["before"]), json.dumps(r["after"])))
        finally:
            c.close()


def mark(move_id: str, status: str) -> None:
    c = _log()
    try:
        with c:
            c.execute("UPDATE moves SET status=?, updated=? WHERE id=?", (status, time.time(), move_id))
    finally:
        c.close()


# ── the stores ───────────────────────────────────────────────────────────────

def _conns() -> Dict[str, Callable[[], sqlite3.Connection]]:
    from . import approvals, followups
    from .artifacts import store as art_store
    from .code import service as code_svc
    from .history import service as history
    from .schedules import store as sched_store
    return {"history": lambda: history.store()._connect(),       # type: ignore[attr-defined]
            "code": code_svc._db,
            "artifacts": lambda: art_store.store()._conn(),
            "schedules": sched_store._db,
            "followups": lambda: followups.store()._conn(),
            "approvals": approvals._db}


def _q(conns, store: str, sql: str, args: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    c = conns[store]()
    try:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute(sql, tuple(args)).fetchall()]
    finally:
        c.close()


def _in(ids: Iterable[str]) -> Tuple[str, List[str]]:
    ids = sorted(set(i for i in ids if i))
    return (",".join("?" * len(ids)) or "NULL"), ids


# ── the plan ─────────────────────────────────────────────────────────────────

def _names(pl: Dict[str, Any]) -> set:
    """The names an ERI Code session of the PERSONAL space may carry for this
    project (personal sessions have no project id, SPEC §55): the slug, the
    local folders, the graph and the repositories' names."""
    out = {pl["project"]["slug"]}
    for lk in pl.get("links") or []:
        ref = str(lk.get("ref") or "").strip().rstrip("/")
        if lk.get("kind") in ("code_path", "graph_repo") and ref:
            out.add(ref.strip("/"))
            out.add(posixpath.basename(ref))
        elif lk.get("kind") == "repo" and ref:
            base = posixpath.basename(ref.split(":")[-1])
            out.add(base[:-4] if base.endswith(".git") else base)
    return {x.lower() for x in out if x}


def _session_matches(s: Dict[str, Any], names: set, convs: set) -> bool:
    if s.get("conversation_id") in convs:
        return True
    cand = [s.get("path"), s.get("project_slug")]
    try:
        fc = json.loads(s.get("first_context") or "{}") or {}
        cand += [fc.get("path"), fc.get("graph_repo")]
    except ValueError:
        pass
    for v in cand:
        v = str(v or "").strip().strip("/").lower()
        if v and (v in names or posixpath.basename(v) in names):
            return True
    return False


def _row(store: str, table: str, r: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    return {"store": store, "table": table, "id": str(r["id"]),
            "before": {k: r.get(k) for k in after}, "after": dict(after)}


def collect(pl: Dict[str, Any], person: str, share_chats: bool,
            previous: Optional[List[Dict[str, Any]]] = None,
            conns: Optional[Dict[str, Callable[[], sqlite3.Connection]]] = None,
            blocked: Optional[List[Dict[str, Any]]] = None
            ) -> Tuple[List[Dict[str, Any]], Dict[str, int], Dict[str, int]]:
    """(rows to update, counts, blockers) of this move in the SQLite stores.
    `previous`: the rows of the move this one reverses (restored as they were
    when still untouched since). `blocked`, when given, gets the full
    `code_sessions` row of every ERI Code session counted in `code_open`
    appended to it (SPEC §129): the preview lists them, and `close_idle`
    closes the closeable ones from the very same rows, no second query."""
    conns = conns or _conns()
    src, dst = pl["source"], pl["target"]
    pid, slug = pl["project"]["id"], pl["project"]["slug"]
    src_sid = src["id"] if src["kind"] == "work" else None
    dst_sid = dst["id"] if dst["kind"] == "work" else None
    src_owner, dst_owner = src["scope_id"], dst["scope_id"]
    members = set(pl.get("target_members") or [])
    new_vis = "project" if share_chats else "private"
    rows: List[Dict[str, Any]] = []
    blockers = {"foreign_content": 0, "code_open": 0, "running_turns": 0, "pending_approvals": 0,
                "active_followups": 0, "running_schedules": 0, "busy_memory": 0}

    def author_ok(who: Optional[str]) -> bool:
        return bool(who) and (who in members if dst_sid else who == person)

    # chat folder(s) of the project
    folders = _q(conns, "history", "SELECT * FROM projects WHERE brain_project_id=? AND owner=? "
                 "AND space_id IS ?", (pid, src_owner, src_sid))
    folder_ids = {f["id"] for f in folders}
    for f in folders:
        rows.append(_row("history", "projects", f, {"owner": dst_owner, "space_id": dst_sid}))
    target_folder = next(iter(sorted(folder_ids)), None)

    ph, args = _in(folder_ids)
    convs = {c["id"]: c for c in _q(conns, "history", f"SELECT * FROM conversations WHERE project_id IN "
                                    f"({ph}) AND owner=?", (*args, src_owner))}

    # ERI Code sessions: by project id in a work space; by name in Personal
    if src_sid:
        sessions = _q(conns, "code", "SELECT * FROM code_sessions WHERE owner=? AND space_id=? AND "
                      "project_id=? AND status<>'deleted'", (src_owner, src_sid, pid))
    else:
        names = _names(pl)
        sessions = [s for s in _q(conns, "code", "SELECT * FROM code_sessions WHERE owner=? AND "
                                  "space_id IS NULL AND status<>'deleted'", (src_owner,))
                    if _session_matches(s, names, set(convs))]
    code_conv_ids = {s["conversation_id"] for s in sessions if s.get("conversation_id")}
    ph, args = _in(code_conv_ids - set(convs))
    for c in _q(conns, "history", f"SELECT * FROM conversations WHERE id IN ({ph}) AND owner=?",
                (*args, src_owner)):
        convs[c["id"]] = c

    def person_of(r: Dict[str, Any], key: str = "author") -> Optional[str]:
        return (r.get(key) or None) if src_sid else r.get("owner")

    # chats
    for c in convs.values():
        who = person_of(c)
        if not author_ok(who):
            blockers["foreign_content"] += 1
            continue
        if dst_sid:
            after = {"owner": dst_owner, "space_id": dst_sid, "author": who,
                     "visibility": (c.get("visibility") or "project") if src_sid else new_vis}
            if c.get("category") == "code" and not c.get("project_id") and target_folder:
                after["project_id"] = target_folder          # a work session's chat is filed (§55)
        else:
            after = {"owner": who, "space_id": None, "author": None, "visibility": None}
        rows.append(_row("history", "conversations", c, after))
    conv_ids = set(convs)
    ph, args = _in(conv_ids)
    since = time.time() - _STREAMING_S
    blockers["running_turns"] = len(_q(conns, "history", f"SELECT conversation_id FROM turn_runs WHERE "
                                       f"conversation_id IN ({ph}) AND status='streaming' AND updated_at>?",
                                       (*args, since)))
    for e in _q(conns, "history", f"SELECT id, status FROM memory_episodes WHERE conversation_id IN ({ph}) "
                "AND status IN ('open','pending','processing')", args):
        if e["status"] == "processing":
            blockers["busy_memory"] += 1
        else:
            rows.append(_row("history", "memory_episodes", e, {"status": "moved"}))

    for s in sessions:
        who = person_of(s)
        if s["status"] not in _CODE_CLOSED:
            blockers["code_open"] += 1
            if blocked is not None:
                blocked.append(s)
            continue
        if not author_ok(who):
            blockers["foreign_content"] += 1
            continue
        if dst_sid:
            after = {"owner": dst_owner, "space_id": dst_sid, "project_id": pid, "author": who,
                     "visibility": (s.get("visibility") or "project") if src_sid else new_vis,
                     "project_slug": slug}
        else:
            after = {"owner": who, "space_id": None, "project_id": None, "author": None,
                     "visibility": None, "driver": None, "project_slug": None}
        rows.append(_row("code", "code_sessions", s, after))

    # artifacts and follow-ups follow their chat
    conv_after = {r["id"]: r["after"] for r in rows if r["table"] == "conversations"}
    for a in _q(conns, "artifacts", f"SELECT * FROM artifacts WHERE conversation_id IN ({ph})", args):
        if a["conversation_id"] in conv_after:
            rows.append(_row("artifacts", "artifacts", a, {"owner": conv_after[a["conversation_id"]]["owner"],
                                                            "space_id": dst_sid}))
    for f in _q(conns, "followups", f"SELECT * FROM followups WHERE conversation_id IN ({ph})", args):
        if f["state"] == "active":
            blockers["active_followups"] += 1
        elif f["conversation_id"] in conv_after:
            rows.append(_row("followups", "followups", f, {"owner": conv_after[f["conversation_id"]]["owner"],
                                                            "space_id": dst_sid}))
    blockers["pending_approvals"] = len(_q(conns, "approvals", f"SELECT id FROM approvals WHERE "
                                           f"conversation_id IN ({ph}) AND status='pending'", args))

    # schedules bound to the project (work) or writing into its chats
    if src_sid:
        sch = _q(conns, "schedules", f"SELECT * FROM schedules WHERE owner=? AND space_id=? AND "
                 f"(project_id=? OR conversation_id IN ({ph}))", (src_owner, src_sid, pid, *args))
    else:
        sch = _q(conns, "schedules", f"SELECT * FROM schedules WHERE owner=? AND space_id IS NULL AND "
                 f"conversation_id IN ({ph})", (src_owner, *args))
    for s in sch:
        who = person_of(s, "run_as")
        if _q(conns, "schedules", "SELECT id FROM schedule_runs WHERE schedule_id=? AND status IN "
              "('queued','running')", (s["id"],)):
            blockers["running_schedules"] += 1
            continue
        if not author_ok(who):
            blockers["foreign_content"] += 1
            continue
        if dst_sid:
            after = {"owner": dst_owner, "space_id": dst_sid, "project_id": pid, "run_as": who}
        else:
            after = {"owner": who, "space_id": None, "project_id": None, "run_as": None}
        # the stored principal is rebuilt for the new space at commit (`principals`)
        after["principal"] = None
        rows.append(_row("schedules", "schedules", s, after))

    rows = _restore(rows, previous, conns)
    counts = {"chat_folders": sum(1 for r in rows if r["table"] == "projects"),
              "chats": sum(1 for r in rows if r["table"] == "conversations"),
              "chats_shared": sum(1 for r in rows if r["table"] == "conversations"
                                  and r["after"].get("visibility") == "project"),
              "chats_private": sum(1 for r in rows if r["table"] == "conversations"
                                   and r["after"].get("visibility") == "private"),
              "code_sessions": sum(1 for r in rows if r["table"] == "code_sessions"),
              "artifacts": sum(1 for r in rows if r["table"] == "artifacts"),
              "schedules": sum(1 for r in rows if r["table"] == "schedules"),
              "followups": sum(1 for r in rows if r["table"] == "followups"),
              "memory_episodes_closed": sum(1 for r in rows if r["table"] == "memory_episodes")}
    return rows, counts, blockers


def _restore(rows: List[Dict[str, Any]], previous: Optional[List[Dict[str, Any]]],
             conns) -> List[Dict[str, Any]]:
    """The way back: a row the reversed move changed, still as that move
    left it, gets back exactly what it had before."""
    if not previous:
        return rows
    prev = {(p["store"], p["table"], p["id"]): p for p in previous}
    out = []
    for r in rows:
        p = prev.get((r["store"], r["table"], r["id"]))
        if p is not None and r["table"] != "memory_episodes":
            cols = list(p["after"])
            cur = _q(conns, r["store"], f"SELECT {', '.join(cols)} FROM {r['table']} WHERE id=?", (r["id"],))
            if cur and all(cur[0].get(k) == p["after"][k] for k in cols if k != "principal"):
                after = dict(p["before"])
                if "principal" in r["after"]:
                    after["principal"] = p["before"].get("principal")
                r = {**r, "before": {k: cur[0].get(k) for k in after}, "after": after}
        out.append(r)
    return out


async def principals(rows: List[Dict[str, Any]], pl: Dict[str, Any], me: Any) -> None:
    """The stored principal of each moved schedule, for the space it now
    belongs to (what `principal_snapshot` would store on a new one)."""
    from .schedules import runner as sched_runner
    dst = pl["target"]
    for r in rows:
        if r["table"] != "schedules" or r["after"].get("principal") is not None:
            continue
        sid = r["id"]
        if dst["kind"] == "work":
            p = await spaces.for_person(r["after"]["run_as"], dst["id"], f"schedule:{sid}")
        else:
            p = me
        r["after"]["principal"] = json.dumps(sched_runner.principal_snapshot(p, sid))


def apply_rows(rows: List[Dict[str, Any]],
               conns: Optional[Dict[str, Callable[[], sqlite3.Connection]]] = None) -> int:
    """Each store in one transaction; every statement sets fixed values on a
    fixed id, so running it twice changes nothing."""
    conns = conns or _conns()
    by_store: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_store.setdefault(r["store"], []).append(r)
    n = 0
    for store, items in sorted(by_store.items()):
        c = conns[store]()
        try:
            with c:
                for r in items:
                    cols = list(r["after"])
                    c.execute(f"UPDATE {r['table']} SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?",
                              (*[r["after"][k] for k in cols], r["id"]))
                    n += 1
        finally:
            c.close()
    return n


# ── agentmemory: counted when reachable, never moved ────────────────────────

async def agent_sessions(pl: Dict[str, Any], person: str) -> Optional[int]:
    """Sessions of the person's agent namespace whose project folder is this
    project's (ERI Code's own agentmemory client: `CODE_AGENTMEMORY_URL`, the
    owner's token, so only for an ERI Code owner). None = not reachable."""
    from .code import memory as code_memory
    from .code import service as code_svc
    c = code_memory.cfg()
    if not c["agentmemory_url"] or person not in (code_svc.cfg().get("owners") or ()):
        return None
    headers = {"Authorization": f"Bearer {c['agentmemory_token']}"} if c["agentmemory_token"] else {}
    try:
        r = await http.client().get(f"{c['agentmemory_url']}/agentmemory/sessions", headers=headers,
                                    timeout=c["timeout"])
        if r.status_code != 200:
            return None
        d = r.json()
    except (httpx.HTTPError, ValueError):
        return None
    items = d.get("sessions") if isinstance(d, dict) else d
    names = _names(pl)
    return sum(1 for s in (items or []) if isinstance(s, dict)
               and posixpath.basename(str(s.get("project") or s.get("cwd") or "").rstrip("/")).lower()
               in names)


# ── eri-brain-api, as the person (error codes preserved) ─────────────────────────

class _Upstream(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


async def _mem0(space_id: str, project_id: str, person: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    from . import brain
    url = (f"{settings().mem0_api}/v1/internal/spaces/{quote(space_id, safe=':')}/projects/"
           f"{quote(project_id, safe='')}/move")
    try:
        r = await http.client().post(url, params={"as_user": person}, json=payload,
                                     headers=brain._h(), timeout=60)
    except httpx.TimeoutException:
        raise _Upstream(504, "upstream.timeout", "timeout calling eri-brain-api")
    except httpx.HTTPError as e:
        raise _Upstream(502, "upstream.unreachable", type(e).__name__)
    if r.status_code >= 400:
        code = r.headers.get("X-Error-Code") or f"upstream.{r.status_code}"
        try:
            d = r.json()
            msg = d.get("detail") if isinstance(d.get("detail"), str) else code
        except ValueError:
            msg = code
        raise _Upstream(502 if r.status_code >= 500 else r.status_code, code, str(msg)[:300])
    return r.json()


def _fail(status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None) -> JSONResponse:
    return JSONResponse({**body(code, message), **(extra or {})}, status_code=status,
                        headers={"X-Error-Code": code})


def plan_id(pl: Dict[str, Any], counts: Dict[str, Any], share_chats: bool) -> str:
    raw = json.dumps({"p": pl["project"]["id"], "s": pl["source"]["id"], "t": pl["target"]["id"],
                      "share": bool(share_chats), "c": counts}, sort_keys=True)
    return "pl_" + hashlib.sha256(raw.encode()).hexdigest()[:24]


def summary(pl: Dict[str, Any], counts: Dict[str, Any], blockers: Dict[str, int],
            share_chats: bool, agent: Optional[int],
            code_open_sessions: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    c = {**pl["counts"], **counts, "agent_memory_sessions": agent}
    out = {"project": pl["project"], "source": pl["source"], "target": pl["target"],
           "counts": c, "blockers": {k: v for k, v in blockers.items() if v},
           "options": {"share_chats": bool(share_chats)},
           "pending": pl.get("pending"), "reverses": pl.get("reverses"),
           "plan_id": plan_id(pl, {k: v for k, v in c.items() if k != "agent_memory_sessions"},
                              share_chats)}
    if code_open_sessions:
        # listed in both the dry-run preview and the 409 `move.blocked` body
        # (both built here), so the person can see WHAT is stuck without a
        # second call (SPEC §129)
        out["code_open_sessions"] = [{"id": s["id"], "title": s.get("title") or "",
                                      "status": s["status"], "closeable": s["status"] in _CODE_CLOSEABLE}
                                     for s in code_open_sessions]
    return out


# ── the route ───────────────────────────────────────────────────────────────

class MoveIn(BaseModel):
    target_space_id: str = Field(min_length=3, max_length=80)
    dry_run: bool = True
    share_chats: bool = False
    plan_id: Optional[str] = Field(default=None, max_length=80)
    # SPEC §129: close every closeable (idle/error) blocking ERI Code
    # session before checking blockers again, instead of just refusing
    close_idle: bool = False


async def _close_idle(blocked: List[Dict[str, Any]]) -> set:
    """Closes every closeable (`idle`/`error`) session in `blocked`, with the
    same effect as `POST /v1/code/sessions/{id}/finish {action:"keep",
    keep_worktree:true}`: branch and worktree are kept, only the session
    itself ends (SPEC §129). A runner failure on one session leaves that
    session blocking and does not stop the others; returns the ids actually
    closed."""
    from .code import service as code_svc
    done: set = set()
    for s in blocked:
        if s["status"] not in _CODE_CLOSEABLE:
            continue
        try:
            await code_svc.close_keep(s["id"], s)
        except Exception:  # noqa: BLE001 - left blocking, the move answers 409 as today
            continue
        done.add(s["id"])
    return done


async def _person(request: Request):
    """The PERSON, whatever space the client has active: moving is decided by
    the memberships of both spaces, not by the active one."""
    from . import auth
    p = await auth._person_from_headers(request.headers)
    if p is None:
        raise ApiError(401, "auth.missing", "missing or malformed bearer token (sbmcp_*)")
    if p.unrestricted:
        raise ApiError(403, "move.person_only", "a project is moved by a person")
    return p


@router.post("/v1/spaces/{space_id}/projects/{project_id}/move")
async def move_project(space_id: str, project_id: str, req: MoveIn, request: Request):
    if not spaces.enabled():
        raise ApiError(404, "spaces.disabled", "spaces are not enabled on this server")
    me = await _person(request)
    person = me.user_id
    lock = _locks.setdefault(project_id, asyncio.Lock())
    async with lock:
        try:
            return await _run(space_id, project_id, req, me, person)
        except _Upstream as e:
            return _fail(e.status, e.code, e.message)


async def _run(space_id: str, project_id: str, req: MoveIn, me: Any, person: str):
    base = {"target_space_id": req.target_space_id}
    pl = await _mem0(space_id, project_id, person, {**base, "phase": "plan"})
    pending = pl.get("pending")
    share = bool(((pending or {}).get("options") or {}).get("share_chats")) if pending else req.share_chats
    if pending:
        base = {"target_space_id": pending["target_space_id"]}
    saved = saved_rows(pending["id"]) if pending else None
    previous = saved_rows(pl["reverses"]) if pl.get("reverses") else None
    blocked: List[Dict[str, Any]] = []
    if saved is not None:
        rows = saved
        counts = _counts_of(saved)
        blockers: Dict[str, int] = {}
    else:
        rows, counts, blockers = await asyncio.to_thread(collect, pl, person, share, previous, None, blocked)
    agent = await agent_sessions(pl, person)
    out = summary(pl, counts, blockers, share, agent, blocked)
    if req.dry_run:
        return {"dry_run": True, **out}

    # close_idle (SPEC §129): close the closeable sessions, then recollect.
    # The plan_id check below must still pass against what the PERSON'S
    # preview showed — closing an idle/error session only turns an until-now
    # SKIPPED blocker into a normal moved row, it does not change anything
    # about the chats/schedules/etc. the person already saw and approved, so
    # we keep validating against the pre-close plan_id rather than the
    # recomputed one (which would always differ and spuriously answer
    # `move.plan_changed` on every successful close_idle).
    pre_close_plan_id = out["plan_id"]
    # nothing is closed unless closing is enough to move: the preview is still
    # current, and the only blockers are sessions that may all be closed
    can_close = (req.close_idle and saved is None and blockers.get("code_open")
                 and set(out["blockers"]) == {"code_open"}
                 and all(s["status"] in _CODE_CLOSEABLE for s in blocked)
                 and (pending or req.plan_id == pre_close_plan_id))
    if can_close:
        closed_ids = await _close_idle(blocked)
        if closed_ids:
            blocked = []
            rows, counts, blockers = await asyncio.to_thread(collect, pl, person, share, previous, None, blocked)
            agent = await agent_sessions(pl, person)
            out = summary(pl, counts, blockers, share, agent, blocked)
            out["plan_id"] = pre_close_plan_id

    if out["blockers"]:
        if pending and pending.get("status") == "started" and saved is None:
            # nothing was applied for it: drop it, the person fixes what blocks
            await _mem0(space_id, project_id, person, {**base, "phase": "cancel",
                                                        "move_id": pending["id"]})
        return _fail(409, "move.blocked", "something keeps this project where it is",
                     {"move": {"dry_run": False, **out}})
    if not pending and req.plan_id != out["plan_id"]:
        return _fail(409, "move.plan_changed", "the project changed since the preview: check it again",
                     {"move": {"dry_run": True, **out}})

    b = await _mem0(space_id, project_id, person, {**base, "phase": "begin", "plan_id": out["plan_id"],
                                                    "options": {"share_chats": share}})
    mv = b["move"]
    if saved is None:
        saved = saved_rows(mv["id"])
    if saved is None:
        await principals(rows, pl, me)
        await asyncio.to_thread(save_rows, mv["id"], pl, person, rows, counts)
        saved = rows
    if mv["status"] == "started":
        mv = (await _mem0(space_id, project_id, person, {**base, "phase": "apply",
                                                          "move_id": mv["id"]}))["move"]
    n = await asyncio.to_thread(apply_rows, saved)
    await asyncio.to_thread(mark, mv["id"], "applied")
    f = await _mem0(space_id, project_id, person, {**base, "phase": "finish", "move_id": mv["id"],
                                                    "assist": {**counts, "rows": n}})
    await asyncio.to_thread(mark, mv["id"], "done")
    _forget_caches()
    return {"dry_run": False, **out, "move": {k: f["move"].get(k) for k in
                                              ("id", "status", "reverse_of", "finished_at")}}


def _counts_of(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    t = [r["table"] for r in rows]
    vis = [r["after"].get("visibility") for r in rows if r["table"] == "conversations"]
    return {"chat_folders": t.count("projects"), "chats": t.count("conversations"),
            "chats_shared": vis.count("project"), "chats_private": vis.count("private"),
            "code_sessions": t.count("code_sessions"), "artifacts": t.count("artifacts"),
            "schedules": t.count("schedules"), "followups": t.count("followups"),
            "memory_episodes_closed": t.count("memory_episodes")}


def _forget_caches() -> None:
    """The project changed space: brain-assist's 60 s view of the spaces
    (project ids of a context) is dropped at once."""
    spaces.reset_cache()
    from . import project_spaces
    project_spaces.reset()
