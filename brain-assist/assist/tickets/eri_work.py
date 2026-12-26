# SPDX-License-Identifier: MPL-2.0
"""«Fai lavorare ERI»: ERI Code works on a ticket (SPEC §85).

Two ways to start (the owner's choice, both on the same session):

* «Prepara un piano» (the default): the session opens in ERI Code's Plan mode
  (§25.16, OpenSpec: read-only exploration, then a proposal and tasks). When
  the plan is `proposed` it is posted in the ticket as one comment (one short
  «Piano aggiornato» per revision); «Esegui il piano» approves it exactly as
  the Piano tab of ERI Code does, and the ticket moves to «In corso». The
  ticket stays in its status while ERI only plans.
* «Fai lavorare ERI»: the session works directly (classic mode).

The person assigns a ticket to ERI (or taps one of the two actions): brain-assist
opens an ERI Code session on the repository of the ticket's project, gives it
the ticket (key, title, description, comments, files) as its first message,
links the session to the ticket and moves the ticket to «In corso». ERI then
replies in the ticket: one comment when it starts, one per finished run (what
it did, or what it needs), and the PR when one is opened (the ticket moves to
«In revisione»). «Chiudi con PR» links a PR of the project's repo and closes.

Routes (work spaces only; the request must be IN the space it names, as the
hub and the attachments of ``work_hub``):

  GET  /v1/app/spaces/{sid}/tickets/{ref}/eri             may ERI work on it (and why not), its session, the PR
  POST /v1/app/spaces/{sid}/tickets/{ref}/eri             {plan?}: «Prepara un piano» (default) or «Fai
                                                           lavorare ERI»; or the session already on it
  POST /v1/app/spaces/{sid}/tickets/{ref}/eri/execute     «Esegui il piano»: approve the proposed plan
  POST /v1/app/spaces/{sid}/tickets/{ref}/close-with-pr   {pr, status?}: link a PR of the project's repo, close

Nothing new decides who may do what:

* the ticket is read and written AS THE PERSON through eri-brain-api's internal door
  (their membership, project scope and capabilities, SPEC §58.4, §59);
* the session is opened by the ERI Code routes themselves (``routes.create``):
  ``require_code`` (owner/admin, or a member with the code flag, from the
  person's own client, SPEC §55.1), the project's PRIMARY repository only
  (a local folder holding it, or a clone through one of the space's
  connections), the person's default permission mode (no new bypass), its
  approvals and pushes to the person who drives it;
* ERI's comments are written for the person who drives the session, with
  ``as_eri`` (author ``agent:eri``, via ``eri:code``): eri-brain-api checks that
  person's ``comments.write`` and records them in the event.

The session ↔ ticket link is the ticket's own ``code_session`` link (no new
table) plus the session's ``ticket_id`` column (SPEC §54.5).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import attachments as att_mod
from .. import spaces
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..untrusted import wrap_untrusted
from . import client as tclient

log = logging.getLogger("brain-assist.tickets.eri")
router = APIRouter(prefix="/v1/app")

# The brain-assist image carries only brain_core/instance.py (Dockerfile), not
# brain_core.scopes: the two ticket constants needed here are copied from
# packages/brain_core/scopes/tickets.py, and tests/test_ticket_eri.py checks
# they agree (as assist/tickets/sync/rules.py does for ticket_sync).
ERI = "agent:eri"                                   # tickets.ERI_ACTOR
CLOSED_CATEGORIES = frozenset({"done", "cancelled"})  # tickets.CLOSED_CATEGORIES
#: `via` of what ERI writes while it works (eri-brain-api records it in the events)
VIA = "eri:code"
#: files copied into the session (the runner takes at most 10 per message, §25.18)
MAX_FILES = 10
MAX_FILE_BYTES = 20 * 1024 * 1024
#: the first message: under the runner's 20 000 characters
MAX_TASK = 18000
BODY_MAX = 8000
COMMENTS_MAX = 30
COMMENT_MAX = 1200
#: ERI's reply: the end of the run's text, at most this long
SUMMARY_MAX = 1500
#: the plan in the ticket
PLAN_PROPOSAL_MAX = 3000
PLAN_TASKS_SHOWN = 30

#: why ERI cannot work on a ticket (GET …/eri `reason`, POST 409/422 `tickets.eri_<reason>`)
REASONS = {
    "closed": "the ticket is closed",
    "read_only": "you cannot edit this ticket",
    "not_configured": "ERI Code is not configured on this server",
    "no_code_permission": "you cannot use ERI Code in this project",
    "client": "ERI Code is not enabled for this app",
    "no_repo": "the project has no repository",
    "no_checkout": "the repository is neither on the server nor reachable through a connection of the space",
    "unavailable": "ERI Code cannot be reached right now",
}

_REF_RE = re.compile(r"(tk_[0-9A-HJKMNP-TV-Z]{26}|[A-Za-z][A-Za-z0-9]{1,9}-[0-9]{1,9})")
_URL_RE = re.compile(r"https?://[^\s<>()\"'»]+")
_PR_PATH_RE = re.compile(r"^/([^/]+)/([^/]+)/pulls?/([0-9]{1,9})(?:/.*)?$")
_PR_NUM_RE = re.compile(r"#?([0-9]{1,9})")


# ── helpers ──────────────────────────────────────────────────────────────────

def _in_space(p: Principal, space_id: str) -> str:
    from ..work_hub import _in_space as in_space
    return in_space(p, space_id)


def _ref(ref: str) -> str:
    if not _REF_RE.fullmatch(ref or ""):
        raise ApiError(404, "tickets.not_found", "ticket not found")
    return ref


async def _call(who: str, method: str, path: str, **kw) -> Any:
    return await tclient.call(method, path, as_user=who, via=VIA, **kw)


async def _ticket(sid: str, ref: str, who: str) -> Dict[str, Any]:
    t = await _call(who, "GET", tclient.space_path(sid, "tickets", ref))
    # held external tracker text (0043): ERI never starts, plans or closes work on it. The client
    # already turns the server's stub into this error; the check stays as a belt and braces.
    if t.get("quarantined") or t.get("quarantine"):
        raise ApiError(403, "tickets.quarantined", tclient.QUARANTINED)
    return t


def _pid(t: Dict[str, Any]) -> str:
    return str((t.get("project") or {}).get("id") or t.get("project_id") or "")


async def _project_primary(sid: str, pid: str, who: str) -> Optional[Dict[str, Any]]:
    """The primary repo of the ticket's project, as the person reads it (any
    reader of the project: closing with a PR needs no ERI Code)."""
    from ..code import work
    from ..work_hub import _project
    return work.describe(await _project(sid, pid, who))["primary"]


def _web_base(prim: Dict[str, Any]) -> Optional[str]:
    """The repo's web address (https), for a PR link built from its number."""
    url = str(prim.get("url") or "")
    if url.startswith(("https://", "http://")):
        base = url.rstrip("/")
        return base[:-4] if base.endswith(".git") else base
    if prim.get("provider") == "github" and prim.get("owner") and prim.get("repo"):
        from ..code import forges
        return f"{forges.github_web()}/{prim['owner']}/{prim['repo']}"
    return None


def pr_link(value: str, prim: Optional[Dict[str, Any]]) -> Optional[Tuple[str, int]]:
    """(canonical URL, number) of a PR of the project's repo, from its number
    (``12``, ``#12``) or its link; None when it is not a PR of that repo."""
    from ..code.repo_inventory import repo_key
    if not prim:
        return None
    base = _web_base(prim)
    seg = "pull" if prim.get("provider") == "github" else "pulls"
    v = str(value or "").strip()
    m = _PR_NUM_RE.fullmatch(v)
    if m:
        n = int(m.group(1))
        return (f"{base}/{seg}/{n}", n) if base and n > 0 else None
    try:
        u = urlsplit(v)
    except ValueError:
        return None
    if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password:
        return None
    pm = _PR_PATH_RE.match(u.path or "")
    if not pm or int(pm.group(3)) <= 0:
        return None
    if repo_key(f"{u.scheme}://{u.hostname}/{pm.group(1)}/{pm.group(2)}") != prim.get("key"):
        return None
    n = int(pm.group(3))
    return (f"{base}/{seg}/{n}" if base else f"{u.scheme}://{u.hostname}/{pm.group(1)}/{pm.group(2)}/{seg}/{n}", n)


def _sessions(t: Dict[str, Any], space_id: str) -> List[Dict[str, Any]]:
    """The ERI Code sessions linked to the ticket, oldest first. A link counts
    only when the session itself says it is this ticket's, in this space: a
    hand-made link to another session id shows nothing."""
    from ..code import service as csvc
    out = []
    for lk in t.get("links") or []:
        if lk.get("kind") != "code_session":
            continue
        r = csvc.row(str(lk.get("ref") or ""))
        if r is None or r.get("status") == "deleted" or r.get("ticket_id") != t.get("id") \
                or r.get("space_id") != space_id:
            continue
        out.append(r)
    return sorted(out, key=lambda r: r.get("created") or 0)


def _open(r: Dict[str, Any]) -> bool:
    from ..code import service as csvc
    return r["status"] not in csvc.CLOSED and r["status"] not in ("error", "denied")


def _working(r: Dict[str, Any]) -> bool:
    from ..code import service as csvc
    return r["status"] in csvc.ACTIVE or r["status"] == "starting"


def _brief(r: Dict[str, Any], p: Principal) -> Dict[str, Any]:
    """The session as the ticket shows it. Its id and link only to whom may
    open it (SPEC §55.3: a private session is its author's)."""
    from ..code import service as csvc
    seen = csvc.sees(r, p)
    out = {"status": r["status"], "working": _working(r), "pr_url": r.get("pr_url"), "can_open": seen,
           "session_mode": r.get("session_mode") or "classic", "code_mode": r.get("code_mode") or "classic",
           "plan_state": r.get("plan_state"),
           # «Esegui il piano»: a proposed plan, a session the person may drive
           "can_execute": seen and r.get("plan_state") == "proposed" and _open(r)}
    if seen:
        out.update(id=r["id"], title=r.get("title"), deep_link=f"brain://code/{r['id']}")
    return out


async def _plan(p: Principal, t: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]],
                                                       Optional[str]]:
    """(project, how to open its repo, None) — or (…, None, why not)."""
    if t.get("status_category") in CLOSED_CATEGORIES:
        return None, None, "closed"
    if not (t.get("can") or {}).get("edit"):
        return None, None, "read_only"
    return await checkout(p, _pid(t))


async def checkout(p: Principal, pid: str) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]],
                                                    Optional[str]]:
    """How ERI Code opens project `pid` of `p`'s work space: (project, the
    `CreateIn` fields of its checkout, None) — or (…, None, why not, one of
    REASONS). Every ERI Code rule (SPEC §55) is the routes' own: the person's
    code permission in the project, its PRIMARY repo only (a local folder
    holding it, else a clone through one of the space's connections). Shared
    with the chat's `code_task` (SPEC §144)."""
    from ..code import forges, work
    from ..code import routes as croutes
    from ..code import service as csvc
    try:
        csvc.require_code(p)
    except ApiError as e:
        return None, None, {"code.not_configured": "not_configured",
                            "code.client_forbidden": "client"}.get(e.code, "no_code_permission")
    if not p.space.code_in(pid):
        return None, None, "no_code_permission"
    pr = next((x for x in await work.projects(p) if x["id"] == pid), None)
    if pr is None:
        return None, None, "no_repo"
    rows, _ = await croutes._work_rows(p)
    row = next((x for x in rows if x.get("project_id") == pid), None)
    if row is not None:
        return pr, {"mode": "worktree", "path": row["path"]}, None
    prim = pr.get("primary") or {}
    if prim.get("owner") and prim.get("repo"):
        for c in forges.space_rows(p.space.id):
            if c["provider"] == prim.get("provider") and work.clone_is_primary(c, prim["owner"], prim["repo"], pr):
                return pr, {"mode": "clone", "connection_id": c["id"], "repo_owner": prim["owner"],
                            "repo_name": prim["repo"]}, None
    return pr, None, "no_checkout"


def _read_file(space_id: str, att_id: str) -> Optional[bytes]:
    """A ticket file's bytes from the store (no symlink followed, §84.1), or None."""
    from ..work_hub import _open_file
    try:
        fd, size = _open_file(space_id, att_id)
    except ApiError:
        return None
    try:
        if size > MAX_FILE_BYTES:
            return None
        chunks, left = [], size
        while left > 0:
            b = os.read(fd, min(left, 1 << 20))
            if not b:
                break
            chunks.append(b)
            left -= len(b)
        return b"".join(chunks)
    finally:
        os.close(fd)


async def _upload_files(space_id: str, sid: str, t: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """The ticket's files (its own and its comments') into the session's
    `.uploads/` (SPEC §25.18): (names in the session, names left out)."""
    from ..code import service as csvc
    names: List[str] = []
    left: List[str] = []
    for i, a in enumerate(t.get("attachments") or []):
        shown = att_mod.safe_filename(a.get("name")) or str(a.get("id"))
        if len(names) >= MAX_FILES:
            left.append(shown)
            continue
        data = _read_file(space_id, str(a.get("id") or ""))
        if not data:
            left.append(shown)
            continue
        # two files called «screenshot.png» must not overwrite each other
        name = shown if shown not in names else f"{i + 1}-{shown}"
        try:
            res = await csvc.runner_bytes("POST", f"/sessions/{sid}/files", data, headers={"X-File-Name": name})
        except ApiError as e:
            log.warning("eri: file %s not copied into %s (%s)", a.get("id"), sid, e.code)
            left.append(shown)
            continue
        names.append(str(res.get("name") or name))
    return names, left


def _author(c: Dict[str, Any], names: Dict[str, str]) -> str:
    a = c.get("author") or ""
    if a == ERI:
        from ..speaker import speaker_name
        return speaker_name()
    return c.get("author_external") or names.get(a) or a or "?"


def task_text(t: Dict[str, Any], project_name: str, files: List[str], left: List[str],
              names: Optional[Dict[str, str]] = None) -> str:
    """The session's first message: the ticket, its comments, its files. Text
    written outside the space's members reaches the model as data (§39)."""
    from ..code.texts import t as tt
    names = names or {}
    key = t.get("key") or ""
    prio = t.get("priority") if t.get("priority") not in (None, "", "none") else ""
    lines = [f"{key} · {t.get('title') or ''}".strip(" ·"), "",
             tt("task_intro", project=project_name, kind=t.get("type") or "task",
                priority=f", priority {prio}" if prio else ""),
             tt("task_rules")]
    if "eri-miglioramento" in (t.get("labels") or []):   # SPEC §168: the eval command goes in the PR
        lines.append(tt("task_self_improve"))
    if t.get("goal"):
        goal = t["goal"]
        goal_title = str(goal.get("title") or "").strip()
        if goal_title:
            lines.append("")
            lines.append(tt("task_goal", title=goal_title))
            goal_desc = str(goal.get("description") or "")[:1500].strip()
            if goal_desc:
                lines.append(goal_desc)
    body = str(t.get("body") or "")[:BODY_MAX].strip()
    if body:
        external = (t.get("trust") or "member") != "member"
        lines += ["", tt("task_body"), wrap_untrusted(f"ticket · {key}", body) if external else body]
    comments = (t.get("comments") or [])[-COMMENTS_MAX:]
    if comments:
        lines += ["", tt("task_comments")]
        for c in comments:
            who = _author(c, names)
            text = str(c.get("body") or "")[:COMMENT_MAX]
            if (c.get("trust") or "member") != "member" or c.get("author_external"):
                text = wrap_untrusted(f"comment · {key} · {who}", text)
            lines.append(f"- {who} ({str(c.get('created_at') or '')[:16]}): {text}")
    if files:
        lines += ["", tt("task_files", names=", ".join(files))]
    if left:
        lines.append(tt("task_files_left", names=", ".join(left[:20])))
    out = "\n".join(lines)
    return out if len(out) <= MAX_TASK else out[:MAX_TASK - 1] + "…"


async def _display_names() -> Dict[str, str]:
    """user id -> display name (the users' registry), for the comments."""
    from .. import brain
    try:
        users = (await brain.registry()).get("users") or {}
    except Exception:  # noqa: BLE001 - names are a nicety
        return {}
    return {str(k): str(v.get("display_name") or k) for k, v in users.items()}


async def _status_of(sid: str, who: str, pid: str, category: str) -> Optional[str]:
    wf = await _call(who, "GET", tclient.space_path(sid, "projects", pid, "workflow"))
    return next((s["id"] for s in (wf or {}).get("statuses") or [] if s.get("category") == category), None)


#: categories a ticket may be moved FROM, forward only (never reopen, never back)
_BEFORE = {"started": ("backlog", "unstarted"), "review": ("backlog", "unstarted", "started")}


async def _advance(sid: str, who: str, t: Dict[str, Any], category: str,
                   assign: bool = False, move: bool = True) -> Dict[str, Any]:
    """Move the ticket forward to the first status of `category` (and assign
    ERI), versioned; one retry when someone changed it meanwhile."""
    for attempt in (0, 1):
        ch: Dict[str, Any] = {}
        if assign and t.get("assignee") != ERI:
            ch["assignee"] = ERI
        if move and t.get("status_category") in _BEFORE[category]:
            st = await _status_of(sid, who, _pid(t), category)
            if st:
                ch["status"] = st
        if not ch:
            return t
        try:
            return await _call(who, "PATCH", tclient.space_path(sid, "tickets", t["id"]),
                               json={**ch, "version": t["version"]})
        except tclient.TicketError as e:
            if e.code != "tickets.conflict" or attempt:
                raise
            t = await _ticket(sid, t["id"], who)
    return t


async def _comment(sid: str, who: str, ticket_id: str, body: str) -> None:
    await _call(who, "POST", tclient.space_path(sid, "tickets", ticket_id, "comments"),
                json={"body": body, "as_eri": True})


async def _link(sid: str, who: str, ticket_id: str, kind: str, ref: str, meta: Dict[str, Any]) -> None:
    await _call(who, "POST", tclient.space_path(sid, "tickets", ticket_id, "links"),
                json={"kind": kind, "ref": ref, "meta": meta})


# ── routes ───────────────────────────────────────────────────────────────────

@router.get("/spaces/{space_id}/tickets/{ref}/eri")
async def eri_status(space_id: str, ref: str, p: Principal = Depends(require_principal)):
    """What the ticket sheet needs: may ERI work on it (`available`, else
    `reason`), the session working on it, the PR to suggest when closing."""
    who = _in_space(p, space_id)
    t = await _ticket(space_id, _ref(ref), who)
    rows = _sessions(t, space_id)
    latest = rows[-1] if rows else None
    try:
        _pr, _how, reason = await _plan(p, t)
    except ApiError as e:
        log.info("eri: readiness of %s unknown (%s)", t.get("key"), e.code)
        reason = "unavailable"
    try:
        prim = await _project_primary(space_id, _pid(t), who)
    except ApiError:
        prim = None
    prs = [lk["ref"] for lk in t.get("links") or [] if lk.get("kind") == "pr"]
    suggested = next((r["pr_url"] for r in reversed(rows) if r.get("pr_url")), None) or (prs[-1] if prs else None)
    # SPEC §778.4: the person stays responsible; «assigned» now means a session is open on the ticket
    return {"ticket_id": t["id"], "key": t.get("key"), "assigned": any(_open(r) for r in rows),
            "available": reason is None, "reason": reason, "reason_text": REASONS.get(reason or ""),
            "working": any(_working(r) for r in rows),
            "session": _brief(latest, p) if latest else None,
            "pr": suggested, "prs": prs,
            "repo": ({k: prim.get(k) for k in ("url", "provider", "owner", "repo")} if prim else None)}


class StartIn(BaseModel):
    # «Prepara un piano» (Plan mode, the default) or «Fai lavorare ERI» (classic)
    plan: bool = True
    # the person's default model for ERI Code when empty
    model: Optional[str] = Field(None, max_length=120)
    # «Avvia comunque» (SPEC §778.4): start although an open blocker remains
    force: bool = False


def _open_blockers(t: Dict[str, Any]) -> List[str]:
    """Keys of the tickets that block this one and are still open. eri-brain-api computes `blocked_by`
    from both link directions (the same source the board's ⛔ uses), as the person: a blocker
    they cannot read is not in it."""
    return [str(b.get("ref") or b.get("id")) for b in t.get("blocked_by") or [] if b.get("open")]


@router.post("/spaces/{space_id}/tickets/{ref}/eri")
async def eri_start(space_id: str, ref: str, req: Optional[StartIn] = None,
                    p: Principal = Depends(require_principal)):
    """Assign the ticket to ERI and start an ERI Code session on it. A session
    already open on the ticket (that the person may open) is returned instead:
    a second tap never starts a second session."""
    from ..code import routes as croutes
    from ..code import service as csvc
    from ..code.texts import t as tt
    who = _in_space(p, space_id)
    t = await _ticket(space_id, _ref(ref), who)
    for r in reversed(_sessions(t, space_id)):
        if _open(r) and csvc.sees(r, p):
            return {"started": False, "session": _brief(r, p), "ticket": t}
    project, how, reason = await _plan(p, t)
    if reason is not None:
        raise ApiError(409 if reason in ("closed", "no_checkout") else 403 if reason in (
            "read_only", "no_code_permission", "client") else 422, f"tickets.eri_{reason}", REASONS[reason])
    req = req or StartIn()
    # SPEC §778.4: the project's budget holds for a card exactly as for any ERI Code run
    from .. import work_budget
    over = work_budget.blocked(space_id, _pid(t))
    if over:
        raise ApiError(409, "board.budget", over)
    blockers = _open_blockers(t)
    if blockers and not req.force:
        raise ApiError(409, "board.blocked_by",
                       "blocked by " + ", ".join(blockers) + " — start anyway with force")
    title = f"{t.get('key') or ''} · {t.get('title') or ''}".strip(" ·")[:200]
    # Plan mode: «Prepara un piano» is the consent to `openspec init` (§25.16),
    # which only ever writes into the session's own branch
    plan = {"code_mode": "plan", "openspec_init": True} if req.plan else {}
    body = croutes.CreateIn(task="", title=title, project_id=_pid(t), model=req.model, **plan, **how)
    out = await croutes.create(body, p)            # every ERI Code rule (SPEC §55) applies here
    sid = out["id"]
    csvc.update(sid, ticket_id=t["id"], code_mode=out.get("code_mode") or "classic")
    # linked first: whatever happens next, the ticket knows its session
    await _link(space_id, who, t["id"], "code_session", sid, {"deep_link": f"brain://code/{sid}"})
    try:
        files, left = await _upload_files(space_id, sid, t)
        text = task_text(t, project.get("name") or "", files, left, await _display_names())
        await croutes._send(csvc.row(sid) or {}, text, "prompt", p, files)
    except ApiError as e:
        log.warning("eri: task of %s not sent (%s)", sid, e.code)
        raise
    # planning is not work yet: the ticket keeps its status until «Esegui il piano»
    # SPEC §778.4: the person stays responsible — ERI is no longer written into `assignee`
    t = await _advance(space_id, who, t, "started", assign=False, move=not req.plan)
    if blockers:                                   # the deliberate second tap stays on the record
        try:
            await _comment(space_id, who, t["id"], tt("eri_forced", keys=", ".join(blockers)))
        except ApiError as e:
            log.warning("eri: forced-start note on %s not written (%s)", t.get("key"), e.code)
    try:
        await _comment(space_id, who, t["id"], tt("eri_planning" if req.plan else "eri_started",
                                                   assistant=csvc.assistant(p.user_id),
                                                   title=(csvc.row(sid) or {}).get("title") or title))
    except ApiError as e:                          # the work started: a missing hello is not an error
        log.warning("eri: start comment on %s not written (%s)", t.get("key"), e.code)
    r = csvc.row(sid) or {}
    return {"started": True, "session": _brief(r, p) if r else {"id": sid},
            "ticket": await _ticket(space_id, t["id"], who)}


@router.post("/spaces/{space_id}/tickets/{ref}/eri/execute")
async def eri_execute(space_id: str, ref: str, p: Principal = Depends(require_principal)):
    """«Esegui il piano»: the ticket's session has a proposed plan; approve it
    exactly as ERI Code's Piano tab does (`plan/review approve`: the session
    leaves the read-only planning and runs the tasks under the person's usual
    approvals), and move the ticket to «In corso»."""
    from ..code import routes as croutes
    who = _in_space(p, space_id)
    t = await _ticket(space_id, _ref(ref), who)
    r = next((x for x in reversed(_sessions(t, space_id)) if _brief(x, p)["can_execute"]), None)
    if r is None:
        raise ApiError(409, "tickets.eri_no_plan", "no plan of this ticket is waiting for approval")
    out = await croutes.plan_review(r["id"], croutes.ReviewIn(action="approve"), p)
    try:
        await _advance(space_id, who, t, "started", assign=False)
    except ApiError as e:                          # the plan runs: a status not moved is not an error
        log.warning("eri: %s not moved to started (%s)", t.get("key"), e.code)
    from ..code import service as csvc
    return {"review": out, "session": _brief(csvc.row(r["id"]) or r, p),
            "ticket": await _ticket(space_id, t["id"], who)}


class ClosePrIn(BaseModel):
    pr: str = Field(min_length=1, max_length=300)
    # a closing status of the project's workflow (default: the first `done`)
    status: Optional[str] = Field(None, max_length=32)


@router.post("/spaces/{space_id}/tickets/{ref}/close-with-pr")
async def close_with_pr(space_id: str, ref: str, req: ClosePrIn, p: Principal = Depends(require_principal)):
    """«Chiudi con PR»: a PR of the project's repository (its number or its
    link) linked to the ticket, then the ticket closed. With the tracker sync
    on, the linked issue follows the ticket (§69: the sync closes it; GitHub
    wins on a conflict, nothing here fights it)."""
    who = _in_space(p, space_id)
    t = await _ticket(space_id, _ref(ref), who)
    if not (t.get("can") or {}).get("close"):
        raise ApiError(403, "space.forbidden", "you cannot close this ticket")
    prim = await _project_primary(space_id, _pid(t), who)
    if not prim:
        raise ApiError(422, "tickets.no_repo", "the project has no repository")
    hit = pr_link(req.pr, prim)
    if hit is None:
        raise ApiError(422, "tickets.bad_pr",
                       f"a pull request of {prim.get('owner') or ''}/{prim.get('repo') or ''}: its number or its link")
    url, n = hit
    status = req.status
    if status:
        wf = await _call(who, "GET", tclient.space_path(space_id, "projects", _pid(t), "workflow"))
        cat = next((s.get("category") for s in (wf or {}).get("statuses") or [] if s.get("id") == status), None)
        if cat not in CLOSED_CATEGORIES:
            raise ApiError(422, "tickets.bad_status", "a closing status of the project's workflow")
    else:
        status = await _status_of(space_id, who, _pid(t), "done")
    await _link(space_id, who, t["id"], "pr", url, {"number": n})
    if t.get("status") != status:
        await _call(who, "POST", tclient.space_path(space_id, "tickets", t["id"], "transition"),
                    json={"status": status})
    return await _ticket(space_id, t["id"], who)


# ── ERI's replies while it works (called by the ERI Code watcher) ─────────────

def _summary(ev: Dict[str, Any], pr_url: Optional[str]) -> str:
    from ..code.texts import TEXTS
    from ..code.texts import t as tt
    status = str(ev.get("status") or "error")
    text = str(ev.get("text") or "").strip()
    plan = ev.get("plan") or {}
    if status == "ok" and plan.get("state") == "proposed":
        head = tt("eri_plan", n=int(plan.get("total") or 0))
    elif status == "ok" and text.rstrip().endswith("?"):
        head = tt("eri_question")
    elif status == "ok":
        head = tt("eri_done")
    else:
        head = tt("eri_stopped", status=tt(f"outcome_{status}") if f"outcome_{status}" in TEXTS else status)
    lines = [head]
    if text:
        lines += ["", text if len(text) <= SUMMARY_MAX else "…" + text[-SUMMARY_MAX:]]
    elif status != "ok" and ev.get("error"):
        lines += ["", str(ev["error"])[:300]]
    files = ev.get("files") or []
    if files:
        shown = ", ".join(str(f.get("path")) for f in files[:5]) + ("…" if len(files) > 5 else "")
        lines += ["", tt("eri_files", n=len(files), names=shown)]
    if pr_url:
        lines.append(tt("eri_pr", url=pr_url))
    return "\n".join(lines)


def _pr_in(t: Dict[str, Any], prim: Optional[Dict[str, Any]], *candidates: str) -> Optional[Tuple[str, int]]:
    """The first PR of the project's repo among `candidates` (URLs, or text
    with URLs) that the ticket does not link yet."""
    linked = {lk.get("ref") for lk in t.get("links") or [] if lk.get("kind") == "pr"}
    for c in candidates:
        for url in _URL_RE.findall(c or ""):
            hit = pr_link(url.rstrip(".,;:!?"), prim)
            if hit and hit[0] not in linked:
                return hit
    return None


async def _as_driver(r: Dict[str, Any]) -> Optional[str]:
    """The person ERI writes for: who drives the session, re-checked now."""
    from ..code import service as csvc
    try:
        return spaces.person(await csvc.acting(r))
    except ApiError as e:
        log.info("eri: no reply on the ticket of %s (%s)", r.get("id"), e.code)
        return None


async def on_run_done(r: Dict[str, Any], ev: Dict[str, Any]) -> None:
    """A run of a ticket's session ended (`done`, no follow-up queued): ONE
    comment with what ERI did or needs; a PR of the project's repo found in it
    is linked and the ticket moves to «In revisione». Never raises."""
    if not r.get("ticket_id") or not r.get("space_id") or ev.get("more"):
        return
    if (ev.get("plan") or {}).get("state") == "proposed" and str(ev.get("status") or "") == "ok":
        return                                       # the plan itself is the reply (`on_plan`)
    try:
        who = await _as_driver(r)
        if who is None:
            return
        sid = r["space_id"]
        t = await _ticket(sid, r["ticket_id"], who)
        try:
            prim = await _project_primary(sid, _pid(t), who)
        except ApiError:
            prim = None
        hit = _pr_in(t, prim, str(ev.get("pr_url") or ""), str(ev.get("text") or ""))
        await _comment(sid, who, t["id"], _summary(ev, hit[0] if hit else None))
        if hit:
            await _link(sid, who, t["id"], "pr", hit[0], {"number": hit[1], "session": r["id"]})
            await _advance(sid, who, await _ticket(sid, t["id"], who), "review")
    except Exception as e:  # noqa: BLE001 - the ticket never stops a session
        log.warning("eri: reply on the ticket of %s failed (%s)", r.get("id"), getattr(e, "code", type(e).__name__))


async def on_pr(r: Dict[str, Any], url: str) -> None:
    """The session's draft PR was opened (approved on the phone): link it,
    say it in the ticket, move the ticket to «In revisione». Never raises."""
    from ..code.texts import t as tt
    if not r.get("ticket_id") or not r.get("space_id") or not url:
        return
    try:
        who = await _as_driver(r)
        if who is None:
            return
        sid = r["space_id"]
        t = await _ticket(sid, r["ticket_id"], who)
        prim = await _project_primary(sid, _pid(t), who)
        hit = _pr_in(t, prim, url)
        if hit is None:
            return                                   # already linked, or not the project's repo
        await _comment(sid, who, t["id"], tt("eri_pr_opened", url=hit[0]))
        await _link(sid, who, t["id"], "pr", hit[0], {"number": hit[1], "session": r["id"]})
        await _advance(sid, who, await _ticket(sid, t["id"], who), "review")
    except Exception as e:  # noqa: BLE001
        log.warning("eri: PR of %s not linked (%s)", r.get("id"), getattr(e, "code", type(e).__name__))


def _plan_comment(plan: Dict[str, Any], docs: Dict[str, Any]) -> str:
    """The proposed plan, readable in a ticket: the proposal, then the tasks."""
    from ..code.texts import t as tt
    rev = int(plan.get("revision") or 0)
    tasks = [x for x in plan.get("tasks") or [] if x.get("text")]
    n = len(tasks) or int(plan.get("total") or 0)
    if rev:
        # a revision: short, one per revision (the session has the whole plan)
        head = [tt("eri_plan_revised", n=rev, tasks=n)]
        if tasks:
            head += [f"- {x['text']}" for x in tasks[:PLAN_TASKS_SHOWN]]
        return "\n".join(head)
    lines = [tt("eri_plan_ready", n=n)]
    proposal = str((docs or {}).get("proposal") or "").strip()
    if proposal:
        lines += ["", proposal if len(proposal) <= PLAN_PROPOSAL_MAX else proposal[:PLAN_PROPOSAL_MAX] + "…"]
    if tasks:
        lines += ["", tt("eri_plan_tasks")] + [f"- {x.get('id') or ''} {x['text']}".replace("-  ", "- ")
                                              for x in tasks[:PLAN_TASKS_SHOWN]]
        if len(tasks) > PLAN_TASKS_SHOWN:
            lines.append("…")
    elif str((docs or {}).get("tasks") or "").strip():
        lines += ["", str(docs["tasks"]).strip()[:PLAN_PROPOSAL_MAX]]
    lines += ["", tt("eri_plan_next")]
    return "\n".join(lines)


async def on_plan(r: Dict[str, Any], plan: Dict[str, Any]) -> None:
    """The ticket's session has a plan ready for review (`proposed`): ONE
    comment with it (the first time) or a short «Piano aggiornato» (each
    revision). Called once per state change by the watcher. Never raises."""
    from ..code import service as csvc
    if not r.get("ticket_id") or not r.get("space_id") or plan.get("state") != "proposed":
        return
    try:
        who = await _as_driver(r)
        if who is None:
            return
        try:
            full = await csvc.runner("GET", f"/sessions/{r['id']}/plan")
        except ApiError:
            full = {}
        docs = (full or {}).get("docs") or {}
        merged = {**plan, **{k: v for k, v in ((full or {}).get("plan") or {}).items() if v}}
        await _comment(r["space_id"], who, r["ticket_id"], _plan_comment(merged, docs))
    except Exception as e:  # noqa: BLE001
        log.warning("eri: plan of %s not posted (%s)", r.get("id"), getattr(e, "code", type(e).__name__))
