# SPDX-License-Identifier: MPL-2.0
"""`ticket_open`: an unattended job opens a ticket for an agent to investigate (SPEC §880).

One of the three INBOX tools of a scheduled job whose class is `inbox` (`schedules/capability.py`): low-risk,
reversible, internal and visible to the person. It is built on the routines' ticket creation (SPEC §106.2) and
never offered in a chat: only to a schedule's principal (`schedule:<id>`), while `SCHEDULES_INBOX` is on, and the
unattended loop admits it only for an `inbox` run (`unattended.run`), within its per-run cap.

What it does:

1. creates a ticket AS the person (their own membership and project rights decide, as for `ticket_report`),
   assigned to ERI (`agent:eri`, the only agent assignee eri-brain-api accepts) and labelled with the agent that will
   investigate: the Code agent (default) or any of the person's own agents;
2. starts that agent's investigation in the background, read-only and never able to open tickets itself: it
   posts a PROPOSED STRATEGY as an ERI comment on the ticket and the person is notified with the ticket's link.
   The person resumes the ticket in a Code chat with the ticket's own ERI Code actions (SPEC §85). Nothing
   merges, deploys or changes: the ticket only gets a comment.

Guard rails: a per-day cap for each job, the same title again (still open) gets a COMMENT instead of a new
ticket, a secret-looking text is refused, e-mail addresses and phone numbers are masked, a run that already read
the person's private data (mail, calendar...) may only write into a project of the person's own personal space.
Reversible: closing the ticket (the undo log declares `ticket_trash`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from .. import datadir
from ..speaker import speaker_name
from ..tool_core import ServerTool, ToolContext, register, report
from . import client
from . import report as ticket_report
from .client import TicketError

log = logging.getLogger("brain-assist.ticket-open")

NAME = "ticket_open"
VIA = "eri:job"
ERI = "agent:eri"                          # tickets.ERI_ACTOR (the one agent assignee eri-brain-api accepts, SPEC §85)
STORE_FILE = "inbox_tickets.sqlite"
TITLE_MAX = 120
BODY_MAX = 4000
PRIORITY = {"low": "low", "normal": "medium", "high": "high"}
CLOSED = ("done", "cancelled")

STRATEGY_TASK = (
    "[A scheduled job opened this ticket for you to investigate. Work read-only: use your tools to check the facts, "
    "then write a PROPOSED STRATEGY as a short report: what is going on and the evidence, the options, the one you "
    "recommend, the steps, the risks and what to verify. You cannot and must not change anything, and you open no "
    "tickets. The person reads this on the ticket and decides.]\n{key} · {title}\n\n{body}")
STRATEGY_FAILED = "The investigation did not complete ({why}). The ticket is open: ask {name} to look at it, or close it."

_TASKS: Set["asyncio.Task[None]"] = set()
_SEM: Optional[asyncio.Semaphore] = None


def per_day() -> int:
    """`SCHEDULES_INBOX_TICKETS_PER_DAY`: tickets one job may open in 24 h (0 = the tool is off)."""
    try:
        return max(0, int(os.getenv("SCHEDULES_INBOX_TICKETS_PER_DAY", "4")))
    except ValueError:
        return 4


def dedupe_days() -> int:
    try:
        return max(0, int(os.getenv("SCHEDULES_INBOX_TICKETS_DEDUPE_DAYS", "14")))
    except ValueError:
        return 14


def project_ref() -> str:
    """`SCHEDULES_INBOX_TICKET_PROJECT`: key, slug or name of the project used when the model names none
    (default: the one of `ticket_report`)."""
    return (os.getenv("SCHEDULES_INBOX_TICKET_PROJECT") or ticket_report.project_ref()).strip()


def offered(p: Any) -> bool:
    """A schedule's own principal in the personal space, with the switch on: never a chat, a channel token or a
    work-space turn."""
    from ..schedules import capability
    uid = getattr(p, "user_id", "") or ""
    if not capability.enabled() or getattr(p, "space", None) is not None or per_day() <= 0:
        return False
    return bool(uid) and uid not in ("family", "secretary") and str(getattr(p, "token_name", "") or "").startswith("schedule:")


# ── ledger (daily cap per job, duplicates) ──────────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS inbox_tickets (
  person TEXT NOT NULL, job TEXT NOT NULL, title_key TEXT NOT NULL, ticket_key TEXT NOT NULL,
  space_id TEXT NOT NULL, created REAL NOT NULL)"""


def _db() -> sqlite3.Connection:
    path = os.getenv("INBOX_TICKETS_STORE") or os.path.join(datadir.data_dir(), STORE_FILE)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.execute(_SCHEMA)
    c.execute("CREATE INDEX IF NOT EXISTS inbox_tickets_p ON inbox_tickets(person, created)")
    return c


def _exec(sql: str, args: tuple = ()) -> List[tuple]:
    c = _db()
    try:
        with c:
            return c.execute(sql, args).fetchall()
    finally:
        c.close()


def _today(person: str, job: str, now: float) -> int:
    return int(_exec("SELECT COUNT(*) FROM inbox_tickets WHERE person=? AND job=? AND created>?",
                     (person, job, now - 86400))[0][0])


def _same(person: str, tkey: str, now: float) -> Optional[Tuple[str, str]]:
    days = dedupe_days()
    if days <= 0:
        return None
    rows = _exec("SELECT ticket_key, space_id FROM inbox_tickets WHERE person=? AND title_key=? AND created>? "
                 "ORDER BY created DESC LIMIT 1", (person, tkey, now - days * 86400))
    return (rows[0][0], rows[0][1]) if rows else None


def _remember(person: str, job: str, tkey: str, key: str, space_id: str, now: float) -> None:
    _exec("INSERT INTO inbox_tickets (person, job, title_key, ticket_key, space_id, created) VALUES (?,?,?,?,?,?)",
          (person, job, tkey, key, space_id, now))
    _exec("DELETE FROM inbox_tickets WHERE created<?", (now - 60 * 86400,))


# ── target ───────────────────────────────────────────────────────────────────

async def _project(ctx: ToolContext, ref: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """(the project, "") or (None, why): a project of the codebase list the person reaches. A run that already read
    private data writes only into the person's personal space (a shared project would carry it to others)."""
    from ..tools import code_task
    try:
        cands = await code_task.candidates(ctx.principal)
    except Exception as e:                                       # noqa: BLE001 - a lookup must not break the run
        log.info("ticket_open: project lookup failed (%s)", type(e).__name__)
        return None, "The ticket store cannot be reached right now."
    hit = code_task.match(cands, ref or project_ref())
    if not hit:
        return None, "No ticket project matching that name is set up for this person."
    if getattr(ctx, "private_read", False) and not hit[0].get("personal"):
        return None, ("This run already read the person's private data, so it may open a ticket only in a project of "
                      "their own personal space. Nothing was created; describe it in your report instead.")
    return hit[0], ""


async def _agent(ctx: ToolContext, ref: str) -> Tuple[str, str, str]:
    """(agent id for the investigation, label, "") or ("", "", why). Empty `ref` = the Code agent (plain ERI)."""
    ref = " ".join(str(ref or "").split())
    if not ref or ref.casefold() in ("eri", "code", "default"):
        return "", "eri", ""
    from ..agents import service as agents
    from ..history import service as history
    try:
        acc = await history.access(ctx.principal)
        mine = agents.store().list([ctx.principal.user_id], include_public=False, archived=False, space_id=None)
    except Exception as e:                                       # noqa: BLE001
        log.info("ticket_open: agent lookup failed (%s)", type(e).__name__)
        return "", "", "The agents cannot be listed right now."
    want = ref.casefold().lstrip("@")
    for a in mine:
        if want in (str(a["id"]).casefold(), " ".join(str(a.get("name") or "").split()).casefold(),
                    str((a.get("meta") or {}).get("alias") or "").casefold()):
            try:
                agents.usable(a["id"], acc)
            except Exception:                                    # noqa: BLE001
                break
            return a["id"], ticket_report._label(a.get("name") or "agent") or "agent", ""
    return "", "", f"No agent of the person is named «{ref[:40]}». Leave agent empty for the Code agent."


# ── the tool ─────────────────────────────────────────────────────────────────

async def _handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not offered(ctx.principal) or (ctx.channel or {}).get("capability") != "inbox":
        return "Tool not available here."
    title = " ".join(str(args.get("title") or "").split())[:TITLE_MAX]
    desc = str(args.get("description") or "").strip()
    if not title or not desc:
        return "title and description are required: say what you found, the evidence, and what should be decided."
    if ticket_report.has_secret(title) or ticket_report.has_secret(desc):
        report(source="mem0:tickets", err="ticket_open.secret")
        return ticket_report.SECRET_REFUSAL
    prio = str(args.get("priority") or "normal").strip().lower()
    if prio not in PRIORITY:
        return "priority: low, normal or high."
    person = ctx.principal.user_id
    job = str((ctx.channel or {}).get("schedule_id") or "")
    now = time.time()
    tkey = ticket_report.title_key(title)
    project, why = await _project(ctx, str(args.get("project") or ""))
    if project is None:
        report(source="mem0:tickets", err="ticket_open.no_project")
        return why
    agent_id, agent_label, why = await _agent(ctx, str(args.get("agent") or ""))
    if why:
        return why
    body = (ticket_report.mask_personal(desc)[:BODY_MAX]
            + f"\n\n— Opened by the scheduled job «{str((ctx.channel or {}).get('job_name') or '')[:60]}» through {speaker_name(person)}. "
              f"Assigned for investigation to: {agent_label}. Nothing was changed; a proposed strategy follows as a comment.")
    sid = project["space_id"]
    prior = _same(person, tkey, now)
    if prior is not None and prior[1] == sid:
        ref = await _open_ticket(person, sid, prior[0])
        if ref is not None:
            try:
                await client.call("POST", client.space_path(sid, "tickets", ref["id"], "comments"), as_user=person,
                                  via=VIA, json={"body": f"The job «{str((ctx.channel or {}).get('job_name') or '')[:60]}» "
                                                         f"saw this again:\n\n{ticket_report.mask_personal(desc)[:BODY_MAX]}"})
            except TicketError as e:
                report(source="mem0:tickets", err="ticket_open.failed")
                return f"{NAME}: could not comment on {prior[0]} ({e.code})."
            report(source="mem0:tickets", results=1)
            return f"An open ticket with this title already exists ({prior[0]}): added a comment instead of a new ticket."
    if _today(person, job, now) >= per_day():
        report(source="mem0:tickets", err="ticket_open.limit")
        return (f"Limit reached: {per_day()} tickets per day for this job. Nothing was created; "
                "say in your report what else needs a ticket.")
    labels = ["job-inbox", "agent:" + agent_label, "job:" + (ticket_report._label(job) or "job")]
    payload = {"title": ticket_report.mask_personal(title), "body": body, "type": "task", "priority": PRIORITY[prio],
               "labels": labels, "assignee": ERI}
    try:
        t = await client.call("POST", client.space_path(sid, "projects", project["id"], "tickets"), as_user=person,
                              via=VIA, json=payload,
                              headers={"Idempotency-Key": f"eri-inbox-{tkey}-{ticket_report._label(job)[:12]}-{int(now // 86400)}"})
    except TicketError as e:
        report(source="mem0:tickets", err="ticket_open.failed")
        return f"{NAME}: the ticket was not created ({e.code}). Nothing was started."
    key = str((t or {}).get("key") or "")
    tid = str((t or {}).get("id") or "")
    _remember(person, job, tkey, key, sid, now)
    report(source="mem0:tickets", results=1)
    if tid:
        _spawn(ctx.principal, {**(t or {}), "body": body}, sid, person, agent_id)
    return (f"Ticket {key} opened: «{title}». The agent «{agent_label}» will investigate and post a proposed strategy "
            "on it; the person is notified. Nothing else was started.")


async def _open_ticket(person: str, sid: str, key: str) -> Optional[Dict[str, Any]]:
    """The ticket `key` when it exists and is still open, else None (a closed one is not commented: a new one opens)."""
    try:
        t = await client.call("GET", client.space_path(sid, "tickets", key), as_user=person, via=VIA)
    except TicketError:
        return None
    if not t or not t.get("id") or t.get("status_category") in CLOSED:
        return None
    return t


# ── the investigation (background) ───────────────────────────────────────────

def _spawn(p: Any, ticket: Dict[str, Any], sid: str, person: str, agent_id: str) -> None:
    task = asyncio.get_event_loop().create_task(_investigate(p, ticket, sid, person, agent_id))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


async def _investigate(p: Any, ticket: Dict[str, Any], sid: str, person: str, agent_id: str) -> None:
    """Never raises. One at a time (the model is one GPU); the run is the agent's own, class `read`."""
    global _SEM
    from .. import notify
    from ..schedules import runner
    if _SEM is None:
        _SEM = asyncio.Semaphore(1)
    key, tid = str(ticket.get("key") or ""), str(ticket.get("id") or "")
    text, error = "", ""
    async with _SEM:
        try:
            agent = await runner.resolve_agent(p, agent_id)
            c = runner.cfg()
            sch = {"id": "ticket-open", "owner": person, "name": str(ticket.get("title") or "")[:80],
                   "capability": "read", "last_result": None,
                   "prompt": STRATEGY_TASK.format(key=key, title=ticket.get("title") or "", body=str(ticket.get("body") or "")[:6000])}
            limit = min(float(c["default_runtime"]), c["max_runtime"])
            text, _steps, _used, _model = await asyncio.wait_for(runner._loop(p, sch, agent, c, "", usage={}), timeout=limit)
            if not text:
                error = "the agent produced no report"
        except asyncio.TimeoutError:
            error = "time limit reached"
        except Exception as e:                                   # noqa: BLE001 - a failure is reported, never lost
            log.exception("ticket_open: investigation of %s failed", key)
            error = type(e).__name__
    body = text[:8000] if text else STRATEGY_FAILED.format(why=error, name=speaker_name(person))
    try:
        await client.call("POST", client.space_path(sid, "tickets", tid, "comments"), as_user=person, via=VIA,
                          json={"body": body, "as_eri": True})
    except Exception:                                            # noqa: BLE001
        log.exception("ticket_open: comment on %s not posted", key)
    try:
        await notify.notify(person, {"title": (f"{key}: proposed strategy" if text else f"{key}: investigation incomplete"),
                                     "body": (text or STRATEGY_FAILED.format(why=error, name=speaker_name(person)))[:300], "type": "system",
                                     "deep_link": f"brain://work/tickets/{tid}"},
                            category="job", source="schedule")
    except Exception:                                            # noqa: BLE001
        log.exception("ticket_open: notification for %s failed", key)


register(ServerTool(
    NAME,
    "Open a ticket assigned to an agent that will investigate and post a PROPOSED STRATEGY on it; the person is "
    "notified and resumes it in a Code chat. Use it for something that needs real investigation or a decision "
    "(a bug you spotted, a recurring problem), not for a reminder (use task_add). description: what you found, the "
    "evidence, what should be decided; never a password, key or token. agent: name of one of the person's agents, "
    "empty = the Code agent. project: optional name. priority: low, normal (default) or high. A couple per run at "
    "most; the same open title gets a comment instead. Nothing is changed by it.",
    {"type": "object", "properties": {
        "title": {"type": "string", "description": "one line, what to look into"},
        "description": {"type": "string", "description": "what you found, the evidence, what to decide"},
        "agent": {"type": "string", "description": "one of the person's agents; empty = the Code agent"},
        "project": {"type": "string"},
        "priority": {"type": "string", "enum": list(PRIORITY)}},
     "required": ["title", "description"]},
    _handle, source="mem0:tickets", allow=offered, idempotency="key", idem_fields=("title",),
    ability="open a ticket for an agent to investigate"))
