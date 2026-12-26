# SPDX-License-Identifier: MPL-2.0
"""`code_task`: ERI Chat starts an ERI Code session on one of the person's
projects and gets the result back in the same chat (SPEC §144).

«aggiorna il progetto Atlas in locale», «sistema il bug X nel progetto Y»: the model
calls ``code_task(project, task, mode?)``.

1. The project is found by name or slug in the person's ONE project list
   (ADR 0008): in a work chat the projects of that space where the person may
   use ERI Code; in a personal chat (the ERI Code owner) every space's. No
   match or several: the model asks with ``ask_user``. A project without a
   repository or a local folder holding it cannot be worked on.
2. Nothing starts before the phone: an approval of kind ``code_task`` (same
   store, nonce, push and inline card as every other, SPEC §26) names the
   project, the task and the mode. The turn answers at once with a card
   («In attesa della tua approvazione»).
3. On «Approva» the session is opened by the ERI Code routes themselves
   (``routes.create``: every rule of SPEC §25/§55, the person's default model
   and reasoning), in the mode asked (default ``CODE_TASK_DEFAULT_MODE``,
   Semi-auto), WITHOUT the host tools (``host_off``: only the session's own
   host-access approval turns them on), with the task as first message. The
   chat gets «Sessione ERI Code avviata su <progetto>» and its card.
4. The session's first finished run posts the summary into the same chat
   (what it did or needs, files changed, the PR) — the ticket flow's summary
   (SPEC §85) — and the push opens that chat. An approval the run waits for
   is said there too; a PR opened later is added.

The task is a background-task row (``bgtasks``, origin ``code_task``) the
worker never runs: ``waiting`` (the phone), ``running`` (``ref`` = the
session), ``done`` / ``failed``. At most ``CODE_TASKS_MAX`` (default 2) per
person are waiting or running at once.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from .. import approvals, bgtasks
from ..auth import Principal
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.code_task")

NAME = "code_task"
KIND = "code_task"
ORIGIN = bgtasks.ORIGIN_CODE
MODES = ("classic", "plan", "semi_auto")
TASK_MAX = 4000
SUMMARY_MAX = 6000
APPROVAL_NOTES_MAX = 5

#: why a project cannot be worked on (the ticket flow's reasons, SPEC §85)
REASONS = {
    "not_configured": "ERI Code is not configured on this server",
    "no_code_permission": "the user cannot use ERI Code in this project",
    "client": "ERI Code is not enabled for this app",
    "no_repo": "the project has no repository",
    "no_checkout": "the repository is neither on the server nor reachable through a connection of the space",
    "unavailable": "ERI Code cannot be reached right now",
}


def limit() -> int:
    """`CODE_TASKS_MAX`: code tasks of one person waiting or running at once (0 = tool off)."""
    try:
        return max(0, int(os.getenv("CODE_TASKS_MAX", "2")))
    except ValueError:
        return 2


def default_mode() -> str:
    m = os.getenv("CODE_TASK_DEFAULT_MODE", "semi_auto").strip()
    return m if m in MODES else "semi_auto"


def offer(p: Any, allowed_tools: Any, client: str) -> List[str]:
    """[NAME] for a chat client (it shows the card) of a person who may use ERI
    Code here (the owner in the personal space, the code permission in a work
    space), with no closed channel profile; [] otherwise."""
    from ..artifacts.tool import enabled_for
    from ..code import service as csvc
    if allowed_tools is not None or not enabled_for(client) or limit() <= 0:
        return []
    try:
        csvc.require_code(p)
    except ApiError:
        return []
    return [NAME]


# ── the person's projects (one list, ADR 0008) ───────────────────────────────

def _norm(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^0-9a-z]+", "", t)


async def candidates(p: Principal) -> List[Dict[str, Any]]:
    """The projects with a codebase the person reaches from this chat. A work
    chat: its space's, where they may use ERI Code. A personal chat: every
    space's (the space is the project's, SPEC §128)."""
    from .. import spaces
    from ..code import project_catalog, work
    if spaces.space_id(p) is not None:
        return [{**d, "space_id": p.space.id, "space_name": p.space.name or "", "personal": False}
                for d in await work.projects(p)]
    import asyncio
    uid = p.user_id
    rows = await project_catalog._spaces(uid)
    per = await asyncio.gather(*[project_catalog._described(s["id"], uid) for s in rows])
    return [{**d, "space_id": s["id"], "space_name": s["name"], "personal": s["kind"] == "personal"}
            for s, ds in zip(rows, per) for d in ds]


def match(cands: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Exact name/slug first (case, accents and punctuation ignored), else the
    projects whose name or slug contains it."""
    q = _norm(query)
    if not q:
        return []
    exact = [c for c in cands if q in (_norm(c.get("name")), _norm(c.get("slug")))]
    if exact:
        return exact
    return [c for c in cands if q in _norm(c.get("name")) or q in _norm(c.get("slug"))]


def _label(c: Dict[str, Any], many_spaces: bool) -> str:
    name = c.get("name") or c.get("slug") or "?"
    return f"{name} ({c['space_name'] or 'personale'})" if many_spaces else name


async def checkout(p: Principal, c: Dict[str, Any]) -> Tuple[Principal, Optional[Dict[str, Any]], Optional[str]]:
    """(the principal acting in the project's space, how ERI Code opens it, None)
    — or (…, None, a REASONS key). A work project: the ticket flow's own check
    (SPEC §85, §55). A personal one: the owner's local folder holding it."""
    from .. import spaces
    from ..code import service as csvc
    from ..code import work
    from ..tickets import eri_work
    try:
        if c.get("personal"):
            if spaces.space_id(p) is not None:
                return p, None, "no_code_permission"
            try:
                csvc.require_code(p)
            except ApiError as e:
                return p, None, {"code.not_configured": "not_configured",
                                 "code.client_forbidden": "client"}.get(e.code, "no_code_permission")
            if not c.get("primary") and not c.get("code_paths"):
                return p, None, "no_repo"
            listing = await csvc.runner("GET", "/projects", params={"details": "true",
                                                                    "include_worktrees": "false"})
            row = next((r for r in (listing or {}).get("results") or [] if work.matches(r, c)), None)
            if row is None:
                return p, None, "no_checkout"
            return p, {"mode": "worktree", "path": row["path"]}, None
        pw = p if spaces.space_id(p) is not None else await spaces.narrow_to(p, c["space_id"])
        _pr, how, reason = await eri_work.checkout(pw, c["id"])
        return pw, how, reason
    except ApiError as e:
        if e.code in ("space.not_found", "space.member_gone", "space.forbidden", "space.project_mismatch"):
            return p, None, "no_code_permission"
        log.info("code_task: checkout of %s unknown (%s)", c.get("id"), e.code)
        return p, None, "unavailable"


# ── the task row ────────────────────────────────────────────────────────────

def _meta(row: Dict[str, Any]) -> Dict[str, Any]:
    try:
        d = json.loads(row.get("meta") or "null")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _person(row: Dict[str, Any]) -> str:
    return str(row.get("requested_by") or row.get("user_id") or "")


def _active(who: str) -> List[Dict[str, Any]]:
    return bgtasks._exec("SELECT * FROM bg_tasks WHERE origin=? AND status IN ('waiting','running') "
                         "AND (user_id=? OR requested_by=?)", (ORIGIN, who, who))


def state(row: Optional[Dict[str, Any]]) -> str:
    """The card's state of a task row."""
    st = (row or {}).get("status")
    if st == "waiting":
        return "approval"
    if st in ("running", "done"):
        return st
    err = str((row or {}).get("error") or "")
    return err if err in ("denied", "expired", "cancelled") else "failed"


def card(row: Dict[str, Any], live: bool = False) -> Dict[str, Any]:
    """The `code_task` step of a task (SPEC §144), as `steps.code_task_step` keeps it."""
    from .. import steps
    m = _meta(row)
    pr = m.get("project") or {}
    d = {"kind": "code_task", "task_id": row["id"], "state": state(row), "name": pr.get("name") or "",
         "text": " ".join(str(row.get("goal") or "").split())[:300], "mode": m.get("mode") or "",
         "space": "" if pr.get("personal") else (pr.get("space_id") or ""),
         "session": row.get("ref") or "", "url": m.get("pr_url") or "", "live": live}
    return steps.code_task_step(d) or {}


def live_steps(raw: List[Any]) -> List[Any]:
    """The stored steps of a message, its live `code_task` cards read again from their task."""
    out = []
    for s in raw:
        if isinstance(s, dict) and s.get("kind") == "code_task" and s.get("live"):
            row = bgtasks.get(str(s.get("task_id") or ""))
            if row is not None and row.get("origin") == ORIGIN:
                s = card(row, live=True) or s
        out.append(s)
    return out


async def _note(row: Dict[str, Any], text: str, extra: Optional[Dict[str, Any]] = None) -> bool:
    """A message in the chat that asked, with the task's card; after the turn
    running there, if any. False: the chat is gone (or not writable)."""
    from .. import turns
    from ..history import service as history
    cid, owner = row.get("conversation_id"), row.get("user_id")
    if not cid or not owner or not history.can_note(cid, owner):
        return False
    tid = row["id"]

    async def write() -> None:
        cur = bgtasks.get(tid) or row
        history.append_note(cid, owner, text, "background_task",
                            {"task_id": tid, "status": cur.get("status"), "steps": [card(cur)],
                             **(extra or {})})
    if turns.running(cid) is not None:
        turns.after_turn(cid, write)
    else:
        await write()
    return True


async def _finish(row: Dict[str, Any], status: str, text: str, error: Optional[str] = None,
                  expect: str = "waiting", **fields: Any) -> bool:
    """Close the task once (`expect` → `status`) and say it in its chat."""
    if not bgtasks.update_followed(row["id"], expect=expect, status=status, finished=time.time(),
                                   result=text[:SUMMARY_MAX], error=error, **fields):
        return False
    await _note(bgtasks.get(row["id"]) or row, text)
    return True


def _why(status: str, error: str = "") -> str:
    from ..code.texts import t as tt
    if status in ("denied", "expired", "cancelled"):
        return tt(f"ct_why_{status}")
    return tt("ct_why_failed", error=error or "?")


async def _not_started(row: Dict[str, Any], status: str, error: str = "") -> bool:
    from ..code import service as csvc
    from ..code.texts import t as tt
    name = (_meta(row).get("project") or {}).get("name") or ""
    text = tt("ct_not_started", assistant=csvc.assistant(row.get("owner")), project=name, why=_why(status, error))
    return await _finish(row, "failed", text, error=status if status in ("denied", "expired", "cancelled")
                         else (error or "failed")[:200])


def settle_stale(who: str) -> None:
    """Rows still `waiting` whose request is gone without an outcome reaching
    us (withdrawn: no push, too many wrong nonces): closed now, silently."""
    for row in bgtasks._exec("SELECT * FROM bg_tasks WHERE origin=? AND status='waiting' AND "
                             "(user_id=? OR requested_by=?)", (ORIGIN, who, who)):
        ar = approvals.get(str(_meta(row).get("approval_id") or ""))
        st = (ar or {}).get("status")
        if ar is None or (st in ("denied", "expired", "cancelled", "failed") and ar.get("settled")):
            bgtasks.update_followed(row["id"], expect="waiting", status="failed", finished=time.time(),
                                    error=st if st in ("denied", "expired", "cancelled") else "failed")


# ── the tool ────────────────────────────────────────────────────────────────

async def _handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import spaces
    from ..code import service as csvc
    from ..code.texts import t as tt
    conv = ctx.conversation
    if not conv:
        return "An ERI Code task needs a saved chat to report back to: it cannot start here."
    query = " ".join(str(args.get("project") or "").split())
    task = str(args.get("task") or "").strip()
    if not query or not task:
        return "Both the project and the task are required."
    task = task[:TASK_MAX]
    mode = str(args.get("mode") or "").strip() or default_mode()
    if mode not in MODES:
        return f"Invalid mode {mode!r}: one of {', '.join(MODES)}."
    p = ctx.principal
    who = spaces.person(p)
    settle_stale(who)
    busy = len(_active(who))
    if busy >= limit():
        report(source="eri-code", err="code_task.too_many")
        return (f"Already {busy} ERI Code tasks are waiting or running for this user (limit {limit()}): "
                "nothing was started. Say so; one must finish first.")
    try:
        cands = await candidates(p)
    except ApiError as e:
        report(source="eri-code", err=e.code)
        return "The user's projects cannot be read right now: nothing was started."
    many = len({c["space_id"] for c in cands}) > 1
    hits = match(cands, query)
    if not hits:
        names = ", ".join(sorted({_label(c, many) for c in cands})[:20]) or "none"
        report(source="eri-code", results=0)
        return (f"No project of the user matches «{query}». Projects with a codebase: {names}. "
                "Ask the user which one (ask_user), then call code_task again with its exact name.")
    if len(hits) > 1:
        names = "; ".join(_label(c, many) for c in hits[:10])
        report(source="eri-code", results=len(hits))
        return (f"Several projects match «{query}»: {names}. Ask the user which one with ask_user "
                "(one option per project), then call code_task again with the exact name. Nothing was started.")
    c = hits[0]
    _pw, how, reason = await checkout(p, c)
    if reason is not None:
        report(source="eri-code", err=f"code_task.{reason}")
        return f"ERI Code cannot work on «{c['name']}»: {REASONS[reason]}. Nothing was started; say so."
    project = {k: c.get(k) for k in ("id", "name", "slug", "primary", "code_paths", "space_id", "space_name",
                                     "personal")}
    row = bgtasks.insert_followed(p, task, ORIGIN, "waiting", conv["id"],
                                  {"project": project, "mode": mode})
    mins = max(1, round(approvals.ttl_s() / 60))
    mode_name = csvc.mode_label(mode)
    short = " ".join(task.split())
    short = short if len(short) <= 200 else short[:199] + "…"
    try:
        res = await approvals.create_custom(
            p, {**(ctx.channel or {}), **approvals.origin(ctx)}, getattr(ctx.session, "id", None), KIND,
            "start", c["name"], tt("ct_label", project=c["name"]), {"task_id": row["id"]},
            tt("ct_approval_title", assistant=csvc.assistant(p.user_id), project=c["name"]),
            tt("ct_approval_body", task=short, mode=mode_name, mins=mins), "eri-code",
            params={"progetto": c["name"], "compito": short, "modalità": mode_name})
    except Exception as e:  # noqa: BLE001 - the row must not stay waiting
        log.exception("code_task: approval not created")
        res = {"status": "error", "error": type(e).__name__}
    st = res.get("status")
    if st not in ("created", "duplicate") or not res.get("row"):
        bgtasks.update_followed(row["id"], expect="waiting", status="failed", finished=time.time(),
                                error=f"approval {st}")
        report(source="eri-code", err=f"code_task.approval_{st}")
        return (f"The approval could not be asked ({st}): nothing was started. Say so in one sentence.")
    meta = {**_meta(row), "approval_id": res["row"]["id"]}
    bgtasks.update_followed(row["id"], meta=meta)
    row = bgtasks.get(row["id"]) or row
    if ctx.steps is not None:
        await ctx.steps.put(card(row, live=True))
    report(source="eri-code", results=1)
    where = "on the phone" if not res.get("inline") else "in this chat"
    return (f"ERI Code task on «{c['name']}» (mode {mode_name}) is waiting for the user's approval {where}; "
            "nothing runs before it. Tell the user in one or two sentences: once they approve, the ERI Code "
            "session starts and its result comes back in this chat. Do NOT do the task yourself and do not "
            "call code_task again for it.")


register(ServerTool(
    NAME,
    "Start an ERI Code session (the coding agent) on one of the user's projects, after their approval on "
    "the phone, and get its result back in this chat later: «aggiorna il progetto Atlas in locale», «sistema il bug "
    "X nel progetto Y», «fai la PR per…». Use it when the user wants code changed, built, tested or "
    "updated IN A PROJECT (a repository), not for questions about code you can answer here. `project` is "
    "the project's name as the user said it; `task` is a complete, self-contained instruction for the "
    "coding agent (what to change, where, how to check it), in the user's language. `mode`: semi_auto "
    "(default: works by itself, asks only for risky actions), classic (asks before every change) or plan "
    "(prepares a plan to approve first). If the project is ambiguous, ask with ask_user first.",
    {"type": "object", "properties": {
        "project": {"type": "string", "description": "the project's name or slug"},
        "task": {"type": "string", "description": "the complete instruction for the coding agent"},
        "mode": {"type": "string", "enum": list(MODES), "description": "default semi_auto"}},
     "required": ["project", "task"]},
    _handle, source="eri-code", timeout_s=60, ability="ERI Code sessions on the user's projects", idempotency="key", idem_fields=("project",)))


# ── the approval ────────────────────────────────────────────────────────────

def _first_line(text: str) -> str:
    return (text.strip().splitlines() or [""])[0][:80]


async def execute_approved(ar: Dict[str, Any]) -> Tuple[bool, str, str]:
    """`approvals.EXECUTORS["code_task"]`: the person approved on the phone.
    The session is opened as the person NOW (membership and code permission
    asked again), by the ERI Code routes."""
    from ..auth import current_scope
    from ..code import routes as croutes
    from ..code import service as csvc
    from ..code.texts import t as tt
    tid = str(json.loads(ar.get("payload") or "{}").get("task_id") or "")
    row = bgtasks.get(tid)
    label = ar.get("label") or "Code"
    if row is None or row.get("origin") != ORIGIN or row.get("status") != "waiting":
        return False, tt("failed", label=label), "the task is gone"
    meta = _meta(row)
    c = meta.get("project") or {}
    mode = meta.get("mode") or default_mode()
    try:
        p = await current_scope(bgtasks._principal(row["principal"]))
        pw, how, reason = await checkout(p, c)
        if reason is not None:
            raise ApiError(409, f"code_task.{reason}", REASONS[reason])
        body = croutes.CreateIn(task=row["goal"], title=_first_line(row["goal"]) or c.get("name"),
                                code_mode=mode, auto_confirmed=mode == "semi_auto",
                                openspec_init=mode == "plan", host_off=True,
                                project_id=None if c.get("personal") else c.get("id"), **how)
        out = await croutes.create(body, pw)
    except ApiError as e:
        log.warning("code_task %s: session not started (%s)", tid, e.code)
        await _not_started(row, "failed", e.message)
        return False, tt("ct_not_started", assistant=csvc.assistant(ar.get("owner")), project=c.get("name") or "",
                         why=_why("failed", e.message)), e.message
    sid = str(out.get("id") or "")
    bgtasks.update_followed(tid, expect="waiting", status="running", started=time.time(), ref=sid,
                            meta={**meta, "session_id": sid})
    title = tt("ct_started", assistant=csvc.assistant(ar.get("owner")), project=c.get("name") or "")
    await _note(bgtasks.get(tid) or row, title)
    return True, title, str(out.get("title") or "")


async def on_outcome(ar: Dict[str, Any]) -> None:
    """A request settled: a denial, an expiry, a withdrawal closes its task."""
    st = ar.get("status")
    if st not in ("denied", "expired", "cancelled"):
        return                          # executed / failed: the executor said it
    tid = str(json.loads(ar.get("payload") or "{}").get("task_id") or "")
    row = bgtasks.get(tid)
    if row is not None and row.get("origin") == ORIGIN and row.get("status") == "waiting":
        await _not_started(row, st)


approvals.register_executor(KIND, execute_approved)
approvals.register_outcome_handler(KIND, on_outcome)


async def cancel(row: Dict[str, Any]) -> bool:
    """«Annulla» from the app's task list: a request still on the phone is
    withdrawn; a started session is stopped from ERI Code (False)."""
    if row.get("status") == "waiting":
        aid = str(_meta(row).get("approval_id") or "")
        if aid:
            approvals.cancel(aid, "cancelled from the chat")
        await _not_started(row, "cancelled")
        return True
    return row.get("status") != "running"


# ── the session reports (called by the ERI Code watcher) ─────────────────────

def _running(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return next((x for x in bgtasks.followed_by(ORIGIN, str(r.get("id") or "")) if x["status"] == "running"),
                None)


async def on_run_done(r: Dict[str, Any], ev: Dict[str, Any], check: Optional[Dict[str, Any]] = None) -> bool:
    """The session's run ended (no follow-up queued): its task closes with the
    run's summary in the chat that asked, and the push opens that chat. True
    = reported (the generic end-of-run push is not sent). Never raises."""
    try:
        row = _running(r)
        if row is None:
            return False
        from .. import notify
        from ..code import service as csvc
        from ..code.texts import t as tt
        from ..tickets import eri_work
        meta = _meta(row)
        name = (meta.get("project") or {}).get("name") or ""
        pr = str(ev.get("pr_url") or r.get("pr_url") or meta.get("pr_url") or "") or None
        text = tt("ct_report", assistant=csvc.assistant(r.get("owner")), project=name) + "\n\n" + eri_work._summary(ev, pr)
        status = "done" if str(ev.get("status") or "") == "ok" else "failed"
        extra = {"pr_url": pr} if pr else {}
        if not bgtasks.update_followed(row["id"], expect="running", status=status, finished=time.time(),
                                       result=text[:SUMMARY_MAX],
                                       error=None if status == "done" else str(ev.get("status") or "error"),
                                       meta={**meta, **extra}):
            return False
        row = bgtasks.get(row["id"]) or row
        if not await _note(row, text):
            return False
        if csvc.attached(r["id"]):
            return True                 # the person is watching the session
        head = csvc.done_notification(r, ev, check)
        payload = {"title": f"{head['title']} · {name}"[:120], "body": text[:300], "type": "assist",
                   "deep_link": bgtasks._link(row), "turn_id": row["id"]}
        space = ({"id": row["space_id"], "name": (meta.get("project") or {}).get("space_name") or row["space_id"]}
                 if row.get("space_id") else None)
        res = await notify.notify(_person(row), payload, category="message", source="code_task",
                                  **({"space": space} if space else {}))
        bgtasks.update_followed(row["id"], delivery=res.as_dict())
        return True
    except Exception as e:  # noqa: BLE001 - the chat never stops a session
        log.warning("code_task: report of %s failed (%s)", r.get("id"), getattr(e, "code", type(e).__name__))
        return False


async def on_approval(r: Dict[str, Any], reason: str, args: str) -> None:
    """The session waits for an approval on the phone: said in the chat (at
    most APPROVAL_NOTES_MAX times per task). Never raises."""
    try:
        row = _running(r)
        if row is None:
            return
        meta = _meta(row)
        n = int(meta.get("asked") or 0)
        if n >= APPROVAL_NOTES_MAX:
            return
        bgtasks.update_followed(row["id"], meta={**meta, "asked": n + 1})
        from ..code import service as csvc
        from ..code.texts import t as tt
        what = " ".join(f"{reason}: {(args.splitlines() or [''])[0]}".split()).rstrip(": ")[:200]
        await _note(row, tt("ct_needs_approval", assistant=csvc.assistant(r.get("owner")),
                            project=(meta.get("project") or {}).get("name") or "", what=what))
    except Exception as e:  # noqa: BLE001
        log.warning("code_task: approval note of %s failed (%s)", r.get("id"), type(e).__name__)


async def on_pr(r: Dict[str, Any], url: str) -> None:
    """The session's PR was opened (approved on the phone): its link in the chat. Never raises."""
    if not url:
        return
    try:
        rows = bgtasks.followed_by(ORIGIN, str(r.get("id") or ""))
        if not rows:
            return
        row = rows[0]
        meta = _meta(row)
        if meta.get("pr_url") == url:
            return
        bgtasks.update_followed(row["id"], meta={**meta, "pr_url": url})
        from ..code import service as csvc
        from ..code.texts import t as tt
        await _note(bgtasks.get(row["id"]) or row, tt("ct_pr", assistant=csvc.assistant(r.get("owner")),
                                                     project=(meta.get("project") or {}).get("name") or "",
                                                     url=url))
    except Exception as e:  # noqa: BLE001
        log.warning("code_task: PR note of %s failed (%s)", r.get("id"), type(e).__name__)
