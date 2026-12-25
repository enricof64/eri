# SPDX-License-Identifier: MPL-2.0
"""ERI's ticket tools (SPEC §59, design work-phase2 §8.1).

Offered only in a WORK space (never in the personal tool block: the personal
prompt stays byte-identical), after the role's built-in and device tools, so
the prefix shared with the personal block stays cached. Everything goes to
eri-brain-api AS the person speaking (``spaces.person``): their membership, project
scope and capabilities decide, not the space's scope.

Writes are two-step like the calendar writes (SPEC §35, §47): the first call
returns a DRAFT and a Yes/No card; only a second call with ``confirm_id``, in
a later turn whose message is an explicit «sì», writes. A draft belongs to the
person and the space that made it. An update carries the ticket's version
read at draft time: if someone changed the ticket meanwhile, nothing is
written and ERI is told to read it again.

Text of tickets and comments written outside the space's members (``trust``
other than ``member``, e.g. a synced GitHub issue) reaches the model wrapped
as untrusted data (SPEC §39).
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .. import idempotency, mail_rules, spaces
from ..tool_core import ServerTool, ToolContext, register, report
from ..untrusted import wrap_untrusted
from . import client
from .client import TicketError

NAMES = ("ticket_list", "ticket_get", "ticket_create", "ticket_update", "ticket_comment")
DRAFT_TTL_S = 600
LIST_MAX = 20
COMMENTS_SHOWN = 10
BODY_SHOWN = 3000

PRIORITY_IT = {"none": "", "low": "bassa", "medium": "media", "high": "alta", "urgent": "urgente"}
TYPE_IT = {"bug": "bug", "feature": "funzionalità", "task": "attività", "chore": "manutenzione",
           "question": "domanda"}
_AGENT_RE = re.compile(r"[a-z0-9_-]{1,40}")
WORK_ONLY = "Tool available only in a work space."


def offer(p: Any, allowed_tools: Any) -> List[str]:
    """The ticket tools a turn of `p` is offered: all of them in a work space
    for the chat clients (no closed channel profile), none otherwise."""
    if getattr(p, "space", None) is None or allowed_tools is not None:
        return []
    return list(NAMES)


def _where(ctx: ToolContext) -> Optional[Tuple[str, str]]:
    """(space id, person) of a work turn; None in the personal space."""
    sp = getattr(ctx.principal, "space", None)
    if sp is None:
        return None
    return sp.id, spaces.person(ctx.principal)


async def _call(ctx: ToolContext, method: str, path: str, **kw) -> Any:
    sid, who = _where(ctx)  # type: ignore[misc]
    aid = (ctx.agent_id or "").strip().lower()
    via = f"eri:{aid}" if _AGENT_RE.fullmatch(aid) else "eri"     # who acted, in the events
    return await client.call(method, path, as_user=who, via=via, **kw)


def _err_text(e: TicketError) -> str:
    known = {
        "tickets.not_found": "Ticket not found (or not visible to this user).",
        "tickets.quarantined": "Quarantined external ticket: a person must approve it in the dashboard before it can be used.",
        "project.not_found": "Project not found (or not visible to this user).",
        "space.forbidden": "The user is not allowed to do this in this project.",
        "tickets.conflict": "The ticket was changed meanwhile: read it again and prepare a new draft.",
        "tickets.project_archived": "The project is archived: no new tickets.",
        "tickets.bad_assignee": "The assignee must be a member who can see the project.",
        "tickets.bad_status": "Unknown status for this project.",
        "space.not_found": "Space not found.",
        "spaces.disabled": "Work spaces are not enabled on this server.",
    }
    report(err=e.code)
    return known.get(e.code) or f"Operation failed ({e.code})."


def _title(t: Dict[str, Any]) -> str:
    title = str(t.get("title") or "")
    if (t.get("trust") or "member") != "member":
        return wrap_untrusted(f"ticket · {t.get('key')}", title) or "(untitled)"
    return f"«{title}»"


def _line(t: Dict[str, Any], names: Dict[str, str]) -> str:
    bits = [str(t.get("key")), names.get(t.get("status") or "", t.get("status") or "")]
    if PRIORITY_IT.get(t.get("priority") or "none"):
        bits.append(f"priority {t['priority']}")
    bits.append(_title(t))
    if t.get("assignee"):
        bits.append(f"assignee: {t['assignee']}")
    if t.get("due"):
        bits.append(f"due {t['due']}")
    return " · ".join(bits)


async def _projects(ctx: ToolContext) -> List[Dict[str, Any]]:
    sid, _who = _where(ctx)  # type: ignore[misc]
    d = await _call(ctx, "GET", client.space_path(sid, "projects"))
    return [p for p in (d or {}).get("projects") or [] if p.get("status") != "archived"]


def _match_project(projects: List[Dict[str, Any]], ref: str) -> Optional[Dict[str, Any]]:
    r = (ref or "").strip().lower()
    if not r:
        return projects[0] if len(projects) == 1 else None
    for p in projects:
        if r in (str(p.get("id") or "").lower(), str(p.get("key") or "").lower(),
                 str(p.get("slug") or "").lower(), str(p.get("name") or "").strip().lower()):
            return p
    return None


def _project_list(projects: List[Dict[str, Any]]) -> str:
    return ", ".join(f"{p.get('key') or p.get('slug')} ({p.get('name')})" for p in projects) \
        or "no projects"


async def _workflow(ctx: ToolContext, sid: str, pid: str) -> List[Dict[str, Any]]:
    d = await _call(ctx, "GET", client.space_path(sid, "projects", pid, "workflow"))
    return list((d or {}).get("statuses") or [])


def _status_id(workflow: List[Dict[str, Any]], v: str) -> Optional[str]:
    s = (v or "").strip().lower()
    for x in workflow:
        if s in (x["id"], str(x.get("name") or "").lower()):
            return x["id"]
    for x in workflow:                    # «fatto», «chiuso» → the first of a category
        if s == x["category"]:
            return x["id"]
    return None


# ── drafts (the person's, in one space) ──────────────────────────────────────

@dataclass
class Draft:
    id: str
    person: str
    space_id: str
    turn_id: str
    tool: str
    fields: Dict[str, Any]
    text: str
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)


def _draft(ctx: ToolContext, tool: str, fields: Dict[str, Any], text: str) -> str:
    _purge()
    sid, who = _where(ctx)  # type: ignore[misc]
    d = Draft(uuid.uuid4().hex[:10], who, sid, ctx.turn_id, tool, fields, text)
    DRAFTS[d.id] = d
    ctx.confirm = {"id": d.id, "tool": tool, "text": text}
    report(source="mem0:tickets:draft", results=0)
    return (f"DRAFT, NOT WRITTEN YET: {text}\nAsk the user to confirm. Only if their NEXT "
            f"message says yes, call {tool} again with confirm_id=\"{d.id}\" "
            "(valid for 10 minutes). If they ask for changes, prepare a new draft.")


def _take(ctx: ToolContext, tool: str, cid: str) -> Any:
    _purge()
    sid, who = _where(ctx)  # type: ignore[misc]
    d = DRAFTS.get((cid or "").strip())
    if d is None or d.tool != tool or d.person != who or d.space_id != sid:
        return "Draft expired or unknown: prepare a new one."
    if d.turn_id and d.turn_id == ctx.turn_id:
        return "Do not confirm on your own: ask the user and wait for their reply."
    if not mail_rules.is_confirmation(ctx.user_text):
        return ("Not written: the user's message is not an explicit confirmation (yes). "
                "Ask again or prepare a new draft.")
    DRAFTS.pop(d.id, None)            # one draft, one write, even if it fails
    return d


def _labels(v: Any) -> Optional[List[str]]:
    if v is None:
        return None
    if isinstance(v, str):
        v = [x for x in v.split(",")]
    return [str(x).strip() for x in v if str(x).strip()][:20]


# ── ticket_list ──────────────────────────────────────────────────────────────

async def _list(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if _where(ctx) is None:
        return WORK_ONLY
    sid, _who = _where(ctx)  # type: ignore[misc]
    params: Dict[str, Any] = {"limit": max(1, min(int(args.get("limit") or 10), LIST_MAX))}
    try:
        project = None
        if args.get("project"):
            project = _match_project(await _projects(ctx), str(args["project"]))
            if project is None:
                return "Project not found. Projects: " + _project_list(await _projects(ctx))
            params["project"] = project["id"]
        st = str(args.get("status") or "").strip().lower()
        if st in ("backlog", "unstarted", "started", "review", "done", "cancelled"):
            params["category"] = st
        elif st in ("all", "tutti"):
            pass
        elif st:
            params["status"] = st
        else:
            params["open"] = "true"
        a = str(args.get("assignee") or "").strip().lower()
        if a:
            params["assignee"] = a
        if args.get("label"):
            params["label"] = str(args["label"])
        if args.get("query"):
            params["q"] = str(args["query"])[:200]
        d = await _call(ctx, "GET", client.space_path(sid, "tickets"), params=params)
    except TicketError as e:
        return _err_text(e)
    rows = (d or {}).get("tickets") or []
    report(source="mem0:tickets", results=len(rows))
    if not rows:
        return "No tickets found."
    return f"{len(rows)} ticket(s){' (more available)' if d.get('next_cursor') else ''}:\n" + \
        "\n".join("- " + _line(t, {}) for t in rows)


register(ServerTool(
    "ticket_list",
    "List the work space's tickets. project: key, slug or name; status: open (default), all, a "
    "status id or a category (backlog, unstarted, started, review, done, cancelled); assignee: "
    "me, none or a user_id; label; query: text; limit (≤ 20).",
    {"type": "object", "properties": {
        "project": {"type": "string"}, "status": {"type": "string"},
        "assignee": {"type": "string"}, "label": {"type": "string"},
        "query": {"type": "string"}, "limit": {"type": "integer"}}},
    _list, source="mem0:tickets", ability="work-space tickets", idempotency="natural"))


# ── ticket_get ───────────────────────────────────────────────────────────────

async def _get(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if _where(ctx) is None:
        return WORK_ONLY
    sid, _who = _where(ctx)  # type: ignore[misc]
    key = str(args.get("key") or "").strip()
    if not key:
        return "key is required (e.g. ACME-12)."
    try:
        t = await _call(ctx, "GET", client.space_path(sid, "tickets", key))
    except TicketError as e:
        return _err_text(e)
    report(source="mem0:tickets", results=1)
    external = (t.get("trust") or "member") != "member"
    head = [f"{t['key']} {_title(t)} — {t.get('type')}, "
            f"status {t.get('status')} ({t.get('status_category')})"
            + (f", priority {t['priority']}" if PRIORITY_IT.get(t.get("priority")) else ""),
            f"Project: {(t.get('project') or {}).get('key') or (t.get('project') or {}).get('slug')}; "
            f"reported by {t.get('reporter_external') or t.get('reporter')}; "
            f"assigned to {t.get('assignee') or t.get('assignee_external') or 'nobody'}"
            + (f"; due {t['due']}" if t.get("due") else "")
            + (f"; labels: {', '.join(t['labels'])}" if t.get("labels") else "")
            + f"; version {t.get('version')}"]
    body = str(t.get("body") or "")[:BODY_SHOWN]
    if body.strip():
        head.append("Description:\n" + (wrap_untrusted(f"ticket · {t['key']}", body) if external else body))
    comments = (t.get("comments") or [])[-COMMENTS_SHOWN:]
    if comments:
        lines = []
        for c in comments:
            who = c.get("author_external") or c.get("author")
            text = str(c.get("body") or "")[:1000]
            if (c.get("trust") or "member") != "member" or c.get("author_external"):
                text = wrap_untrusted(f"comment · {t['key']} · {who}", text)
            lines.append(f"- {who} ({str(c.get('created_at') or '')[:16]}): {text}")
        head.append(f"Comments (latest {len(comments)}):\n" + "\n".join(lines))
    links = t.get("links") or []
    if links:
        head.append("Links: " + "; ".join(f"{x['kind']} {x['ref']}" for x in links[:10]))
    return "\n".join(head)


register(ServerTool(
    "ticket_get",
    "Read a work-space ticket: details, description, latest comments, links. key: e.g. ACME-12.",
    {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]},
    _get, source="mem0:tickets", idempotency="natural"))


# ── ticket_create ────────────────────────────────────────────────────────────

async def _create(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if _where(ctx) is None:
        return WORK_ONLY
    sid, _who = _where(ctx)  # type: ignore[misc]
    if args.get("confirm_id"):
        d = _take(ctx, "ticket_create", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        try:
            t = await _call(ctx, "POST", client.space_path(sid, "projects", d.fields["project_id"],
                                                           "tickets"),
                            json=d.fields["body"], headers={"Idempotency-Key": "eri-" + d.id})
        except TicketError as e:
            return _err_text(e)
        report(source="mem0:tickets", results=1)
        return f"Created {t['key']}: «{t['title']}»."
    title = " ".join(str(args.get("title") or "").split())[:200]
    if not title:
        return "title is required."
    try:
        projects = await _projects(ctx)
    except TicketError as e:
        return _err_text(e)
    project = _match_project(projects, str(args.get("project") or ""))
    if project is None:
        return "Which project? Projects: " + _project_list(projects)
    body: Dict[str, Any] = {"title": title}
    for k in ("body", "type", "priority"):
        if args.get(k):
            body[k] = str(args[k])
    if args.get("assignee"):
        body["assignee"] = str(args["assignee"]).strip().lower()
    labels = _labels(args.get("labels"))
    if labels:
        body["labels"] = labels
    bits = [TYPE_IT.get(body.get("type", "task"), body.get("type", "task"))]
    if PRIORITY_IT.get(body.get("priority", "none")):
        bits.append("priorità " + PRIORITY_IT[body["priority"]])
    if body.get("assignee"):
        bits.append("assegnato a " + ("te" if body["assignee"] == "me" else body["assignee"]))
    if labels:
        bits.append("etichette " + ", ".join(labels))
    text = (f"nuovo ticket in {project.get('key') or project.get('slug')} ({project.get('name')}): "
            f"«{title}» ({'; '.join(bits)})")
    return _draft(ctx, "ticket_create", {"project_id": project["id"], "body": body}, text)


register(ServerTool(
    "ticket_create",
    "Create a ticket in a work-space project, in two steps: the first call prepares a draft to "
    "confirm; after the user's «sì» call again with confirm_id. project: key, slug or name "
    "(optional if the space has one project); type: bug, feature, task, chore, question; "
    "priority: none, low, medium, high, urgent; assignee: me or a user_id; labels.",
    {"type": "object", "properties": {
        "project": {"type": "string"}, "title": {"type": "string"}, "body": {"type": "string"},
        "type": {"type": "string"}, "priority": {"type": "string"},
        "assignee": {"type": "string"},
        "labels": {"type": "array", "items": {"type": "string"}},
        "confirm_id": {"type": "string"}}},
    _create, source="mem0:tickets", idempotency="key", idem_fields=("project", "title"), idem_when=idempotency.unconfirmed))


# ── ticket_update ────────────────────────────────────────────────────────────

async def _update(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if _where(ctx) is None:
        return WORK_ONLY
    sid, _who = _where(ctx)  # type: ignore[misc]
    if args.get("confirm_id"):
        d = _take(ctx, "ticket_update", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        try:
            t = await _call(ctx, "PATCH", client.space_path(sid, "tickets", d.fields["id"]),
                            json={**d.fields["patch"], "version": d.fields["version"]})
        except TicketError as e:
            return _err_text(e)
        report(source="mem0:tickets", results=1)
        return f"Updated {t['key']}: {d.text.split(': ', 1)[-1]}."
    key = str(args.get("key") or "").strip()
    if not key:
        return "key is required (e.g. ACME-12)."
    try:
        t = await _call(ctx, "GET", client.space_path(sid, "tickets", key))
        patch: Dict[str, Any] = {}
        changes: List[str] = []
        if args.get("status"):
            wf = await _workflow(ctx, sid, t["project_id"])
            st = _status_id(wf, str(args["status"]))
            if st is None:
                return "Unknown status. Statuses: " + ", ".join(f"{x['id']} ({x['name']})" for x in wf)
            patch["status"] = st
            changes.append(f"stato → {st}")
    except TicketError as e:
        return _err_text(e)
    if args.get("title"):
        patch["title"] = " ".join(str(args["title"]).split())[:200]
        changes.append(f"titolo → «{patch['title']}»")
    if args.get("body") is not None and str(args.get("body")) != "":
        patch["body"] = str(args["body"])
        changes.append("descrizione nuova")
    if args.get("priority"):
        patch["priority"] = str(args["priority"]).strip().lower()
        changes.append(f"priorità → {PRIORITY_IT.get(patch['priority'], patch['priority']) or 'nessuna'}")
    if "assignee" in args and args.get("assignee") is not None:
        a = str(args["assignee"]).strip().lower()
        patch["assignee"] = None if a in ("", "none", "nessuno") else a
        changes.append("assegnatario → " + (patch["assignee"] or "nessuno"))
    labels = _labels(args.get("labels"))
    if labels is not None:
        patch["labels"] = labels
        changes.append("etichette → " + (", ".join(labels) or "nessuna"))
    if not patch:
        return "Nothing to change: give status, title, body, priority, assignee or labels."
    text = f"{t['key']} {_title(t)}: " + "; ".join(changes)
    return _draft(ctx, "ticket_update", {"id": t["id"], "version": t["version"], "patch": patch}, text)


register(ServerTool(
    "ticket_update",
    "Edit a work-space ticket (status, title, description, priority, assignee, labels), in two "
    "steps: a draft, then confirm_id after the «sì». key: e.g. ACME-12; status: id or name of the "
    "status (e.g. in_progress, done); assignee: me, none or a user_id; labels: the full list.",
    {"type": "object", "properties": {
        "key": {"type": "string"}, "status": {"type": "string"}, "title": {"type": "string"},
        "body": {"type": "string"}, "priority": {"type": "string"},
        "assignee": {"type": "string"},
        "labels": {"type": "array", "items": {"type": "string"}},
        "confirm_id": {"type": "string"}}},
    _update, source="mem0:tickets", idempotency="natural"))


# ── ticket_comment ───────────────────────────────────────────────────────────

async def _comment(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if _where(ctx) is None:
        return WORK_ONLY
    sid, _who = _where(ctx)  # type: ignore[misc]
    if args.get("confirm_id"):
        d = _take(ctx, "ticket_comment", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        try:
            await _call(ctx, "POST", client.space_path(sid, "tickets", d.fields["id"], "comments"),
                        json={"body": d.fields["body"]})
        except TicketError as e:
            return _err_text(e)
        report(source="mem0:tickets", results=1)
        return f"Comment added to {d.fields['key']}."
    key = str(args.get("key") or "").strip()
    body = str(args.get("body") or "").strip()
    if not key or not body:
        return "key and body are required."
    try:
        t = await _call(ctx, "GET", client.space_path(sid, "tickets", key))
    except TicketError as e:
        return _err_text(e)
    if not (t.get("can") or {}).get("comment", True):
        return "The user cannot comment in this project."
    short = body if len(body) <= 160 else body[:159] + "…"
    return _draft(ctx, "ticket_comment", {"id": t["id"], "key": t["key"], "body": body[:20000]},
                  f"commento su {t['key']}: «{short}»")


register(ServerTool(
    "ticket_comment",
    "Add a comment to a work-space ticket, in two steps: a draft, then confirm_id after the «sì». "
    "key: e.g. ACME-12; body: the text.",
    {"type": "object", "properties": {
        "key": {"type": "string"}, "body": {"type": "string"},
        "confirm_id": {"type": "string"}}},
    _comment, source="mem0:tickets", idempotency="key", idem_fields=("key",), idem_when=idempotency.unconfirmed))
