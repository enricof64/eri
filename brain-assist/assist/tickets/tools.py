"""ERI's ticket tools (SPEC §59, design work-phase2 §8.1).

Offered only in a WORK space (never in the personal tool block: the personal
prompt stays byte-identical), after the role's built-in and device tools, so
the prefix shared with the personal block stays cached. Everything goes to
mem0-api AS the person speaking (``spaces.person``): their membership, project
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

from .. import mail_rules, spaces
from ..tools import ServerTool, ToolContext, register, report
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
WORK_ONLY = "Strumento disponibile solo in uno spazio di lavoro."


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
        "tickets.not_found": "Ticket non trovato (o non visibile per te).",
        "project.not_found": "Progetto non trovato (o non visibile per te).",
        "space.forbidden": "Non hai il permesso per questa operazione in questo progetto.",
        "tickets.conflict": "Il ticket è stato modificato nel frattempo: rileggilo e prepara una nuova bozza.",
        "tickets.project_archived": "Il progetto è archiviato: niente nuovi ticket.",
        "tickets.bad_assignee": "L'assegnatario deve essere un membro che vede il progetto.",
        "tickets.bad_status": "Stato sconosciuto per questo progetto.",
        "space.not_found": "Spazio non trovato.",
        "spaces.disabled": "Gli spazi di lavoro non sono attivi su questo server.",
    }
    report(err=e.code)
    return known.get(e.code) or f"Operazione non riuscita ({e.code})."


def _title(t: Dict[str, Any]) -> str:
    title = str(t.get("title") or "")
    if (t.get("trust") or "member") != "member":
        return wrap_untrusted(f"ticket · {t.get('key')}", title) or "(senza titolo)"
    return f"«{title}»"


def _line(t: Dict[str, Any], names: Dict[str, str]) -> str:
    bits = [str(t.get("key")), names.get(t.get("status") or "", t.get("status") or "")]
    if PRIORITY_IT.get(t.get("priority") or "none"):
        bits.append(PRIORITY_IT[t["priority"]])
    bits.append(_title(t))
    if t.get("assignee"):
        bits.append(f"assegnato: {t['assignee']}")
    if t.get("due"):
        bits.append(f"scade {t['due']}")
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
        or "nessun progetto"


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
    return (f"BOZZA, NON ANCORA SCRITTA: {text}\nChiedi conferma all'utente. Solo se nel suo "
            f"PROSSIMO messaggio risponde sì, richiama {tool} con confirm_id=\"{d.id}\" "
            "(vale 10 minuti). Se chiede modifiche, prepara una nuova bozza.")


def _take(ctx: ToolContext, tool: str, cid: str) -> Any:
    _purge()
    sid, who = _where(ctx)  # type: ignore[misc]
    d = DRAFTS.get((cid or "").strip())
    if d is None or d.tool != tool or d.person != who or d.space_id != sid:
        return "Bozza scaduta o sconosciuta: preparane una nuova."
    if d.turn_id and d.turn_id == ctx.turn_id:
        return "Non confermare da solo: chiedi all'utente e aspetta la sua risposta."
    if not mail_rules.is_confirmation(ctx.user_text):
        return ("Non scritto: il messaggio dell'utente non è una conferma esplicita (sì). "
                "Chiedi di nuovo o prepara una nuova bozza.")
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
                return "Progetto non trovato. Progetti: " + _project_list(await _projects(ctx))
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
        return "Nessun ticket trovato."
    return f"{len(rows)} ticket{' (ce ne sono altri)' if d.get('next_cursor') else ''}:\n" + \
        "\n".join("- " + _line(t, {}) for t in rows)


register(ServerTool(
    "ticket_list",
    "Elenca i ticket dello spazio di lavoro. project: chiave, slug o nome; status: aperti "
    "(default), all, un id di stato o una categoria (backlog, unstarted, started, review, done, "
    "cancelled); assignee: me, none o un user_id; label; query: testo; limit (≤ 20).",
    {"type": "object", "properties": {
        "project": {"type": "string"}, "status": {"type": "string"},
        "assignee": {"type": "string"}, "label": {"type": "string"},
        "query": {"type": "string"}, "limit": {"type": "integer"}}},
    _list, source="mem0:tickets"))


# ── ticket_get ───────────────────────────────────────────────────────────────

async def _get(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if _where(ctx) is None:
        return WORK_ONLY
    sid, _who = _where(ctx)  # type: ignore[misc]
    key = str(args.get("key") or "").strip()
    if not key:
        return "Serve key (es. ACME-12)."
    try:
        t = await _call(ctx, "GET", client.space_path(sid, "tickets", key))
    except TicketError as e:
        return _err_text(e)
    report(source="mem0:tickets", results=1)
    external = (t.get("trust") or "member") != "member"
    head = [f"{t['key']} {_title(t)} — {TYPE_IT.get(t.get('type'), t.get('type'))}, "
            f"stato {t.get('status')} ({t.get('status_category')})"
            + (f", priorità {PRIORITY_IT[t['priority']]}" if PRIORITY_IT.get(t.get("priority")) else ""),
            f"Progetto: {(t.get('project') or {}).get('key') or (t.get('project') or {}).get('slug')}; "
            f"segnalato da {t.get('reporter_external') or t.get('reporter')}; "
            f"assegnato a {t.get('assignee') or t.get('assignee_external') or 'nessuno'}"
            + (f"; scade {t['due']}" if t.get("due") else "")
            + (f"; etichette: {', '.join(t['labels'])}" if t.get("labels") else "")
            + f"; versione {t.get('version')}"]
    body = str(t.get("body") or "")[:BODY_SHOWN]
    if body.strip():
        head.append("Descrizione:\n" + (wrap_untrusted(f"ticket · {t['key']}", body) if external else body))
    comments = (t.get("comments") or [])[-COMMENTS_SHOWN:]
    if comments:
        lines = []
        for c in comments:
            who = c.get("author_external") or c.get("author")
            text = str(c.get("body") or "")[:1000]
            if (c.get("trust") or "member") != "member" or c.get("author_external"):
                text = wrap_untrusted(f"commento · {t['key']} · {who}", text)
            lines.append(f"- {who} ({str(c.get('created_at') or '')[:16]}): {text}")
        head.append(f"Commenti (ultimi {len(comments)}):\n" + "\n".join(lines))
    links = t.get("links") or []
    if links:
        head.append("Collegamenti: " + "; ".join(f"{x['kind']} {x['ref']}" for x in links[:10]))
    return "\n".join(head)


register(ServerTool(
    "ticket_get",
    "Legge un ticket dello spazio di lavoro: dettagli, descrizione, ultimi commenti, collegamenti. "
    "key: es. ACME-12.",
    {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]},
    _get, source="mem0:tickets"))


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
        return f"Creato {t['key']}: «{t['title']}»."
    title = " ".join(str(args.get("title") or "").split())[:200]
    if not title:
        return "Serve title."
    try:
        projects = await _projects(ctx)
    except TicketError as e:
        return _err_text(e)
    project = _match_project(projects, str(args.get("project") or ""))
    if project is None:
        return "In quale progetto? Progetti: " + _project_list(projects)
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
    "Crea un ticket in un progetto dello spazio di lavoro, in due passi: la prima chiamata prepara "
    "una bozza da far confermare; dopo il «sì» dell'utente richiamalo con confirm_id. project: "
    "chiave, slug o nome (facoltativo se lo spazio ha un solo progetto); type: bug, feature, task, "
    "chore, question; priority: none, low, medium, high, urgent; assignee: me o un user_id; labels.",
    {"type": "object", "properties": {
        "project": {"type": "string"}, "title": {"type": "string"}, "body": {"type": "string"},
        "type": {"type": "string"}, "priority": {"type": "string"},
        "assignee": {"type": "string"},
        "labels": {"type": "array", "items": {"type": "string"}},
        "confirm_id": {"type": "string"}}},
    _create, source="mem0:tickets"))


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
        return f"Aggiornato {t['key']}: {d.text.split(': ', 1)[-1]}."
    key = str(args.get("key") or "").strip()
    if not key:
        return "Serve key (es. ACME-12)."
    try:
        t = await _call(ctx, "GET", client.space_path(sid, "tickets", key))
        patch: Dict[str, Any] = {}
        changes: List[str] = []
        if args.get("status"):
            wf = await _workflow(ctx, sid, t["project_id"])
            st = _status_id(wf, str(args["status"]))
            if st is None:
                return "Stato sconosciuto. Stati: " + ", ".join(f"{x['id']} ({x['name']})" for x in wf)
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
        return "Niente da cambiare: indica status, title, body, priority, assignee o labels."
    text = f"{t['key']} {_title(t)}: " + "; ".join(changes)
    return _draft(ctx, "ticket_update", {"id": t["id"], "version": t["version"], "patch": patch}, text)


register(ServerTool(
    "ticket_update",
    "Modifica un ticket dello spazio di lavoro (stato, titolo, descrizione, priorità, "
    "assegnatario, etichette), in due passi: bozza, poi confirm_id dopo il «sì». key: es. ACME-12; "
    "status: id o nome dello stato (es. in_progress, done); assignee: me, none o un user_id; "
    "labels: l'elenco completo.",
    {"type": "object", "properties": {
        "key": {"type": "string"}, "status": {"type": "string"}, "title": {"type": "string"},
        "body": {"type": "string"}, "priority": {"type": "string"},
        "assignee": {"type": "string"},
        "labels": {"type": "array", "items": {"type": "string"}},
        "confirm_id": {"type": "string"}}},
    _update, source="mem0:tickets"))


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
        return f"Commento aggiunto a {d.fields['key']}."
    key = str(args.get("key") or "").strip()
    body = str(args.get("body") or "").strip()
    if not key or not body:
        return "Servono key e body."
    try:
        t = await _call(ctx, "GET", client.space_path(sid, "tickets", key))
    except TicketError as e:
        return _err_text(e)
    if not (t.get("can") or {}).get("comment", True):
        return "Non puoi commentare in questo progetto."
    short = body if len(body) <= 160 else body[:159] + "…"
    return _draft(ctx, "ticket_comment", {"id": t["id"], "key": t["key"], "body": body[:20000]},
                  f"commento su {t['key']}: «{short}»")


register(ServerTool(
    "ticket_comment",
    "Aggiunge un commento a un ticket dello spazio di lavoro, in due passi: bozza, poi "
    "confirm_id dopo il «sì». key: es. ACME-12; body: il testo.",
    {"type": "object", "properties": {
        "key": {"type": "string"}, "body": {"type": "string"},
        "confirm_id": {"type": "string"}}},
    _comment, source="mem0:tickets"))
