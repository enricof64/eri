# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Code in brain-assist: the bridge to code-runner (SPEC §25).

brain-assist never runs code and never holds Docker. It owns what it owns for
chat: who may use Code (`CODE_OWNERS`, never an unrestricted token), the
conversation in the history (category `code`), phone approvals (SPEC §15,
kind `code`), notifications, and the model registry (§25.4).

Per active session a WATCHER task follows the runner's event stream (from the
last seq seen, so a restart resumes where it stopped) and:
- `approval_pending` -> `approvals.create_custom(kind="code")`: push with
  Approve/Deny, biometric unlock, nonce, TTL; the decision goes back to the
  runner (`EXECUTORS["code"]` on approve, `DENY_HANDLERS["code"]` on deny);
- `done` -> assistant message in the conversation (text + the step timeline)
  and `notify()` when no client is attached (background-safe);
- `finished` / `status` -> local status.
The watcher stops when the session is idle again and restarts on the next
message: an idle session costs nothing (a `done` with `more: true` means a
queued follow-up runs next: the watcher keeps going).

P3 (SPEC §25.14): project context before a session (`memory.py`), summary to
the coding journal after it, paid-model spend per session (§25.15), richer
notifications, stale-worktree maintenance through the runner.

Session modes (SPEC §25.16): `session_mode` classic|plan|task|auto is the
runner's business (policy, OpenSpec pipeline, Auto caps); here: the column,
the review/mode endpoints, a push when a plan is ready for review (nobody
attached) and plan-aware end-of-run notifications (a stop on an Auto cap is
always pushed).

Work spaces (SPEC §55): in a work space ERI Code opens by SPACE ROLE
(`require_code`, `spaces.SpaceContext.code`) on a project's primary repo
(`work.py`). The row's `owner` is the work scope (as every work row, §54);
the person who started it is `author`, the one who drove the latest run
`driver` — the phone approvals and the pushes go to that PERSON, with the
space. A session is `project` (every project member with ERI Code there
reads, continues and acts in it) or `private` (its author's). Work that runs
later re-checks the membership (`acting`): a person who left, or lost ERI
Code in the project, stops the run (`space.member_gone`).
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import os
import sqlite3
import time
from dataclasses import replace
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from .. import approvals, authz, http, notify, steps as _steps
from ..auth import Principal
from ..errors import ApiError
from .texts import TEXTS, t

log = logging.getLogger("brain-assist.code")
TOOL_APPROVAL_S = 120.0       # a tool call's approval (the runner waits 150 s)

ACTIVE = ("queued", "running", "waiting_approval")
CLOSED = ("finished", "discarded", "denied", "deleted")
# keys of the `approvals` map that are not runner request ids: the phone
# approval that starts a direct session, the draft PR, the new-repo publish,
# host access
SESSION_APPROVALS = ("start", "pr", "publish", "host_access")


# ── configuration ───────────────────────────────────────────────────────────

def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def cfg() -> Dict[str, Any]:
    e = os.environ
    return {"url": e.get("CODE_RUNNER_URL", "").rstrip("/"),
            "token": _read(e.get("CODE_RUNNER_TOKEN_FILE", "")) or e.get("CODE_RUNNER_TOKEN", ""),
            # authz (SPEC §39.5): an explicit list, nobody by default
            "owners": authz.owners("CODE_OWNERS", default_primary=False),
            # which CLIENTS of an owner may drive ERI Code (finding 18): token
            # names or web identities, fnmatch patterns; empty = the defaults
            # of `client_patterns()`
            "token_names": tuple(x.strip() for x in e.get("CODE_TOKEN_NAMES", "").split(",") if x.strip()),
            "store": e.get("CODE_STORE", "/data/code_sessions.sqlite"),
            "priority_token": _read(e.get("CODE_PRIORITY_TOKEN_FILE", "")) or e.get("CODE_PRIORITY_TOKEN", ""),
            "watch": e.get("CODE_WATCH", "1") not in ("0", "false", "no")}


def assistant() -> str:
    from ..config import assistant_name
    return assistant_name()


def client_patterns(c: Dict[str, Any]) -> Tuple[str, ...]:
    """Token names allowed to use ERI Code. `CODE_TOKEN_NAMES` when set;
    otherwise, for every owner `o`, the owner's own apps and web chat:
    `app-o`, `app-o-*` (tokens minted by the dashboard's «Collega app»), `eri-chat-o*`
    (the ERI Chat app), `eri-cli-o-*` (the `eri` CLI, SPEC §93) and `web:o` (the
    dashboard chat behind the OIDC proxy)."""
    if c.get("token_names"):
        return tuple(c["token_names"])
    out: List[str] = []
    for o in c.get("owners") or ():
        out += [f"app-{o}", f"app-{o}-*", f"eri-chat-{o}", f"eri-chat-{o}-*", f"eri-cli-{o}-*", f"web:{o}"]
    return tuple(out)


def client_allowed(p: Principal, c: Dict[str, Any]) -> bool:
    name = (p.token_name or "").strip()
    return bool(name) and any(fnmatch.fnmatchcase(name, pat) for pat in client_patterns(c))


def person_patterns(who: str, c: Dict[str, Any]) -> Tuple[str, ...]:
    """The clients of a person allowed to drive ERI Code in a work space:
    `CODE_TOKEN_NAMES` when set, else the person's own apps and web chat
    (same defaults as `client_patterns` for an owner)."""
    if c.get("token_names"):
        return tuple(c["token_names"])
    return (f"app-{who}", f"app-{who}-*", f"eri-chat-{who}", f"eri-chat-{who}-*", f"eri-cli-{who}-*", f"web:{who}")


def require_code(p: Principal) -> Dict[str, Any]:
    """Who may use ERI Code for this request. Personal space: the owner, from
    the owner's own clients (`require_owner`, unchanged). Work space (SPEC
    §55): by space role instead of `CODE_OWNERS` — an owner or admin, or a
    member with the `code` flag — from the PERSON's own clients."""
    sp = getattr(p, "space", None)
    if sp is None:
        return require_owner(p)
    from .. import spaces
    c = cfg()
    if not c["url"] or not c["token"]:
        raise ApiError(503, "code.not_configured", "ERI Code is not configured on this server")
    if p.unrestricted or not sp.code:
        raise ApiError(403, "code.space_forbidden",
                       "ERI Code in this space needs the code permission (ask a space admin)")
    name = (p.token_name or "").strip()
    if not name or not any(fnmatch.fnmatchcase(name, pat)
                           for pat in person_patterns(spaces.person(p), c)):
        log.warning("ERI Code refused to token %r in space %s (not the person's client)", name, sp.id)
        raise ApiError(403, "code.client_forbidden",
                       "ERI Code is not enabled for this client (CODE_TOKEN_NAMES)")
    return c


def personal_only(p: Principal) -> None:
    """Install-wide maintenance stays the owner's, from the personal space."""
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "code.personal_only", "available in the personal space only")


def require_owner(p: Principal) -> Dict[str, Any]:
    """ERI Code is the owner's, and only from the owner's own clients: the
    user check alone let ANY token scoped to the owner (an MCP server's, a
    cron's, a proxy's) drive a session with host tools (multi-user audit
    2026-10-11, finding 18)."""
    c = cfg()
    if not c["url"] or not c["token"] or not c["owners"]:
        raise ApiError(503, "code.not_configured", "ERI Code is not configured on this server")
    if p.unrestricted or p.user_id not in c["owners"]:
        raise ApiError(403, "code.forbidden", "ERI Code is reserved to the owner")
    if not client_allowed(p, c):
        log.warning("ERI Code refused to token %r of %s (not in CODE_TOKEN_NAMES)", p.token_name, p.user_id)
        raise ApiError(403, "code.client_forbidden",
                       "ERI Code is not enabled for this client (CODE_TOKEN_NAMES)")
    return c


# ── runner client ───────────────────────────────────────────────────────────

class RunnerError(ApiError):
    pass


async def runner(method: str, path: str, json_body: Any = None, params: Optional[Dict[str, Any]] = None,
                 timeout: float = 60.0) -> Any:
    c = cfg()
    try:
        r = await http.client().request(method, f"{c['url']}{path}", json=json_body, params=params,
                                        headers={"Authorization": f"Bearer {c['token']}"}, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        err = (data or {}).get("error") or {}
        status = r.status_code if r.status_code in (403, 404, 409, 422, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    return data


async def runner_bytes(method: str, path: str, content: bytes,
                       headers: Optional[Dict[str, str]] = None, timeout: float = 120.0) -> Any:
    """Like [runner] but with a raw body (the phone's file uploads, SPEC §25.18)."""
    c = cfg()
    h = {"Authorization": f"Bearer {c['token']}"}
    h.update(headers or {})
    try:
        r = await http.client().request(method, f"{c['url']}{path}", content=content, headers=h,
                                         timeout=timeout)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        err = (data or {}).get("error") or {}
        status = r.status_code if r.status_code in (403, 404, 409, 413, 422, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    return data


async def runner_file(path: str) -> Response:
    """One of a session's uploaded files, back to the phone (SPEC §25.18)."""
    c = cfg()
    try:
        r = await http.client().get(f"{c['url']}{path}",
                                    headers={"Authorization": f"Bearer {c['token']}"}, timeout=60)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    if r.status_code >= 400:
        err: Dict[str, Any] = {}
        try:
            err = (r.json() or {}).get("error") or {}
        except ValueError:
            pass
        status = r.status_code if r.status_code in (404, 413, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    return Response(content=r.content,
                    media_type=r.headers.get("content-type", "application/octet-stream"))


# headers of a shared file passed through to the client (SPEC §137)
STREAM_HEADERS = ("content-type", "content-length", "content-disposition", "x-content-sha256",
                  "x-content-type-options", "content-security-policy", "cache-control")


async def runner_stream(path: str, params: Optional[Dict[str, Any]] = None) -> StreamingResponse:
    """A file of the runner (one the agent shared, SPEC §137, or one of the
    file browser, §147), streamed chunk by chunk: a 300 MB APK never sits in
    memory here."""
    c = cfg()
    client = http.client()
    try:
        req = client.build_request("GET", f"{c['url']}{path}", params=params,
                                   headers={"Authorization": f"Bearer {c['token']}"})
        r = await client.send(req, stream=True)
    except Exception as e:  # noqa: BLE001
        raise RunnerError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    if r.status_code >= 400:
        err: Dict[str, Any] = {}
        try:
            await r.aread()
            err = (r.json() or {}).get("error") or {}
        except Exception:  # noqa: BLE001
            pass
        finally:
            await r.aclose()
        status = r.status_code if r.status_code in (403, 404, 413, 415, 422, 503) else 502
        raise RunnerError(status, err.get("code") or "code.runner_error",
                          err.get("message") or f"runner HTTP {r.status_code}")
    headers = {k: r.headers[k] for k in STREAM_HEADERS if k in r.headers and k != "content-type"}
    headers.setdefault("x-content-type-options", "nosniff")
    return StreamingResponse(r.aiter_bytes(), status_code=200, headers=headers,
                             media_type=r.headers.get("content-type", "application/octet-stream"),
                             background=BackgroundTask(r.aclose))


async def runner_events(sid: str, after: int, keepalive: bool = False) -> AsyncIterator[Dict[str, Any]]:
    """The runner's SSE stream of a session, from seq `after`. With `keepalive`
    the runner's idle pings come through as `{}` (a client stream forwards them,
    so a proxy never closes a quiet connection)."""
    c = cfg()
    async with http.client().stream("GET", f"{c['url']}/sessions/{sid}/events", params={"after": after},
                                    headers={"Authorization": f"Bearer {c['token']}"},
                                    timeout=None) as r:
        if r.status_code != 200:
            raise RunnerError(502, "code.runner_error", f"runner events HTTP {r.status_code}")
        async for line in r.aiter_lines():
            if keepalive and line.startswith(": ping"):
                yield {}
            elif line.startswith("data: "):
                try:
                    yield json.loads(line[6:])
                except ValueError:
                    continue


# ── store ───────────────────────────────────────────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS code_sessions (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, principal TEXT NOT NULL, conversation_id TEXT,
  mode TEXT NOT NULL, path TEXT, title TEXT, model TEXT, planner_model TEXT, status TEXT NOT NULL,
  created REAL NOT NULL, updated REAL NOT NULL, last_seq INTEGER NOT NULL DEFAULT 0,
  approvals TEXT NOT NULL DEFAULT '{}', start_request TEXT, pr_url TEXT, branch TEXT)"""
# P3 columns, added to older stores on open
_COLUMNS = {"summary": "TEXT", "paid": "INTEGER NOT NULL DEFAULT 0", "paid_recorded": "TEXT",
            # session modes (SPEC §25.16)
            "session_mode": "TEXT NOT NULL DEFAULT 'classic'", "code_mode": "TEXT NOT NULL DEFAULT 'classic'", "plan_state": "TEXT",
            # SPEC §28.5: created without a task — {mode, path, graph_repo} for the
            # project context of its first message; NULL once that message is sent
            "first_context": "TEXT",
            # SPEC §54.5: the WORK space, brain project and ticket of a session
            # (NULL = personal, as before). ERI Code itself stays the owner's
            # in the personal space until Phase 1 PR 8 opens it to spaces.
            "space_id": "TEXT", "project_id": "TEXT", "ticket_id": "TEXT",
            # SPEC §55: the PERSON who started a work session, its visibility
            # (`project` | `private`), who drove its latest run (approvals and
            # pushes go there) and the project's slug (its coding journal)
            "author": "TEXT", "visibility": "TEXT", "driver": "TEXT", "project_slug": "TEXT",
            # PR status cache: compact JSON {number,url,state,draft,merged,mergeable_state,ci:{state,total,passed,failed,pending},merge_ready,checked_at}
            "pr_status": "TEXT",
            # SPEC §147: artifacts sent to the session with «Manda a ERI Code» (JSON list of ids),
            # readable by its read_artifact tool while the person may see them
            "artifacts": "TEXT",
            # SPEC §193: the advisor — the API model the person picked, and whether it is on (the model stays
            # chosen while it is off, so turning it back on is one tap)
            "advisor_model": "TEXT", "advisor_on": "INTEGER NOT NULL DEFAULT 0"}


def _db() -> sqlite3.Connection:
    path = cfg()["store"]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute(_SCHEMA)
    have = {r["name"] for r in c.execute("PRAGMA table_info(code_sessions)").fetchall()}
    for col, decl in _COLUMNS.items():
        if col not in have:
            c.execute(f"ALTER TABLE code_sessions ADD COLUMN {col} {decl}")
    # Migration: map old session_mode to code_mode
    if "code_mode" in have:
        with c:
            c.execute("UPDATE code_sessions SET code_mode='semi_auto' WHERE session_mode='auto' AND code_mode='classic'")
            c.execute("UPDATE code_sessions SET code_mode='plan' WHERE session_mode IN ('plan','task') AND code_mode='classic'")
    return c


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        with c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def row(sid: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM code_sessions WHERE id=?", (sid,))
    return r[0] if r else None


def update(sid: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    _q(f"UPDATE code_sessions SET {cols} WHERE id=?", (*fields.values(), sid))


def sees(r: Optional[Dict[str, Any]], p: Principal) -> bool:
    """May `p` see (and so continue and act in) this session? Personal: its
    owner, as before. Work space (SPEC §55, the chat rule of §54.2): a
    `project` session every member with ERI Code in its project, a `private`
    one its author only."""
    from .. import spaces
    if r is None or r["owner"] != p.user_id or r["status"] == "deleted":
        return False
    sp = getattr(p, "space", None)
    if (r.get("space_id") or None) != (sp.id if sp is not None else None):
        return False
    if sp is None:
        return True
    if not sp.code_in(r.get("project_id")):
        return False
    return r.get("visibility") != "private" or r.get("author") == spaces.person(p)


def owned(sid: str, p: Principal) -> Dict[str, Any]:
    if sid.startswith("cli-"):
        # a mirrored `eri` CLI session (cli_sync.py): read-only, nothing to drive (no runner behind it)
        raise ApiError(409, "code.read_only", "this session runs in a terminal and is mirrored read-only")
    r = row(sid)
    if not sees(r, p):
        raise ApiError(404, "code.not_found", "no such Code session")
    return r  # type: ignore[return-value]


def can_manage(r: Dict[str, Any], p: Principal) -> bool:
    """Delete it, change its visibility: its author or an owner/admin of the
    space (personal: the owner, as before)."""
    from .. import spaces
    if getattr(p, "space", None) is None:
        return True
    return spaces.manager(p) or r.get("author") in (None, "", spaces.person(p))


def drive(r: Dict[str, Any], p: Principal) -> None:
    """A member sent a message / resumed / reviewed: the next run's approvals
    and pushes go to them (SPEC §55)."""
    from .. import spaces
    if r.get("space_id"):
        who = spaces.person(p)
        if who and who != r.get("driver"):
            update(r["id"], driver=who)
            r["driver"] = who


def driver_fields(r: Dict[str, Any], p: Optional[Principal]) -> Dict[str, Any]:
    """SPEC §143: the runner's view of who drives a work session and whether
    they are an owner/admin of the space (the server tools on request)."""
    from .. import spaces
    if p is None or not r.get("space_id") or getattr(p, "space", None) is None:
        return {}
    who = spaces.person(p)
    return {"driver": who, "driver_manager": spaces.manager(p)} if who else {}


def payer(r: Dict[str, Any]) -> str:
    """Whose paid-model spend a session is (the person, in a work space)."""
    return r.get("author") or r["owner"]


GONE = ("space.member_gone", "code.permission_gone")


async def acting(r: Dict[str, Any]) -> Principal:
    """The principal later work of the session runs as. Personal: the stored
    one. Work space: the person who drove the latest run, in the space, with
    the membership asked to mem0-api NOW (SPEC §55): `space.member_gone` once
    they left, `code.permission_gone` once they cannot use ERI Code in the
    project any more."""
    from .. import spaces
    p = principal_of(r)
    if not r.get("space_id"):
        return p
    who = r.get("driver") or r.get("author") or p.speaker
    p = await spaces.recheck(replace(p, speaker=who))
    if not p.space.code_in(r.get("project_id")):
        raise ApiError(403, "code.permission_gone", "no longer allowed to use ERI Code in this project")
    return p


def _conversation_live(r: Dict[str, Any]) -> bool:
    """SPEC §74: a session whose chat is in the trash (or purged) is not listed; restoring the chat brings it back."""
    cid = r.get("conversation_id")
    if not cid:
        return True
    from ..history import service as history
    try:
        return history.store().get_conversation(cid) is not None
    except Exception:  # noqa: BLE001 - the history never hides a session by mistake
        return True


def list_visible(p: Principal, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    """The sessions `p` sees in the active space (personal: `list_rows`)."""
    from .. import spaces
    sid = spaces.space_id(p)
    if sid is None:
        return [r for r in list_rows(p.user_id, status, 1000, None) if _conversation_live(r)][:limit]
    return [r for r in list_rows(p.user_id, status, 1000, sid) if sees(r, p) and _conversation_live(r)][:limit]


def _principal_json(p: Principal) -> str:
    from .. import spaces
    return json.dumps({"user_id": p.user_id, "scopes": list(p.scopes), "token_name": p.token_name,
                       "declared_scope": p.declared_scope, "unrestricted": p.unrestricted,
                       "display_name": p.display_name, **spaces.dump(p)})


def principal_of(r: Dict[str, Any]) -> Principal:
    from .. import spaces
    d = json.loads(r["principal"])
    p = Principal(d["user_id"], tuple(d["scopes"]), d["token_name"], d.get("declared_scope", ""),
                  bool(d.get("unrestricted")), d.get("display_name", ""))
    return spaces.stub(p, d)


def insert(sid: str, p: Principal, mode: str, path: str, title: str, model: str,
           planner: Optional[str], status: str, conversation_id: Optional[str],
           start_request: Optional[Dict[str, Any]] = None, branch: Optional[str] = None,
           paid: bool = False, session_mode: str = "classic", code_mode: str = "classic",
           project: Optional[Dict[str, Any]] = None, visibility: Optional[str] = None) -> None:
    now = time.time()
    _q("INSERT INTO code_sessions (id, owner, principal, conversation_id, mode, path, title, model, "
       "planner_model, status, created, updated, start_request, branch, paid, session_mode, code_mode) "
       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
       (sid, p.user_id, _principal_json(p), conversation_id, mode, path, title, model, planner, status,
        now, now, json.dumps(start_request) if start_request else None, branch, 1 if paid else 0,
        session_mode, code_mode))
    from .. import spaces
    if spaces.space_id(p):
        who = spaces.person(p)
        update(sid, space_id=spaces.space_id(p), author=who, driver=who,
               visibility=visibility or "project",
               **({"project_id": project["id"], "project_slug": project.get("slug") or None}
                  if project else {}))


def list_rows(owner: str, status: Optional[str] = None, limit: int = 50,
              space_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Sessions of `owner` in the personal space (`space_id` None, as before)
    or in one work space (SPEC §54.5)."""
    sw, sa = ("space_id IS NULL", ()) if space_id is None else ("space_id=?", (space_id,))
    if status:
        return _q(f"SELECT * FROM code_sessions WHERE owner=? AND {sw} AND status=? "
                  "ORDER BY updated DESC LIMIT ?", (owner, *sa, status, limit))
    return _q(f"SELECT * FROM code_sessions WHERE owner=? AND {sw} AND status<>'deleted' "
              "ORDER BY updated DESC LIMIT ?", (owner, *sa, limit))


def public(r: Dict[str, Any], live: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {k: r.get(k) for k in ("id", "conversation_id", "mode", "path", "title", "model",
                                 "planner_model", "status", "created", "updated", "pr_url", "branch",
                                 "plan_state")}
    out["session_mode"] = r.get("session_mode") or "classic"
    out["code_mode"] = r.get("code_mode") or "classic"
    out["deep_link"] = f"brain://code/{r['id']}"
    # runner request id -> phone approval id (GET /v1/app/approvals/{id} has the nonce)
    out["approvals"] = json.loads(r.get("approvals") or "{}")
    out["summary"] = r.get("summary")
    # SPEC §125: what the clients show for the models (name, reasoning; never the alias)
    from . import model_choice
    out["model_info"] = model_choice.describe(r.get("model"))
    out["planner_model_info"] = model_choice.describe(r.get("planner_model"))
    out["paid"] = bool(r.get("paid"))
    out["advisor"] = advisor_view(r)
    out["cost"] = session_cost(r)
    out["awaiting_first_message"] = bool(r.get("first_context"))
    # SPEC §97: the PR status, live or the row's cache (absent = no PR: shape unchanged)
    pr = live.get("pr") if live and live.get("pr") is not None else json.loads(r.get("pr_status") or "null")
    if pr:
        out["pr"] = {k: v for k, v in pr.items() if k != "notified_sha"}
    if r.get("space_id"):              # SPEC §55 (personal rows: shape unchanged)
        out.update({k: r.get(k) for k in ("space_id", "project_id", "ticket_id", "author", "visibility")})
        out["visibility"] = r.get("visibility") or "project"
        if r.get("ticket_id"):
            # SPEC §85: the way back to the ticket ERI works on (the Lavoro shell opens it)
            out["ticket_link"] = f"brain://work/{r['space_id']}/tickets/{r['ticket_id']}"
    if live:
        for k in ("status", "branch", "base", "usage", "last_text", "last_outcome", "pending_approvals",
                  "seq", "error", "commit", "runs", "remotes", "repo", "check", "queue", "budget",
                  "parked", "resumable", "memory", "usage_by_model", "session_mode", "code_mode", "code_modes",
                  "plan_tasks", "plan", "auto", "context_usage", "permission_mode", "permission_modes", "host_tools",
                  # SPEC §90: the live activity line and the access regime of the banner
                  "activity", "full_access", "session_rules",
                  # SPEC §779: the session board's compact line (absent while the board is off)
                  "board",
                  # SPEC §138: internet after a private read (open | guarded | on)
                  "net_access"):
            if k in live:
                out[k] = live[k]
        if r["status"] in CLOSED:
            out["status"] = r["status"]
            out["resumable"] = False
    return out


def session_cost(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Estimated spend of a session on paid models (None = none used)."""
    if not r.get("paid"):
        return None
    from .. import paid_models
    try:
        u = paid_models.usage(payer(r), ref=r["id"])
    except Exception:  # noqa: BLE001
        return None
    return {"amount": u["total"]["amount"], "currency": u["total"]["currency"], "estimated": True}


def record_paid(r: Dict[str, Any], usage_by_model: Dict[str, Dict[str, Any]]) -> None:
    """Store the paid-model tokens of a run (delta since the last record:
    the runner's counters are per session)."""
    if not r.get("paid") or not usage_by_model:
        return
    from .. import model_registry, paid_models
    done = json.loads(r.get("paid_recorded") or "{}")
    for model, u in usage_by_model.items():
        if not model_registry.is_paid(model):
            continue
        tin = int(u.get("input") or 0) + int(u.get("cache_read") or 0)
        tout = int(u.get("output") or 0)
        crd = int(u.get("cache_read") or 0)
        prev = done.get(model) or {}
        d_in, d_out = tin - int(prev.get("input") or 0), tout - int(prev.get("output") or 0)
        d_cr = crd - int(prev.get("cache_read") or 0)          # SPEC §373: the runner reports the cache reads
        if d_in > 0 or d_out > 0:
            paid_models.record(payer(r), model, "code", r["id"], max(0, d_in), max(0, d_out),
                               cache_read=min(max(0, d_cr), max(0, d_in)))
        done[model] = {"input": tin, "output": tout, "cache_read": crd}
    update(r["id"], paid_recorded=json.dumps(done))


# ── history (category `code`) ───────────────────────────────────────────────

def _project_folder(st: Any, owner: str, project: Dict[str, Any], space_id: str) -> Optional[str]:
    """The chat folder of a work project (SPEC §54.3), created with the
    project's name when it has none yet: a work session's conversation lives
    in its project (SPEC §55)."""
    pr = st.project_for_brain(owner, project["id"])
    if pr is None:
        try:
            pr = st.create_project(owner, project.get("name") or project.get("slug") or "Progetto",
                                   space_id=space_id, brain_project_id=project["id"])
        except sqlite3.IntegrityError:            # created meanwhile (unique per owner)
            pr = st.project_for_brain(owner, project["id"])
    return pr["id"] if pr else None


def history_start(p: Principal, sid: str, title: str, task: str, meta: Dict[str, Any],
                  project: Optional[Dict[str, Any]] = None,
                  visibility: Optional[str] = None) -> Optional[str]:
    """The session's conversation. Without a task (SPEC §28.5) it starts empty,
    titled after the project; the first message adds the task and the title.
    In a work space (SPEC §55) it is a work chat of the project's folder, with
    the session's visibility and the person as author."""
    from .. import spaces
    from ..history import service as history
    try:
        st = history.store()
        work = {}
        if spaces.space_id(p):
            work = {"space_id": spaces.space_id(p), "author": spaces.person(p),
                    "visibility": visibility or "project",
                    "project_id": _project_folder(st, p.user_id, project, spaces.space_id(p))
                    if project else None}
        conv = st.create_conversation(p.user_id, "code", title=title[:80],
                                      title_source="first_message" if task else "none",
                                      meta={"code_session_id": sid, **meta}, category="code", **work)
        if task:
            st.add_message(conv["id"], "user", task, None, channel="code")
        return conv["id"]
    except Exception:  # noqa: BLE001 - the history never blocks a session
        log.exception("code: conversation not created for %s", sid)
        return None


def conversation_visibility(r: Dict[str, Any], visibility: str) -> None:
    """A work session's conversation follows its visibility (SPEC §55)."""
    cid = r.get("conversation_id")
    if not cid or not r.get("space_id"):
        return
    from ..history import service as history
    try:
        history.store().update_conversation(cid, {"visibility": visibility})
    except Exception:  # noqa: BLE001 - the history never blocks a session
        log.exception("code: visibility of %s not updated", cid)


_CODE_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def _code_att(name: str) -> Dict[str, Any]:
    """One uploaded file in the history's attachments shape (the store keeps
    metadata only; the bytes live in the session's .uploads)."""
    import mimetypes
    ext = os.path.splitext(name)[1].lower()
    return {"name": name, "mime": mimetypes.guess_type(name)[0] or "",
            "size": None, "kind": "image" if ext in _CODE_IMAGE_EXT else "file"}


async def close_keep(sid: str, r: Dict[str, Any], message: str = "") -> Dict[str, Any]:
    """Close a session exactly like `POST /v1/code/sessions/{sid}/finish
    {action:"keep", keep_worktree:true}` — branch and worktree are kept, only
    the session itself ends. Shared by the finish route's own `keep` action
    and a project move's `close_idle` (SPEC §129): closing an `idle`/`error`
    session to unblock a move must never lose work."""
    out = await runner("POST", f"/sessions/{sid}/finish",
                       {"action": "keep", "message": message, "keep_worktree": True}, timeout=180)
    update(sid, status="finished")
    history_add(r.get("conversation_id"), "assistant",
               f"[keep] {out.get('branch') or ''} {out.get('commit') or ''}".strip(),
               {"code": {"finished": out}})
    await closed(row(sid) or r, out)
    return out


def history_add(cid: Optional[str], role: str, content: str, meta: Optional[Dict[str, Any]] = None) -> None:
    if not cid or not content:
        return
    from ..history import service as history
    try:
        st = history.store()
        conv = st.get_conversation(cid)
        if conv is None:
            return
        meta = dict(meta or {})
        atts = meta.pop("attachments", None)      # SPEC §25.18: the store's table, as for voice
        m = st.add_message(cid, role, content, conv.get("current_leaf_id"), channel="code", meta=meta)
        if atts:
            st.add_attachments(m["id"], cid, [_code_att(str(a)) for a in atts])
    except Exception:  # noqa: BLE001
        log.exception("code: history message not added to %s", cid)


def steps_of(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Latest version of each step since the last user message (SPEC §23)."""
    out: Dict[str, Dict[str, Any]] = {}
    for ev in events:
        if ev.get("type") == "user_message":
            out = {}
        elif ev.get("type") == "step":
            st = ev.get("step") or {}
            out[str(st.get("id"))] = st
    return _steps.sanitize(list(out.values()))


# ── watchers ────────────────────────────────────────────────────────────────

WATCHERS: Dict[str, asyncio.Task] = {}
ATTACHED: Dict[str, int] = {}          # session id -> client SSE streams open
_RUN_EVENTS: Dict[str, List[Dict[str, Any]]] = {}
VIEWERS: Dict[str, List[Any]] = {}   # session id -> principals of the open SSE streams that declared view=1 (SPEC §26.3)


def attached(sid: str) -> bool:
    return ATTACHED.get(sid, 0) > 0


def viewers_of(sid: str) -> List[Any]:
    """Principals following session `sid` on screen (SSE with view=1)."""
    return list(VIEWERS.get(sid) or ())


def add_viewer(sid: str, p: Any) -> None:
    VIEWERS.setdefault(sid, []).append(p)


def drop_viewer(sid: str, p: Any) -> None:
    """A viewing stream closed: after a short grace (a reconnect is not
    leaving), the session's approvals shown only on that screen go to
    the phone as a push (SPEC §26.3)."""
    lst = VIEWERS.get(sid)
    if lst is not None:
        for i, q in enumerate(lst):
            if q is p:
                del lst[i]
                break
        if not lst:
            VIEWERS.pop(sid, None)
    from .. import approvals, turns
    grace = turns.notify_grace_seconds()

    async def later() -> None:
        if grace > 0:
            await asyncio.sleep(grace)
        try:
            await approvals.code_viewer_gone(sid)
        except Exception:  # noqa: BLE001
            log.exception("code: deferred approval push for %s", sid)
    try:
        t_ = asyncio.get_running_loop().create_task(later())
        _BG.add(t_)
        t_.add_done_callback(_BG.discard)
    except RuntimeError:
        pass


def watch(sid: str) -> None:
    if not cfg()["watch"]:
        return
    t_ = WATCHERS.get(sid)
    if t_ is not None and not t_.done():
        return
    try:
        WATCHERS[sid] = asyncio.get_running_loop().create_task(_watch(sid))
    except RuntimeError:
        pass


async def stop_watchers() -> None:
    for t_ in list(WATCHERS.values()):
        t_.cancel()
    await asyncio.gather(*WATCHERS.values(), return_exceptions=True)
    WATCHERS.clear()


async def _watch(sid: str) -> None:
    backoff = 1.0
    while True:
        try:
            # inside the try: a SQLite error here used to end the watcher
            r = row(sid)
            if r is None or r["status"] in CLOSED:
                return
            if r.get("space_id"):
                # SPEC §55: running work of a person who left stops here
                try:
                    await acting(r)
                except ApiError as e:
                    if e.code in GONE:
                        await stop_gone(r, e.code)
                        return
                    if e.code == "space.disabled":     # flag off: work rows rest
                        return
                    raise
            async for ev in runner_events(sid, int(r["last_seq"] or 0)):
                backoff = 1.0
                stop = await handle(sid, ev)
                update(sid, last_seq=int(ev.get("seq") or 0))
                if stop:
                    return
        except asyncio.CancelledError:
            raise
        except RunnerError as e:
            if e.code == "session.not_found":
                update(sid, status="deleted")
                return
            log.warning("code watcher %s: %s", sid, e.message)
        except Exception as e:  # noqa: BLE001
            log.warning("code watcher %s: %s", sid, type(e).__name__)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30.0)


def _by_base(usage_by_model: Dict[str, Any]) -> Dict[str, Any]:
    from .model_choice import by_base
    return by_base(usage_by_model)


async def handle(sid: str, ev: Dict[str, Any]) -> bool:
    """Process one runner event; True = the watcher can stop (session idle/closed)."""
    r = row(sid)
    if r is None:
        return True
    typ = ev.get("type")
    buf = _RUN_EVENTS.setdefault(sid, [])
    if typ in ("step", "user_message"):
        buf.append(ev)
    if typ == "status":
        st = ev.get("status")
        if st in ACTIVE or st == "idle":
            update(sid, status=st)
    elif typ == "approval_pending":
        await _ask_phone(r, ev)
    elif typ == "plan":
        await _on_plan(r, ev.get("plan") or {})
    elif typ == "mode":
        if ev.get("code_mode"):
            update(sid, code_mode=ev["code_mode"], session_mode=str(ev.get("session_mode") or "classic"))
        else:
            update(sid, session_mode=str(ev.get("to") or "classic"))
    elif typ == "budget_warning":
        if not attached(sid):
            from .. import spaces
            p = principal_of(r)
            notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
            limit = ev.get("limit") or ""
            remaining = ev.get("remaining")
            unit = ev.get("unit")
            remaining = int(remaining or 0)
            if limit.endswith("_wall"):
                body = t("budget_warning_body_wall", min=max(1, remaining // 60) if unit == "s" else remaining)
            else:
                body = t("budget_warning_body_calls", n=remaining)
            await notify.notify(notify_to, {"title": t("budget_warning_title"), "body": body,
                                           "deep_link": f"brain://code/{sid}"}, category="job",
                               source="eri-code", space=spaces.notify_space(p) if r.get("space_id") else None)
    elif typ == "risky_action":
        # A destructive action ran without approval (Full-auto mode)
        # Push notification and add to pending risky list
        what = str(ev.get("what") or "")
        if not attached(sid):
            from .. import spaces
            p = principal_of(r)
            notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
            await notify.notify(notify_to, {"title": t("risky_action_notification", assistant=assistant(), what=what),
                                           "deep_link": f"brain://code/{sid}"}, category="job",
                               source="eri-code", space=spaces.notify_space(p) if r.get("space_id") else None)
    elif typ == "pr_status":
        # the runner's event already carries the compact status (SPEC §97.4)
        pr_data = ev.get("pr")
        if isinstance(pr_data, dict) and pr_data.get("number"):
            keys = ("number", "url", "state", "draft", "merged", "mergeable_state", "ci", "merge_ready", "checked_at")
            update(sid, pr_status=json.dumps(_keep_notified(sid, {k: pr_data.get(k) for k in keys})))
    elif typ == "merged":
        compact = _compact_pr({"available": True, "pr": {**{k: ev.get(k) for k in ("number", "url", "title")},
                                                         "state": "closed", "merged": True},
                               "merge_ready": False, "checked_at": time.time()})
        if compact:
            update(sid, pr_status=json.dumps(_keep_notified(sid, compact)))
    elif typ == "done":
        # requests the agent no longer waits for (abort, timeout) leave the phone;
        # the session-level ones (start of a direct session, draft PR) stay
        for rid, aid in json.loads(r.get("approvals") or "{}").items():
            if rid not in SESSION_APPROVALS:
                approvals.cancel(aid, "Code run ended")
        try:
            record_paid(r, _by_base(ev.get("usage_by_model") or {}))
        except Exception:  # noqa: BLE001 - accounting never stops the watcher
            log.exception("code: paid usage not recorded for %s", sid)
        if r.get("space_id") and r.get("project_id"):
            try:                           # SPEC §106.3: the project's budget
                from .. import work_budget
                work_budget.record_code_run(r, _by_base(ev.get("usage_by_model") or {}),
                                            float(ev.get("elapsed_s") or 0))
            except Exception:  # noqa: BLE001
                log.exception("code: project usage not recorded for %s", sid)
        stopped = await _on_done(row(sid) or r, ev, buf)
        _RUN_EVENTS.pop(sid, None)
        if stopped:
            return True
        if ev.get("more"):
            update(sid, status="queued")      # a queued follow-up runs next: keep watching
            return False
        update(sid, status="idle")
        return True
    elif typ == "finished":
        update(sid, status="discarded" if ev.get("action") == "discard" else "finished",
               pr_url=ev.get("pr_url"))
        return True
    return False


async def _on_plan(r: Dict[str, Any], plan: Dict[str, Any]) -> None:
    """The runner's plan changed: keep its state; a plan READY FOR REVIEW goes
    to the history (the push follows with the run's `done`)."""
    state = plan.get("state")
    if state == r.get("plan_state"):
        return
    update(r["id"], plan_state=state)
    if state != "proposed":
        return
    history_add(r.get("conversation_id"), "assistant",
                t("plan_ready_body", change=plan.get("change") or "", n=int(plan.get("total") or 0)),
                {"code": {"plan": {k: plan.get(k) for k in ("state", "change", "revision", "done", "total")}}})
    if r.get("ticket_id"):
        # SPEC §85: the plan goes to its ticket (once per revision: once per state change)
        from ..tickets import eri_work
        await eri_work.on_plan(r, plan)


async def on_review(r: Dict[str, Any], action: str, feedback: str, out: Dict[str, Any]) -> Dict[str, Any]:
    """After the runner accepted a review: history, status, watcher."""
    label = {"approve": t("review_approve"), "reject": t("review_reject"), "revise": t("review_revise")}[action]
    history_add(r.get("conversation_id"), "user", label + (f": {feedback.strip()}" if feedback.strip() else ""),
                {"code": {"review": action}})
    if out.get("started"):
        update(r["id"], status="running")
        watch(r["id"])
    elif action == "reject":
        update(r["id"], plan_state="rejected")
    return out


async def _ask_phone(r: Dict[str, Any], ev: Dict[str, Any]) -> None:
    rid = str(ev.get("request_id") or "")
    try:
        p = await acting(r)
    except ApiError as e:
        if e.code not in GONE:
            raise
        # SPEC §55: nobody may approve for a person who left: deny and stop
        await _answer_runner(r["id"], rid, False, "the person is no longer a member")
        await stop_gone(r, e.code)
        return
    # `args` may be multi-line (host_write diff, host_exec command, SPEC §27):
    # the short label keeps its first line, the push body carries it whole
    reason, args = str(ev.get("reason") or "?"), str(ev.get("args") or "")
    advisor_mid = ""
    if ev.get("tool") == ADVISOR_CRASH_TOOL:
        # SPEC §203: «the local model keeps failing, ask an API advisor?» — the model is picked HERE, among the
        # person's own; none = no card, the runner tells the agent
        advisor_mid = advisor_offer_model(p, r)
        if not advisor_mid:
            await _answer_runner(r["id"], rid, False, NO_ADVISOR_MODEL + ": the person has no API model to use")
            return
    # The runner waits CODE_APPROVAL_TIMEOUT_S (150 s) for the answer: a tool
    # approval keeps the old 2-minute life, not the 15 minutes of §26.7, or the
    # phone could approve a call the session already gave up on (2026-10-25).
    life = min(approvals.ttl_s(), TOOL_APPROVAL_S)
    mins = max(1, round(life / 60))
    label = t("label_tool", reason=reason)
    body = t("approval_tool_body", title=r.get("title") or "", args=args, mins=mins)
    card_title = t("approval_tool_title", assistant=assistant(), reason=reason)
    payload: Dict[str, Any] = {"session_id": r["id"], "request_id": rid, "action": "tool"}
    if advisor_mid:
        model = advisor_view({"advisor_model": advisor_mid}).get("label") or advisor_mid
        body = t("approval_advisor_body", title=r.get("title") or "", model=model, mins=mins)
        card_title = t("approval_advisor_title", assistant=assistant(), model=model)
        payload = {**payload, "action": "advisor", "model": advisor_mid}
    if ev.get("net_session"):
        # SPEC §138.2: the exfiltration guard's request; the Code screen also
        # offers «Consenti internet per questa sessione»
        body += " " + t("approval_net_hint")
    try:
        res = await approvals.create_custom(
            p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "tool",
            reason, f"{label}: {args.splitlines()[0] if args else ''}",
            payload, card_title, body, "eri-code",
            open_link=f"brain://code/{r['id']}", expires_in=life)
    except Exception as e:  # noqa: BLE001
        log.exception("code: approval not created")
        res = {"status": "error", "error": type(e).__name__}
    st = res.get("status")
    if st in ("created", "duplicate") and res.get("row"):
        maps = json.loads(r.get("approvals") or "{}")
        maps[rid] = res["row"]["id"]
        update(r["id"], approvals=json.dumps(maps))
        if st == "created":
            # SPEC §144: the chat that started the session learns it waits
            from ..tools import code_task
            await code_task.on_approval(r, reason, args)
        return
    if st == "too_many":
        # SPEC §171: never silent — the agent reads why nothing reached the
        # phone, the session pauses, the person hears it once per window
        await _approval_limited(r, p, rid, res)
        return
    # no phone...: deny now instead of letting the agent wait
    await _answer_runner(r["id"], rid, False, f"approval not possible ({st})")


# SPEC §171: person -> until when the «limit reached» push was already sent;
# session -> until when its run's end is covered by that push
_LIMIT_NOTIFIED: Dict[str, float] = {}
_LIMIT_PUSHED: Dict[str, float] = {}


def limit_pushed(sid: str) -> bool:
    """The session's «approval limit, session paused» push still covers it."""
    return _LIMIT_PUSHED.pop(sid, 0.0) > time.time()


def limit_reason(res: Dict[str, Any]) -> str:
    """The runner's (and the agent's) reason for a `too_many` approval result."""
    n = int(res.get("max") or 0)
    if res.get("limit") == "window":
        mins = max(1, round(float(res.get("window_s") or approvals.WINDOW_S) / 60))
        wait = max(1, round(float(res.get("retry_after_s") or 0) / 60))
        return (f"approval not possible (too_many: the approval rate limit of {n} requests per {mins} min "
                f"was reached; the next one is possible in about {wait} min)")
    return f"approval not possible (too_many: {n} approval requests are already waiting for the person)"


async def _approval_limited(r: Dict[str, Any], p: Principal, rid: str, res: Dict[str, Any]) -> None:
    retry = float(res.get("retry_after_s") or 0) if res.get("limit") == "window" else 0.0
    await _answer_runner(r["id"], rid, False, limit_reason(res), retry_after_s=retry)
    if res.get("limit") != "window":
        return
    from .. import spaces
    notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
    now = time.time()
    _LIMIT_PUSHED[r["id"]] = now + retry      # the run's end needs no push of its own
    if _LIMIT_NOTIFIED.get(notify_to, 0.0) > now:
        return                         # one push per window
    _LIMIT_NOTIFIED[notify_to] = now + retry
    mins = max(1, round(float(res.get("window_s") or approvals.WINDOW_S) / 60))
    try:
        await notify.notify(notify_to, {"title": t("approval_limit_title", assistant=assistant(),
                                                   n=int(res.get("max") or 0), mins=mins),
                                        "body": t("approval_limit_body", title=r.get("title") or "",
                                                  wait=max(1, round(retry / 60))),
                                        "deep_link": f"brain://code/{r['id']}"}, category="job",
                            source="eri-code", **({"space": spaces.notify_space(p)} if r.get("space_id") else {}))
    except Exception:  # noqa: BLE001 - the agent was told already
        log.exception("code: approval-limit notification for %s", r["id"])


async def _answer_runner(sid: str, rid: str, approved: bool, reason: str = "", remember: bool = False,
                         by: str = "", retry_after_s: float = 0.0) -> bool:
    try:
        body: Dict[str, Any] = {"approved": approved, "reason": reason}
        if retry_after_s > 0:
            body["retry_after_s"] = round(retry_after_s, 1)   # SPEC §171: the session pauses until then
        if remember:
            body["remember"] = True
        if by:
            body["by"] = by[:100]           # SPEC §138.2: who allowed internet for the session
        await runner("POST", f"/sessions/{sid}/approvals/{rid}", body)
        return True
    except ApiError as e:
        log.warning("code: approval answer for %s/%s not delivered: %s", sid, rid, e.message)
        return False


async def _on_done(r: Dict[str, Any], ev: Dict[str, Any], buf: List[Dict[str, Any]]) -> bool:
    status = str(ev.get("status") or "error")
    text = str(ev.get("text") or "").strip()
    files = ev.get("files") or []
    body = text or (f"({status})" if status != "ok" else "")
    meta = {"steps": steps_of(buf), "code": {"status": status, "usage": ev.get("usage") or {},
                                             "files": [{k: f.get(k) for k in ("path", "added", "removed",
                                                                              "status")} for f in files[:50]]}}
    if ev.get("error_code"):
        meta["code"]["error_code"] = ev["error_code"]
    if ev.get("plan"):
        meta["code"]["plan"] = {k: ev["plan"].get(k) for k in ("state", "change", "done", "total", "error",
                                                              "archived_as")}
    # Get risky actions from runner's done event
    risky_list = list(ev.get("risky") or [])
    history_add(r.get("conversation_id"), "assistant", body or "(nessuna risposta)", meta)
    # Add risky actions summary if non-empty
    if risky_list:
        risky_lines = []
        for item in risky_list:
            category = str(item.get("category") or "")
            what = str(item.get("what") or "")
            safety = item.get("safety") or {}
            # Get human-readable category label (fallback to the raw category if text not found)
            try:
                category_label = t(f"risky_cat_{category}")
            except KeyError:
                category_label = category
            if safety.get("backup"):
                backup_label = safety.get("backup_tag") or safety.get("backup")
                line = t("risky_action_with_backup", category=category_label, what=what, backup=backup_label)
            elif safety.get("ref"):
                line = t("risky_action_with_snapshot", category=category_label, what=what, ref=safety["ref"])
            else:
                line = t("risky_action_line", category=category_label, what=what)
            risky_lines.append(line)
        risky_summary = t("risky_actions_summary", n=len(risky_list)) + "\n" + "\n".join(risky_lines)
        history_add(r.get("conversation_id"), "assistant", risky_summary,
                   {"code": {"risky": risky_list}})

    if r.get("ticket_id") and not ev.get("more"):
        # SPEC §85: ERI replies in its ticket, once per finished run
        from ..tickets import eri_work
        await eri_work.on_run_done(r, ev)
    # SPEC §144: a session started from the chat reports there (its push replaces this one)
    reported = False
    if not ev.get("more"):
        from ..tools import code_task
        reported = await code_task.on_run_done(r, ev, _last_check(buf))
    if not ev.get("more") and limit_pushed(r["id"]):
        reported = True                # SPEC §171: one push per window, already sent
    if r.get("space_id"):
        return await _on_done_work(r, ev, buf, status, push=not reported)
    # an Auto cap and paused status always reach the phone (the owner let it run unattended)
    if reported or ev.get("more") or (attached(r["id"]) and status not in ("cap", "paused")):
        return False
    await notify.notify(r["owner"], done_notification(r, ev, _last_check(buf)), category="job",
                        source="eri-code")
    return False


async def _on_done_work(r: Dict[str, Any], ev: Dict[str, Any], buf: List[Dict[str, Any]],
                        status: str, push: bool = True) -> bool:
    """End of a run of a work session: the push goes to the PERSON who drove
    it, with the space (never the work scope, never WhatsApp). A person who
    left gets nothing, and a queued follow-up of theirs does not run.
    True = the session was stopped."""
    from .. import spaces
    try:
        p = await acting(r)
    except ApiError as e:
        if e.code not in GONE:
            log.warning("code: %s not pushed (%s)", r["id"], e.code)
            return False
        if ev.get("more"):
            await stop_gone(r, e.code)
            return True
        return False
    if not push or ev.get("more") or (attached(r["id"]) and status not in ("cap", "paused")):
        return False
    await notify.notify(spaces.person(p), done_notification(r, ev, _last_check(buf)), category="job",
                        source="eri-code", space=spaces.notify_space(p))
    return False


async def stop_gone(r: Dict[str, Any], why: str) -> None:
    """SPEC §55: the person driving a work session left the space (or lost
    ERI Code in the project): their pending approvals go, the run stops, the
    conversation says so. The session stays the project's: another member
    can resume it."""
    who = r.get("driver") or r.get("author") or "?"
    log.info("code: %s stopped, %s (%s)", r["id"], why, who)
    for rid, aid in json.loads(r.get("approvals") or "{}").items():
        if rid not in SESSION_APPROVALS:
            approvals.cancel(aid, "member gone")
    try:
        await runner("POST", f"/sessions/{r['id']}/abort")
    except ApiError as e:
        log.warning("code: abort of %s failed (%s)", r["id"], e.code)
    history_add(r.get("conversation_id"), "assistant", t("member_gone", who=who, assistant=assistant()),
                {"code": {"stopped": why}})
    update(r["id"], status="idle")


def _last_check(buf: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for ev in reversed(buf):
        if ev.get("type") == "check":
            return ev
    return None


def _mmss(seconds: Any) -> str:
    try:
        s_ = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    return f"{s_ // 60}:{s_ % 60:02d}"


def done_notification(r: Dict[str, Any], ev: Dict[str, Any], check: Optional[Dict[str, Any]] = None
                      ) -> Dict[str, Any]:
    """The end-of-run push (SPEC §25.14): outcome, what changed, the check,
    time, LLM calls and (paid models) the cost; tap / «Apri» = the session."""
    status = str(ev.get("status") or "error")
    text = str(ev.get("text") or "").strip()
    files = ev.get("files") or []
    a = assistant()
    plan = ev.get("plan") or {}
    pstate = plan.get("state") if status == "ok" else None
    if pstate == "proposed" and plan.get("revision"):
        title = t("plan_revised_title", assistant=a, n=plan["revision"])
    elif pstate in ("proposed", "blocked", "failed", "archived"):
        title = t(f"plan_{pstate}_title", assistant=a, task=(plan.get("error") or {}).get("task") or "")
    elif status == "cap":
        title = t("done_cap", assistant=a)
    elif status == "paused":
        title = t("done_paused", assistant=a)
    elif status == "ok":
        title = t("done_ok", assistant=a)
    elif status == "interrupted":
        title = t("done_interrupted", assistant=a)
    else:
        title = t("done_fail", assistant=a, status=t(f"outcome_{status}") if f"outcome_{status}" in TEXTS
                  else status)
    lines = [f"«{(r.get('title') or '')[:80]}»"]
    if pstate == "proposed":
        lines.append(t("plan_ready_body", change=plan.get("change") or "", n=int(plan.get("total") or 0)))
    elif plan.get("total"):
        lines.append(t("plan_progress", done=plan.get("done") or 0, total=plan["total"]))
    if pstate in ("blocked", "failed", "exploring") and (plan.get("error") or {}).get("message"):
        lines.append(str(plan["error"]["message"])[:200])
    elif status != "ok" and ev.get("error"):
        lines.append(str(ev["error"])[:200])
    elif text:
        lines.append(text[:280] + ("…" if len(text) > 280 else ""))
    if files:
        lines.append(t("n_files", n=len(files)) + ": " + ", ".join(str(f.get("path")) for f in files[:4])
                     + ("…" if len(files) > 4 else ""))
    facts = []
    if check and check.get("ok") is not None:
        facts.append(t("check_ok") if check.get("ok") else t("check_fail"))
    if ev.get("elapsed_s"):
        facts.append(_mmss(ev["elapsed_s"]))
    u = ev.get("usage") or {}
    if u.get("llm_calls"):
        facts.append(t("n_calls", n=u["llm_calls"]))
    cost = session_cost(r)
    if cost and cost.get("amount"):
        facts.append(f"≈ {cost['amount']:.3f} {cost['currency']}")
    if facts:
        lines.append(" · ".join(facts))
    if status in ("interrupted", "error", "stall", "timeout", "budget", "cap", "paused") or pstate in ("blocked", "failed"):
        lines.append(t("hint_resume"))
    return {"title": title, "body": "\n".join(x for x in lines if x).strip() or title,
            "deep_link": f"brain://code/{r['id']}"}


# ── approvals of kind `code` ────────────────────────────────────────────────

async def execute_approved(ar: Dict[str, Any]) -> Tuple[bool, str, str]:
    """`approvals.EXECUTORS["code"]`: the owner approved on the phone."""
    payload = json.loads(ar.get("payload") or "{}")
    sid = str(payload.get("session_id") or "")
    action = payload.get("action")
    label = ar.get("label") or "Code"
    r = row(sid)
    if r is None:
        return False, t("failed", label=label), "session gone"
    if action == "tool":
        remember = REMEMBER.pop(str(ar.get("id") or ""), False)
        ok = await _answer_runner(sid, str(payload.get("request_id")), True, "approved on the phone", remember=remember,
                                  by=str(ar.get("decided_by") or r.get("owner") or ""))
        return ok, t("approved", label=label), "" if ok else "the request had already expired"
    if action == "advisor":
        return await _advisor_crash_yes(r, ar, payload, label)
    if action == "direct":
        try:
            await _start_on_runner(r, json.loads(r.get("start_request") or "{}"))
        except ApiError as e:
            update(sid, status="error")
            return False, t("failed", label=label), e.message
        return True, t("approved", label=label), r.get("title") or ""
    if action in ("pr", "publish"):
        body = dict(payload.get("finish") or {"action": action})
        target = payload.get("target")
        if target:
            from . import forges
            cid_ = str(target.get("connection_id") or "")
            # SPEC §55: a work session pushes through its SPACE's connection
            # (a linked one reads its person's token now, never a copy)
            conn = (forges.space_get(r["space_id"], cid_) if r.get("space_id")
                    else forges.get(r["owner"], cid_))
            if conn is None:
                return False, t("failed", label=label), "the forge connection was removed"
            try:
                await forges.ready(conn)          # SPEC §89: an App row's token, fresh
                body["forge"] = forges.forge_for(conn, str(target.get("owner") or ""), str(target["repo"]),
                                                 bool(target.get("private", True)))
            except ApiError as e:
                return False, t("failed", label=label), e.message
        try:
            out = await runner("POST", f"/sessions/{sid}/finish", body, timeout=300)
        except ApiError as e:
            return False, t("failed", label=label), e.message
        url = out.get("pr_url") or out.get("repo_url")
        update(sid, status="finished", pr_url=url)
        done = t("pr_done") if action == "pr" else t("publish_done", repo=out.get("repo") or "")
        history_add(r.get("conversation_id"), "assistant", f"{done}: {url}", {"code": {"finished": out}})
        if action == "pr":
            # Start PR watch for CI
            watch_pr(sid)
            if r.get("ticket_id"):
                # SPEC §85: the ticket gets the PR and moves to review
                from ..tickets import eri_work
                await eri_work.on_pr(row(sid) or r, str(url or ""))
            # SPEC §144: and the chat that started it
            from ..tools import code_task
            await code_task.on_pr(row(sid) or r, str(url or ""))
        await closed(row(sid) or r, out)
        return True, done, str(url or "")
    if action == "gc":
        ids = [str(x) for x in payload.get("ids") or []]
        try:
            res = await run_gc(r["owner"], ids)
        except ApiError as e:
            return False, t("failed", label=label), e.message
        return True, t("gc_done", n=len(res.get("deleted") or [])), ""
    if action == "full_auto":
        try:
            out = await runner("POST", f"/sessions/{sid}/mode",
                              {"code_mode": "full_auto", "approval_id": ar.get("id") or "",
                               "by": payload.get("by") or ""})
        except RunnerError as e:
            return False, t("failed", label=label), e.message
        update(sid, code_mode="full_auto", session_mode=out.get("session_mode") or "classic")
        history_add(r.get("conversation_id"), "user", t("permission_switched", mode=mode_label("full_auto")),
                   {"code": {"mode": {"code_mode": "full_auto", "from": out.get("from")}}})
        return True, t("full_auto_on"), ""
    if action == "host_access":
        try:
            out = await runner("POST", f"/sessions/{sid}/host-access",
                              {"enable": True, "by": payload.get("by"), "approval_id": ar.get("id") or "",
                               "reason": payload.get("reason") or "",
                               **({"manager": bool(payload["manager"])} if "manager" in payload else {})})
        except RunnerError as e:
            return False, t("failed", label=label), e.message
        history_add(r.get("conversation_id"), "assistant", t("host_access_on"),
                   {"code": {"host_access": out.get("host_access")}})
        return True, t("host_access_on"), ""
    if action == "merge":
        try:
            out = await runner("POST", f"/sessions/{sid}/merge",
                              {"method": payload.get("method") or "", "expected_sha": payload.get("expected_sha") or "",
                               "by": payload.get("by") or "", "approval_id": ar.get("id") or ""},
                              timeout=300)
        except RunnerError as e:
            return False, t("failed", label=label), e.message
        # Update session status and PR status
        current = row(sid)
        if current and current["status"] not in CLOSED:
            update(sid, status="finished")
        # Store merged PR status
        compact = _compact_pr({"available": True, "pr": {**{k: out.get(k) for k in ("number", "url", "title")},
                                                          "state": "closed", "merged": True},
                               "merge_ready": False, "checked_at": time.time()})
        if compact:
            update(sid, pr_status=json.dumps(_keep_notified(sid, compact)))
        # History message with local state
        local = out.get("local") or {}
        local_state = local.get("state") or "unknown"
        local_map = {"fast_forward": t("local_fast_forward"), "cleaned_fast_forward": t("local_cleaned_fast_forward"),
                     "up_to_date": t("local_up_to_date"),
                     "not_touched": t("local_not_touched", reason=local.get("reason") or "?"), "skipped": ""}
        local_text = local_map.get(local_state, f"({local_state})")
        history_add(r.get("conversation_id"), "assistant",
                   t("merge_done", number=payload.get("number") or "?", local=local_text),
                   {"code": {"merged": out}})
        log.info("code merge: session=%s pr=%s by=%s sha=%s", sid, payload.get("number"),
                 payload.get("by") or ar.get("decided_by") or r.get("owner"), out.get("sha"))
        return True, t("merge_done", number=payload.get("number") or "?", local=local_text), out.get("url") or ""
    return False, t("failed", label=label), "unknown action"


async def on_denied(ar: Dict[str, Any]) -> None:
    """The owner pressed «Deny»: tell the runner now (no waiting for a timeout)."""
    payload = json.loads(ar.get("payload") or "{}")
    sid = str(payload.get("session_id") or "")
    if payload.get("action") == "tool":
        REMEMBER.pop(str(ar.get("id") or ""), False)  # forget the remember flag on deny
        await _answer_runner(sid, str(payload.get("request_id")), False, "denied on the phone")
    elif payload.get("action") == "advisor":
        await _answer_runner(sid, str(payload.get("request_id")), False, "denied on the phone")
    elif payload.get("action") == "direct":
        update(sid, status="denied")


approvals.register_executor("code", execute_approved)
approvals.register_deny_handler("code", on_denied)


# ── session creation ────────────────────────────────────────────────────────

def resolve_mode(code_mode: Optional[str], session_mode: Optional[str], permission_mode: Optional[str],
                 plan_tasks: bool = False) -> Tuple[str, bool]:
    """Map legacy session_mode/permission_mode to code_mode/plan_tasks.

    Returns: (effective_code_mode, effective_plan_tasks)

    Mapping: session_mode task → plan + plan_tasks True; auto → semi_auto; plan → plan
    permission_mode: ask→classic, auto→semi_auto, plan→plan, bypass→full_auto
    Priority: code_mode wins; then session_mode; then permission_mode; else classic
    """
    # If code_mode is already provided, validate and use it
    if code_mode:
        return code_mode, plan_tasks

    # Map session_mode
    if session_mode == "task":
        return "plan", True
    elif session_mode == "auto":
        return "semi_auto", plan_tasks
    elif session_mode == "plan":
        return "plan", plan_tasks

    # Map permission_mode
    if permission_mode == "bypass":
        return "full_auto", plan_tasks
    elif permission_mode == "auto":
        return "semi_auto", plan_tasks
    elif permission_mode == "plan":
        return "plan", plan_tasks
    elif permission_mode == "ask":
        return "classic", plan_tasks

    # Default
    return "classic", plan_tasks


def mode_label(m: str) -> str:
    """Return the translation label for a code mode."""
    return t(f"mode_{m}")


def row_model_id(m: Any, entry: Dict[str, Any]) -> str:
    """What the session row stores for a model entry: the registry id, or the
    entry's own id when reasoning chose another one (alias, `<id>@<option>`)."""
    plain = m.upstream or m.id
    return m.id if entry.get("id") == plain else str(entry["id"])


async def set_model(p: Principal, r: Dict[str, Any], model: Optional[str], reasoning: Optional[str],
                    planner_model: Optional[str] = None, planner_reasoning: Optional[str] = None,
                    no_planner: bool = False) -> Dict[str, Any]:
    """SPEC §125: change the model (and reasoning) of a session between prompts.
    `model` None = the current base model; `reasoning` None = the current option
    when the model stays, else the person's default. The planner is kept unless
    one is named (`no_planner` drops it). Paid models: budget checked here, the
    client asked the confirmation (as at creation)."""
    from .. import model_registry, paid_models, chat_prefs
    from . import model_choice
    if r["status"] in CLOSED or r["status"] in ("pending_approval", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")
    reg = model_registry.load()
    person, scope = model_registry.caller(p)
    cur = model_choice.describe(r.get("model"), reg) or {}
    base = model or cur.get("model")
    try:
        ex, pl = model_registry.resolve_code(person, base, planner_model, scope=scope)
        if reasoning is None:
            reasoning = (cur.get("reasoning") if base == cur.get("model")
                         else model_choice.default_option(ex.id, chat_prefs.get(person), reg, person))
            _o = model_choice.options(ex.id, reg)
            reasoning = model_registry.clamp_option(reasoning, _o.get("reasoning_options") or [], _o.get("default_reasoning_option"))
        e_ex = model_choice.with_sampling(model_choice.entry(ex, reasoning, reg), ex, reasoning, person)
        entries = [e_ex]
        keep_planner = not no_planner and pl is None
        stored_pl = r.get("planner_model") if keep_planner else None
        if pl is not None:
            if planner_reasoning is None:
                planner_reasoning = model_choice.default_option(pl.id, chat_prefs.get(person), reg, person)
            e_pl = model_choice.with_sampling(model_choice.entry(pl, planner_reasoning, reg), pl, planner_reasoning, person)
            entries.append(e_pl)
            stored_pl = row_model_id(pl, e_pl)
    except model_registry.RegistryError as e:
        raise ApiError(422, "code.model", str(e))
    for m in (ex, pl):
        if m is not None and m.paid:
            paid_models.ensure_budget(m.id, person)    # 402 code.budget_exceeded
    stored = row_model_id(ex, e_ex)
    info = model_choice.describe(stored, reg) or {}
    body = {"model": e_ex["id"], "models": entries, "keep_planner": keep_planner,
            "context_policy": context_policy(),
            "note": {"text": info.get("label") or stored, **({"mode": info["reasoning"]} if info.get("reasoning") else {})}}
    if pl is not None:
        body["planner_model"] = entries[1]["id"]
    elif not keep_planner:
        body["planner_model"] = None
    out = await runner("POST", f"/sessions/{r['id']}/model", body)
    paid = bool(r.get("paid")) or ex.paid or bool(pl and pl.paid)
    update(r["id"], model=stored, planner_model=stored_pl, paid=1 if paid else 0)
    return {**public(row(r["id"]) or r), "changed": bool(out.get("changed"))}


def context_policy() -> Dict[str, float]:
    """SPEC §372: the owner's context settings (the chat's, `context.cfg`/`context.margin`) as the runner
    wants them: the share of the window at which ERI Code compacts by itself and the safety margins. The
    window itself stays the provider's. Read at each session start / message / model change, so a change
    in the dashboard reaches the next run (`context.refresh_settings` keeps the values within a minute)."""
    from .. import context
    return {"condense_at": round(context.cfg()["condense_at"], 4),
            "margin_local": round(context.margin(False), 4), "margin_cloud": round(context.margin(True), 4)}


ADVISOR_MAX_USES = 3


def advisor_view(r: Dict[str, Any]) -> Dict[str, Any]:
    """What the clients show of a session's advisor (SPEC §193): on/off, the model (id + name)."""
    mid = r.get("advisor_model") or None
    label = None
    if mid:
        from .. import model_registry
        try:
            m = model_registry.load().models.get(mid)
        except model_registry.RegistryError:
            m = None
        label = m.label if m else mid
    return {"enabled": bool(r.get("advisor_on")) and bool(mid), "model": mid, "label": label}


# SPEC §203: the runner's crash offer is an approval of this tool; `NO_ADVISOR_MODEL` is the reason prefix of
# the refusal when the person has no API model (the runner tells the agent)
ADVISOR_CRASH_TOOL = "advisor_crash"
NO_ADVISOR_MODEL = "no_advisor_model"


def _advisor_usable(p: Principal, mid: str) -> bool:
    """An API model of THIS person for the Code advisor: paid, enabled, for Code, theirs to use, available."""
    from .. import model_registry
    person, scope = model_registry.caller(p)
    try:
        reg = model_registry.load()
        m = reg.models.get(mid)
        return bool(m and m.paid and m.enabled and "code" in m.uses and model_registry.may_use(m, person, scope)
                    and model_registry.available(m, reg, "code")[0])
    except model_registry.RegistryError:
        return False


def advisor_offer_model(p: Principal, r: Dict[str, Any]) -> str:
    """The model the crash offer proposes (SPEC §203): the one the person already picked for the advisor of this
    session, else the first API model of theirs that is usable and within its budget; "" = none. One model,
    named on the card: a different one is picked from the advisor menu before (the offer then uses it)."""
    from .. import model_registry, paid_models
    cands = [str(r.get("advisor_model") or "")]
    try:
        cands += list(model_registry.load().models)
    except model_registry.RegistryError:
        pass
    for mid in dict.fromkeys(c for c in cands if c):
        if not _advisor_usable(p, mid):
            continue
        try:
            paid_models.ensure_budget(mid, model_registry.caller(p)[0])
        except ApiError:
            continue
        return mid
    return ""


async def _advisor_crash_yes(r: Dict[str, Any], ar: Dict[str, Any], payload: Dict[str, Any], label: str):
    """The person approved the crash offer: the same path as the advisor menu (`set_advisor`: usable model of
    THEIRS, budget, the session becomes paid, the runner told), then the runner is answered. Any refusal
    answers the runner «no» (it was approved on the phone, not done)."""
    sid, rid = r["id"], str(payload.get("request_id"))
    try:
        if not r.get("advisor_on"):
            # already on = the person picked a model in the advisor menu meanwhile: that choice stands
            p = await acting(r)
            await set_advisor(p, r, True, str(payload.get("model") or ""))
    except ApiError as e:
        await _answer_runner(sid, rid, False, f"advisor not turned on: {e.message}")
        return False, t("failed", label=label), e.message
    ok = await _answer_runner(sid, rid, True, "approved on the phone",
                              by=str(ar.get("decided_by") or r.get("owner") or ""))
    return ok, t("approved", label=label), "" if ok else "the request had already expired"


async def set_advisor(p: Principal, r: Dict[str, Any], enabled: bool, model: Optional[str]) -> Dict[str, Any]:
    """SPEC §193: turn the advisor of a session on or off, and pick its model — an API model, never a local one
    (the point is a stronger second opinion). It takes effect from the NEXT run: the engine starts once per run.
    The session becomes a paid one (the consultation is the advisor model's usage, recorded with the session's
    cost); the budget is checked here and the client asked the confirmation, as for a paid executor."""
    from .. import model_registry, paid_models
    from . import model_choice
    if r["status"] in CLOSED:
        raise ApiError(409, "code.state", f"session is {r['status']}")
    mid = (model or r.get("advisor_model") or "").strip()
    if not enabled:
        await runner("POST", f"/sessions/{r['id']}/advisor", {"enabled": False})
        update(r["id"], advisor_on=0, **({"advisor_model": mid} if mid else {}))
        return advisor_view(row(r["id"]) or r)
    if not mid:
        raise ApiError(422, "code.advisor_model", "pick the model of the advisor")
    if not _advisor_usable(p, mid):
        raise ApiError(422, "code.advisor_model", "the advisor is an API model: pick one of yours")
    reg = model_registry.load()
    m = reg.models[mid]
    paid_models.ensure_budget(mid, model_registry.caller(p)[0])    # 402 code.budget_exceeded
    spec = model_choice.entry(m, None, reg)
    await runner("POST", f"/sessions/{r['id']}/advisor",
                 {"enabled": True, "model": spec, "max_uses": ADVISOR_MAX_USES})
    update(r["id"], advisor_model=mid, advisor_on=1, paid=1)
    return advisor_view(row(r["id"]) or r)


async def _start_on_runner(r: Dict[str, Any], req: Dict[str, Any]) -> Dict[str, Any]:
    # SPEC §42.10: the owner's skills, read now (not kept in `start_request`)
    from .. import skills as _skills
    if r.get("space_id"):
        # SPEC §55: the person's skills of scope work/everywhere
        sk = _skills.for_code(r.get("author") or "", work=True) if r.get("author") else []
    else:
        sk = _skills.for_code(req.get("owner") or r.get("owner") or "")
    live = await runner("POST", "/sessions", {**req, "id": r["id"], **({"skills": sk} if sk else {})},
                        timeout=120)
    update(r["id"], status=live.get("status") or "queued", branch=live.get("branch"))
    watch(r["id"])
    return live


async def create(p: Principal, mode: str, task: str, path: Optional[str], slug: Optional[str],
                 base: Optional[str], executor: Any, planner: Any, check: Optional[str],
                 title: str, code_mode: str = "classic", plan_tasks: bool = False, openspec_init: bool = False,
                 clone: Optional[Dict[str, Any]] = None, fetch: bool = False,
                 fetch_forge: Optional[Dict[str, Any]] = None,
                 project: Optional[Dict[str, Any]] = None,
                 visibility: Optional[str] = None,
                 reasoning: Optional[str] = None,
                 planner_reasoning: Optional[str] = None,
                 host_off: bool = False) -> Dict[str, Any]:
    import uuid
    from .. import spaces
    from . import memory
    from . import model_choice
    from .. import model_registry
    sid = uuid.uuid4().hex
    chosen = [executor] + ([planner] if planner else [])
    paid = any(m.paid for m in chosen)
    if paid:
        from .. import paid_models
        for m in chosen:
            if m.paid:
                paid_models.ensure_budget(m.id, model_registry.caller(p)[0])    # 402 code.budget_exceeded
    # SPEC §125: model + reasoning → the runner's entry (alias, or id@option with parameters)
    models = [model_choice.with_sampling(model_choice.entry(m, o), m, o, model_registry.caller(p)[0])
              for m, o in zip(chosen, (reasoning, planner_reasoning))]
    stored = [row_model_id(m, e) for m, e in zip(chosen, models)]
    graph_repo = (clone or {}).get("name") if mode == "clone" else (path or slug or "")
    work_space = spaces.space_id(p)
    work: Dict[str, Any] = {}
    if work_space:
        # SPEC §55: the project's journal and graph, never the person's
        graph_repo = (project or {}).get("graph_repo") or graph_repo
        work = {"slug": (project or {}).get("slug") or "", "space_id": work_space,
                "viewer": spaces.person(p)}
    task = (task or "").strip()
    # SPEC §28.5: without a task the context is computed for the first message
    ctx, ctx_info = (await memory.context_block(p.user_id, mode, path or graph_repo, task, sid, graph_repo,
                                                **work)
                     if task else ("", {}))
    # Compute session_mode for history metadata (informational only)
    # session_mode: "task" if code_mode=="plan" and plan_tasks else ("plan" if code_mode=="plan" else "classic")
    meta_session_mode = "task" if code_mode == "plan" and plan_tasks else ("plan" if code_mode == "plan" else "classic")

    req = {"owner": p.user_id, "mode": mode, "path": path, "slug": slug, "base": base, "task": task,
           "model": models[0]["id"], "planner_model": models[1]["id"] if planner else None,
           # no task: the runner takes the title from the first message
           "models": models, "check": check, "title": title if task else "",
           "meta": {"source": "brain-assist", "context_policy": context_policy()},
           "context": ctx, "context_info": ctx_info, "code_mode": code_mode, "plan_tasks": bool(plan_tasks),
           "openspec_init": bool(openspec_init), "clone": clone, "fetch": bool(fetch),
           "fetch_forge": fetch_forge, "graph_repo": graph_repo}
    if host_off:
        # SPEC §144: no host tools at the start (code-runner `meta.host_off`);
        # a host-access grant turns them on (§27.9)
        req["meta"] = {**req["meta"], "host_off": True}
    if work_space:
        # the runner keeps a work session off the host tools by default (on
        # request for an owner/admin who owns the server, §143) and on its own
        # repo's graph (code-runner `meta.space_id`, SPEC §55)
        req["meta"] = {**req["meta"], "space_id": work_space, "project_id": (project or {}).get("id"),
                       # SPEC §143: who drives it and their role (server tools on request)
                       "viewer": spaces.person(p), "space_manager": spaces.manager(p)}
        req["actor"] = spaces.person(p)
    shown = path or slug or ""
    cid = history_start(p, sid, title, task, {"mode": mode, "path": shown, "session_mode": meta_session_mode, "code_mode": code_mode},
                        project=project, visibility=visibility)
    if mode == "direct":
        insert(sid, p, mode, shown, title, stored[0], stored[1] if planner else None,
               "pending_approval", cid, start_request=req, paid=paid, session_mode=meta_session_mode, code_mode=code_mode,
               project=project, visibility=visibility)
        if not task:
            update(sid, first_context=json.dumps({"mode": mode, "path": path or graph_repo,
                                                  "graph_repo": graph_repo}))
        mins = max(1, round(approvals.ttl_s() / 60))
        res = await approvals.create_custom(
            p, {"channel": "code", "conversation_id": cid}, None, "code", "direct", shown,
            t("label_direct", path=shown), {"session_id": sid, "action": "direct"},
            t("approval_direct_title", assistant=assistant(), path=shown),
            t("approval_direct_body", title=title) + f" ({mins} min)", "eri-code")
        if res.get("status") not in ("created", "duplicate"):
            update(sid, status="error")
            raise ApiError(503, "code.approval_unavailable",
                           f"cannot ask for the approval ({res.get('status')})")
        _remember_approval(sid, "start", res["row"]["id"])
        return {**public(row(sid) or {}), "approval_id": res["row"]["id"]}
    insert(sid, p, mode, shown, title, stored[0], stored[1] if planner else None, "starting", cid,
           paid=paid, session_mode=meta_session_mode, code_mode=code_mode, project=project, visibility=visibility)
    if not task:
        update(sid, first_context=json.dumps({"mode": mode, "path": path or graph_repo,
                                              "graph_repo": graph_repo,
                                              **({"slug": work["slug"]} if work else {})}))
    try:
        live = await _start_on_runner(row(sid) or {}, req)
    except ApiError:
        update(sid, status="error")
        raise
    return public(row(sid) or {}, live)


async def first_message(r: Dict[str, Any], text: str) -> Dict[str, Any]:
    """SPEC §28.5: the extra body of the FIRST message of a session created
    without a task — the project context computed for that message (same
    block a session with a task gets at creation). {} for any other message."""
    from . import memory
    fc = json.loads(r.get("first_context") or "null")
    if not fc:
        return {}
    work = ({"slug": fc.get("slug") or r.get("project_slug") or "", "space_id": r["space_id"],
             "viewer": r.get("driver") or r.get("author") or ""} if r.get("space_id") else {})
    ctx, info = await memory.context_block(r["owner"], fc.get("mode") or r["mode"], fc.get("path") or None,
                                           text, r["id"], fc.get("graph_repo") or "", **work)
    return {"context": ctx, "context_info": info} if ctx else {}


def first_message_sent(r: Dict[str, Any], text: str) -> None:
    """The first message became the task: title of the session and of its
    conversation (unless the owner renamed it), no longer awaiting."""
    if not r.get("first_context"):
        return
    title = (text.strip().splitlines() or [""])[0][:80] or (r.get("title") or "")
    update(r["id"], first_context=None, title=title)
    cid = r.get("conversation_id")
    if not cid:
        return
    from ..history import service as history
    try:
        st = history.store()
        conv = st.get_conversation(cid)
        if conv is not None and conv.get("title_source") in ("none", "first_message"):
            st.update_conversation(cid, {"title": title, "title_source": "first_message"})
    except Exception:  # noqa: BLE001 - the history never blocks a session
        log.exception("code: title of %s not updated", cid)


async def request_pr(p: Principal, r: Dict[str, Any], finish: Dict[str, Any]) -> Dict[str, Any]:
    """Push the session branch + (draft) PR, after a phone approval. The target
    is a remote of the repo matching one of the owner's forge connections
    (`connection_id` / `remote` choose among them); with no connection at all
    the runner's own GitHub token is used (older setups)."""
    from . import forges
    live = await runner("GET", f"/sessions/{r['id']}")
    if live.get("mode") != "worktree":
        raise ApiError(422, "code.pr_mode", "draft PRs are available for worktree sessions only")
    branch = live.get("branch") or ""
    cid, remote = finish.pop("connection_id", None), finish.pop("remote", None)
    for k in ("repo_name", "repo_owner", "private"):
        finish.pop(k, None)
    if r.get("space_id"):
        # SPEC §55: only the project's primary, through the space's connections
        from . import work
        pr = next((x for x in await work.projects(p) if x["id"] == r.get("project_id")), None)
        ts = work.targets(r["space_id"], live.get("remotes") or [], pr)
        target = forges.pick(ts, cid, remote)
        if target is None:
            raise ApiError(422, "code.no_target",
                           "no remote of this session is the project's primary repository "
                           "with a connection of the space")
    elif cid == "app":
        # SPEC §88: through the install's GitHub App — the runner asks for a
        # token for the session's own repository at push time
        from . import github_app
        if not await github_app.may_use(r["owner"]):
            raise ApiError(422, "code.no_target", "the GitHub App is not available for this session")
        target, cid = None, None
    else:
        target = forges.choose(r["owner"], live.get("remotes") or [], cid, remote)
    if target is None and (cid or remote):
        raise ApiError(422, "code.no_target", "no remote of this repository matches the chosen connection")
    where = (f"{target['provider']} {target['owner']}/{target['repo']}" if target
             else live.get("repo") or "")
    payload = {"session_id": r["id"], "action": "pr", "finish": {**finish, "action": "pr"}}
    if target:
        payload["target"] = {k: target[k] for k in ("connection_id", "owner", "repo")}
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "pr", branch,
        t("label_pr", branch=branch), payload,
        t("approval_pr_title", assistant=assistant()),
        t("approval_pr_body", branch=branch, repo=where, title=r.get("title") or ""),
        "eri-code")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "pr", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"], "target": target}


async def request_publish(p: Principal, r: Dict[str, Any], finish: Dict[str, Any]) -> Dict[str, Any]:
    """A `new` project: create a (private) repository on a forge, push `main`
    and set `origin` — only after a phone approval."""
    from . import forges
    if r.get("space_id"):
        raise ApiError(422, "code.publish_mode", "publishing to a new repository is for personal projects only")
    live = await runner("GET", f"/sessions/{r['id']}")
    if live.get("mode") != "new":
        raise ApiError(422, "code.publish_mode", "publishing to a new repository is for new projects only")
    cid = str(finish.pop("connection_id", None) or "")
    conn = forges.get(r["owner"], cid) if cid else None
    if conn is None:
        raise ApiError(422, "code.connection_required", "choose a GitHub or Forgejo connection")
    if conn.get("kind") in forges.APP_KINDS:
        raise ApiError(422, "code.connection_app_publish",
                       "«Connetti GitHub» cannot create repositories: create it on GitHub, then clone it")
    name = str(finish.pop("repo_name", None) or live.get("path") or "").strip()
    owner = str(finish.pop("repo_owner", None) or conn.get("login") or "").strip()
    private = bool(finish.pop("private", True))
    finish.pop("remote", None)
    if not forges.NAME_RX.match(name) or (owner and not forges.NAME_RX.match(owner)):
        raise ApiError(422, "code.repo_name", "invalid repository name or owner")
    where = f"{conn['provider']} {owner}/{name}"
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "publish", where,
        t("label_publish", repo=where),
        {"session_id": r["id"], "action": "publish", "finish": {**finish, "action": "publish"},
         "target": {"connection_id": cid, "owner": owner, "repo": name, "private": private}},
        t("approval_publish_title", assistant=assistant(), provider=conn["provider"]),
        t("approval_publish_body", repo=where, visibility=t("private" if private else "public"),
          title=r.get("title") or ""),
        "eri-code")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "publish", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"],
            "target": {"connection_id": cid, "provider": conn["provider"], "owner": owner, "repo": name,
                       "private": private}}


async def request_full_auto(p: Principal, r: Dict[str, Any]) -> Dict[str, Any]:
    """Request full_auto approval: first dry-run to check if available, then phone approval."""
    from .. import spaces
    try:
        out = await runner("POST", f"/sessions/{r['id']}/mode", {"code_mode": "full_auto", "dry_run": True})
    except RunnerError as e:
        if e.code == "mode.full_auto":
            raise ApiError(409, "code.mode_full_auto", e.message)
        raise

    # If changed is False, full_auto is already on
    if not out.get("changed"):
        return {"code_mode": "full_auto", "changed": False}

    # Ask for phone approval
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "full_auto",
        r.get("title") or "", t("label_full_auto", title=r.get("title") or ""),
        {"session_id": r["id"], "action": "full_auto", "by": spaces.person(p)},
        t("approval_full_auto_title", assistant=assistant()),
        t("approval_full_auto_body", title=r.get("title") or ""),
        "eri-code")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "full_auto", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


async def request_host_access(p: Principal, r: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """Enable host access for a session, after a phone approval. First a dry run
    to check if the person may enable it; if already on, return without asking."""
    from .. import spaces
    person = spaces.person(p)
    # the runner decides who may (SPEC §27.9): a refusal never reaches the phone
    work = {"manager": spaces.manager(p)} if r.get("space_id") else {}
    out = await runner("POST", f"/sessions/{r['id']}/host-access",
                       {"enable": True, "by": person, "dry_run": True, "reason": reason, **work})
    # If already on, return immediately
    state = out.get("host_access", {}).get("state")
    if state in ("on", "always"):
        return {"status": "already_on", "host_access": out.get("host_access")}
    # Ask for phone approval
    project = r.get("project_id") or (r.get("title") or "")
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "host_access",
        project, t("label_host_access", title=r.get("title") or ""),
        {"session_id": r["id"], "action": "host_access", "by": person, "reason": reason, **work},
        t("approval_host_access_title", assistant=assistant()),
        t("approval_host_access_body", title=r.get("title") or "",
          reason=reason or t("host_access_default_reason")),
        "eri-code")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "host_access", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


async def request_direct_exec(p: Principal, r: Dict[str, Any], command: str) -> Dict[str, Any]:
    """`!<command>` (SPEC §27.10): the owner's own freshly-typed `!` is itself
    the approval, so this calls the runner's `direct_exec` straight away —
    no `approvals.create_custom`, no phone, unlike `request_host_access`
    right above (which is the normal host_exec flow this one is explicitly
    NOT). The route below already proved `p` is the account owner, in their
    own personal space (`require_owner`, not `require_code`); this function
    re-asserts both facts one more time rather than trust the route forever
    keeps doing so, because the cost of checking twice is nothing next to
    what skipping it would be.
    """
    if r.get("space_id"):
        raise ApiError(403, "code.direct_exec_space", "the ! bypass is never available in a work space")
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "code.direct_exec_space", "the ! bypass is never available in a work space")
    return await runner("POST", f"/sessions/{r['id']}/direct-exec", {"command": command, "by": p.user_id})


# ── PR status and merge ────────────────────────────────────────────────────

REMEMBER: Dict[str, bool] = {}             # approval id -> remember this decision for the session
PR_WATCH: Dict[str, asyncio.Task] = {}     # session id -> watch task


def _compact_pr(out: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract compact PR status for caching in the row."""
    if not out.get("available") or not out.get("pr"):
        return None
    pr = out["pr"]
    ci = out.get("ci") or {}
    return {
        "number": pr.get("number"),
        "url": pr.get("url"),
        "state": pr.get("state"),
        "draft": pr.get("draft"),
        "merged": pr.get("merged"),
        "mergeable_state": pr.get("mergeable_state"),
        "ci": {"state": ci.get("state"), "total": ci.get("total"), "passed": ci.get("passed"),
               "failed": ci.get("failed"), "pending": ci.get("pending")},
        "merge_ready": out.get("merge_ready"),
        "checked_at": out.get("checked_at"),
    }


async def pr_status(r: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch PR status from runner and store compact copy in the row."""
    out = await runner("GET", f"/sessions/{r['id']}/pr")
    if out.get("available"):
        compact = _compact_pr(out)
        if compact:
            update(r["id"], pr_status=json.dumps(_keep_notified(r["id"], compact)))
    return out


def _keep_notified(sid: str, compact: Dict[str, Any]) -> Dict[str, Any]:
    """A new status keeps the head the CI notification was sent for (once per head)."""
    cur = json.loads((row(sid) or {}).get("pr_status") or "null") or {}
    if cur.get("notified_sha"):
        return {**compact, "notified_sha": cur["notified_sha"]}
    return compact


async def request_merge(p: Principal, r: Dict[str, Any], method: Optional[str]) -> Dict[str, Any]:
    """Request merge approval. Requires PR to be merge_ready."""
    from .. import spaces
    if r["status"] in CLOSED and r["status"] != "finished":
        raise ApiError(409, "code.state", f"session is {r['status']}")
    if r.get("space_id"):
        if not can_manage(r, p):
            raise ApiError(403, "code.forbidden", "only the session author or space admin can merge")
    st = await pr_status(r)
    if not st.get("available"):
        raise ApiError(422, "code.pr_unavailable", st.get("reason") or "PR not available")
    if not st.get("merge_ready"):
        blockers = st.get("blockers") or []
        blocker_text = (", ".join(t(f"blocker_{b}") if f"blocker_{b}" in TEXTS else b for b in blockers)
                        if blockers else "unknown")
        raise ApiError(409, "code.merge_not_ready", f"PR not ready to merge: {blocker_text}")
    pr = st["pr"]
    person = spaces.person(p)
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "merge",
        str(pr.get("number") or ""),
        t("label_merge", number=pr.get("number") or ""),
        {"session_id": r["id"], "action": "merge", "method": method or "",
         "expected_sha": pr.get("head_sha") or "", "number": pr.get("number") or "",
         "by": person or ""},
        t("approval_merge_title", assistant=assistant(), number=pr.get("number") or ""),
        t("approval_merge_body", title=pr.get("title") or "", branch=f"{pr.get('head') or '?'} → {pr.get('base') or '?'}",
          checks=f"{st.get('ci', {}).get('passed') or 0}/{st.get('ci', {}).get('total') or 0}",
          files=pr.get("changed_files") or 0),
        "eri-code")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "merge", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


async def extend_session(p: Principal, r: Dict[str, Any]) -> Dict[str, Any]:
    """Extend session budget."""
    from .. import spaces
    if r["status"] in CLOSED:
        raise ApiError(409, "code.state", f"session is {r['status']}")
    if r.get("space_id"):
        if not can_manage(r, p):
            raise ApiError(403, "code.forbidden", "only the session author or space admin can extend")
    person = spaces.person(p)
    return await runner("POST", f"/sessions/{r['id']}/extend",
                       {"by": person or ""})


_BG: set = set()
# tests: write the summary before answering (no background task to wait for)
CLOSE_INLINE = False


async def closed(r: Dict[str, Any], finished: Dict[str, Any]) -> None:
    """A session was closed (keep / discard / pr / publish): the summary goes
    to the history and the coding journal in the background (SPEC §25.14)."""
    from . import memory

    async def go():
        try:
            await memory.on_closed(r, finished, session_cost(r))
        except Exception:  # noqa: BLE001
            log.exception("code: end-of-session summary for %s", r.get("id"))
    if CLOSE_INLINE:
        await go()
        return
    t_ = asyncio.get_running_loop().create_task(go())
    _BG.add(t_)
    t_.add_done_callback(_BG.discard)


async def drain() -> None:
    """Wait for the background summaries (tests, shutdown)."""
    while _BG:
        await asyncio.gather(*list(_BG), return_exceptions=True)


# ── maintenance (P3): stale worktrees through the runner ────────────────────

async def maintenance(owner: str) -> Dict[str, Any]:
    out = await runner("GET", "/maintenance")
    mine = {x["id"]: x for x in list_rows(owner, None, 500)}
    out["stale"] = [{**s_, "title": (mine.get(s_["id"]) or {}).get("title") or s_.get("title")}
                    for s_ in out.get("stale") or [] if s_.get("id") in mine]
    return out


async def run_gc(owner: str, delete_branches: List[str]) -> Dict[str, Any]:
    mine = {x["id"] for x in list_rows(owner, None, 500)}
    res = await runner("POST", "/maintenance/gc", {"delete_branches": [i for i in delete_branches if i in mine]},
                       timeout=300)
    for sid in res.get("deleted") or []:
        if sid in mine:
            update(sid, status="discarded")
    return res


async def request_gc(p: Principal, delete_branches: List[str]) -> Dict[str, Any]:
    """Clean stale worktrees now. Deleting a branch whose commits no remote
    has is a phone approval; the rest is the runner's automatic policy."""
    m = await maintenance(p.user_id)
    risky = [s_ for s_ in m.get("stale") or [] if s_["id"] in set(delete_branches)
             and s_.get("unpushed") and s_.get("action") in ("park", "needs_approval")]
    if not risky:
        return await run_gc(p.user_id, [])
    ids = sorted(s_["id"] for s_ in risky)
    branches = ", ".join(str(s_.get("branch")) for s_ in risky[:5]) + ("…" if len(risky) > 5 else "")
    res = await approvals.create_custom(
        p, {"channel": "code"}, None, "code", "gc", f"{len(ids)}", t("label_gc", n=len(ids)),
        {"session_id": ids[0], "action": "gc", "ids": ids},
        t("approval_gc_title", assistant=assistant(), n=len(ids)),
        t("approval_gc_body", branches=branches), "eri-code")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    # the safe part runs now; the approved deletions follow on the phone's «Approva»
    out = await run_gc(p.user_id, [])
    return {**out, "status": "approval_pending", "approval_id": res["row"]["id"]}


def _remember_approval(sid: str, key: str, aid: str) -> None:
    """Clients find the phone approval of a session in `approvals[key]`."""
    r = row(sid)
    maps = json.loads((r or {}).get("approvals") or "{}")
    maps[key] = aid
    update(sid, approvals=json.dumps(maps))


def _pr_watch_interval() -> float:
    """PR watch interval in seconds; min 10."""
    try:
        return max(10.0, float(os.getenv("CODE_PR_WATCH_INTERVAL_S", "60")))
    except ValueError:
        return 60.0


def _pr_watch_max_age() -> float:
    """Max age of a PR before stopping watch in seconds."""
    try:
        return max(60.0, float(os.getenv("CODE_PR_WATCH_MAX_S", "21600")))
    except ValueError:
        return 21600.0


_sleep = asyncio.sleep       # tests replace THIS, never asyncio.sleep itself


async def _pr_watch(sid: str) -> None:
    """Watch PR CI until success/failure or max age exceeded."""
    interval = _pr_watch_interval()
    max_age = _pr_watch_max_age()
    error_count = 0
    notified_sha = None
    while True:
        try:
            await _sleep(interval)
            r = row(sid)
            # a PR session is `finished` (closed with its PR): only a discarded/deleted one stops
            if r is None or r["status"] in ("discarded", "deleted", "denied"):
                return
            st = await pr_status(r)
            if not st.get("available"):
                error_count += 1
                if error_count >= 10:
                    return
                continue
            error_count = 0
            ci = st.get("ci") or {}
            ci_state = ci.get("state")
            pr = st.get("pr") or {}
            # Check age
            created = r.get("created") or time.time()
            age = time.time() - float(created)
            if age > max_age:
                return
            # Check if done
            if ci_state in ("success", "failure") or pr.get("merged") or pr.get("state") == "closed":
                # Get stored notified_sha
                pr_data = json.loads(r.get("pr_status") or "null") or {}
                notified = pr_data.get("notified_sha")
                head_sha = pr.get("head_sha")
                if notified == head_sha:
                    return  # Already notified
                # Send notification
                from .. import spaces
                p = principal_of(r)
                notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
                if ci_state == "success" and st.get("merge_ready"):
                    title = t("ci_green_title", number=pr.get("number") or "?")
                    body = t("ci_green_body", title=pr.get("title") or "?")
                elif ci_state == "success":
                    title = t("ci_green_title", number=pr.get("number") or "?")
                    blockers = st.get("blockers") or []
                    blocker_text = ", ".join(blockers[:2])
                    body = t("ci_green_not_ready_body", blockers=blocker_text)
                elif ci_state == "failure":
                    title = t("ci_red_title", number=pr.get("number") or "?")
                    failed = st.get("ci", {}).get("failed_checks") or []
                    check_name = failed[0].get("name") if failed else "?"
                    body = t("ci_red_body", check=check_name)
                else:
                    return  # Unknown state
                await notify.notify(notify_to, {"title": title, "body": body,
                                               "deep_link": f"brain://code/{sid}"}, category="job",
                                   source="eri-code", space=spaces.notify_space(p) if r.get("space_id") else None)
                # Update with notified_sha
                pr_data["notified_sha"] = head_sha
                update(sid, pr_status=json.dumps(pr_data))
                return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("code: PR watch for %s", sid)
            error_count += 1
            if error_count >= 10:
                return


def watch_pr(sid: str) -> None:
    """Start PR watch task if not already running."""
    t_ = PR_WATCH.get(sid)
    if t_ is not None and not t_.done():
        return
    try:
        PR_WATCH[sid] = asyncio.get_running_loop().create_task(_pr_watch(sid))
    except RuntimeError:
        pass


def recover() -> int:
    """At startup: follow again the sessions that were active."""
    n = 0
    for r in _q("SELECT id FROM code_sessions WHERE status IN ('starting','queued','running',"
                "'waiting_approval')"):
        watch(r["id"])
        n += 1
    # Resume PR watches for finished sessions with PR
    for r in _q("SELECT id, created, pr_status FROM code_sessions WHERE status='finished' AND pr_status IS NOT NULL"):
        pr_data = json.loads(r["pr_status"] or "null")
        if pr_data and not pr_data.get("notified_sha") and "merge_ready" in pr_data:
            created = r.get("created") or 0
            if time.time() - float(created) < _pr_watch_max_age():
                watch_pr(r["id"])
    return n


def interactive_turns() -> int:
    """Chat/voice turns in flight right now (the GPU priority signal)."""
    from .. import orchestrator
    return sum(1 for s in list(orchestrator.SESSIONS.values()) if s.lock.locked())
