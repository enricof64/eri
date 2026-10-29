"""Strumenti sul Second Brain: ask_brain, remember, journal_note, task_*,
calendar_list, contact_info. Ogni user_id passa da principal.ensure() (letture)
o principal.ensure_write() (scritture: se stessi + gruppi di cui si e' membri)."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from .. import brain, dates, sources
from ..config import settings
from ..errors import ApiError
from ..tasks import service as task_service
from ..tasks import tools as task_tools
from ..untrusted import wrap_untrusted
from . import ServerTool, ToolContext, clip, register, report

log = logging.getLogger("brain-assist.tools")


# ── ask_brain ────────────────────────────────────────────────────────────────
def _fmt_ask(results: List[dict], n: int = 8, ts: Any = None) -> str:
    """`ts` (SPEC §37.1): documents and wiki notes get a citation number."""
    lines = []
    cited = False
    for r in results[:n]:
        date = f" {r['date']}" if r.get("date") else ""
        who = r.get("user_id") or ""
        meta = r.get("meta") or {}
        title = meta.get("title") or ""
        head = f"[{r.get('layer', '?')}{date}{' ' + who if who else ''}]"
        if title and r.get("layer") in ("document", "knowledge"):
            head += f" «{title[:60]}»"
        if ts is not None and r.get("layer") in ("document", "knowledge"):
            num = _cite_brain(ts, r)
            if num:
                head = f"[{num}] " + head
                cited = True
        lines.append(f"{head} {(r.get('text') or '').strip()[:400]}")
    if cited:
        lines.append(sources.TOOL_HINT)
    return "\n".join(lines)


def _cite_brain(ts: Any, r: dict) -> Any:
    meta = r.get("meta") or {}
    did = str(meta.get("doc_id") or r.get("id") or "")
    src = str(meta.get("source") or ("siyuan" if r.get("layer") == "knowledge" else ""))
    if src.startswith("knowledge"):
        src = "siyuan"
    from ..brain_app import source_link
    try:
        link = source_link(src, did)
    except Exception:  # noqa: BLE001 — a link is optional
        link = None
    return ts.add_brain(did, meta.get("title") or "", src, r.get("user_id") or "", link)


def _as_data(text: str) -> str:
    """SPEC §39: what the Brain returns (documents, mail and pages it has
    indexed, notes, memories) is data; the citation hint is ours, outside."""
    hint = ""
    if text.endswith(sources.TOOL_HINT):
        text, hint = text[:-len(sources.TOOL_HINT)].rstrip("\n"), "\n" + sources.TOOL_HINT
    return (wrap_untrusted("ERI Brain (documents, memories)", text) or text) + hint


async def fast_lane(ctx: ToolContext, query: str, per_user: int = 5) -> List[dict]:
    """Ricerca veloce (~50 ms): solo memorie, per ogni utente personale dello
    scope, in parallelo. Niente documenti (il loro rerank costa 1,5 s)."""
    reg = await brain.registry()
    kinds = {u: d.get("kind", "human") for u, d in reg.get("users", {}).items()}
    users = ctx.principal.personal_users(kinds)

    async def one(u):
        try:
            return [dict(m, _user=u) for m in await brain.search_memories(query, u, per_user)]
        except ApiError:
            return []
    res = await asyncio.gather(*(one(u) for u in users))
    flat = [m for lst in res for m in lst]
    flat.sort(key=lambda m: -(m.get("score") or 0))
    return flat


def fmt_memories(mems: List[dict], n: int = 6) -> str:
    out = []
    for m in mems[:n]:
        d = ((m.get("metadata") or {}).get("valid_from") or m.get("created_at") or "")[:10]
        out.append(f"- ({m.get('_user', '')}{' ' + d if d else ''}) {(m.get('memory') or '').strip()[:240]}")
    return "\n".join(out)


def start_speculative_ask(ctx: ToolContext, query: str) -> None:
    """Fa partire /v1/ask in anticipo, in parallelo alla prima chiamata LLM."""
    p = ctx.principal
    ctx.speculative = {"query": query, "task": asyncio.create_task(
        brain.ask(query, p.user_id, include_shared=p.include_shared, limit=8))}


async def _ask_brain(ctx: ToolContext, args: Dict[str, Any]) -> str:
    query = (args.get("query") or ctx.user_text or "").strip()
    if not query:
        return "A question is required."
    p = ctx.principal
    spec = ctx.speculative or {}
    task = spec.get("task") if spec.get("query", "").strip().lower() == query.lower() else None
    if task is None:
        task = asyncio.create_task(brain.ask(query, p.user_id,
                                             include_shared=p.include_shared, limit=8))
    fast = asyncio.create_task(fast_lane(ctx, query))
    try:
        full = await asyncio.wait_for(asyncio.shield(task), timeout=settings().ask_budget_s)
        res = full.get("results") or []
        fast.cancel()
        report(source="mem0+rag", results=len(res))
        return _as_data(clip(_fmt_ask(res, ts=ctx.sources))) if res else "No results in the Brain."
    except (asyncio.TimeoutError, ApiError) as e:
        mems = await fast
        report(source="mem0(fast)", results=len(mems),
               err=None if isinstance(e, asyncio.TimeoutError) else f"ask:{e.code}")
        note = ("(fast search: documents not included due to time)"
                if isinstance(e, asyncio.TimeoutError) else "(full search unavailable)")
        return clip(f"{note}\n{fmt_memories(mems, 8)}") if mems else f"No results {note}."


register(ServerTool(
    "ask_brain",
    "Search the user's ERI Brain (memories, journal, documents, contacts, tasks, calendar, notes). Use it for any question about the person's life, people, documents, or home when the provided context is not enough.",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "natural language question"}},
     "required": ["query"]},
    _ask_brain, timeout_s=None, source="mem0+rag",
    ability="Brain memories, journal and documents",
    hint="If the «From the Brain» or «Already read» blocks are enough, answer without tools; otherwise use ask_brain for anything about the user's life."))


# ── remember / journal_note ──────────────────────────────────────────────────
async def _remember(ctx: ToolContext, args: Dict[str, Any]) -> str:
    text = (args.get("fact") or "").strip()
    if not text:
        return "Nothing to save."
    uid = ctx.principal.ensure_write(args.get("user_id"))
    cat = args.get("category") or None

    async def _bg():
        try:
            await brain.add_memory(text, uid, category=cat, infer=True)
        except Exception as e:  # noqa: BLE001 — in background: logs
            log.warning("remember failed for %s: %s", uid, e)
    # In background: mem0 extraction (infer=True) uses the LLM and takes
    # seconds. The user shouldn't wait for it to hear "ok".
    ctx.background.append(asyncio.create_task(_bg()))
    return f"Memory being saved for {uid}."


register(ServerTool(
    "remember",
    "Save a lasting fact to the ERI Brain (decision, preference, purchase, deadline, personal data). user_id: leave empty for the user, 'family' for couple/home facts.",
    {"type": "object", "properties": {
        "fact": {"type": "string", "description": "the fact, standalone sentence in third person"},
        "user_id": {"type": "string"},
        "category": {"type": "string", "enum": ["personal", "finance", "health", "homelab",
                                                 "work", "travel", "coding"]}},
     "required": ["fact"]},
    _remember, source="mem0",
    ability="saving facts and journal notes"))


async def _journal(ctx: ToolContext, args: Dict[str, Any]) -> str:
    text = (args.get("text") or "").strip()
    if not text:
        return "Nothing to record."
    uid = ctx.principal.ensure_write(args.get("user_id"))
    await brain.journal_add(text, uid)
    return "Recorded in journal."


register(ServerTool(
    "journal_note",
    "Record an event or thought in today's journal (episodic, not a lasting fact).",
    {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    _journal, source="mem0:journal"))


# ── task ─────────────────────────────────────────────────────────────────────
# SPEC §36: the caller's own task store (CalDAV on their Nextcloud, or their
# own Vikunja as an optional integration), resolved from THEIR connectors.
async def _tasks_ctx(ctx: ToolContext):
    """The caller's task store, or None (not linked). Raises nothing."""
    try:
        return await task_service.for_principal(ctx.principal)
    except ApiError:
        return None


def not_linked() -> str:
    """No task store: a failure in the tool log (ok=false), like home.not_linked."""
    report(err="tasks.not_linked")
    return task_tools.NOT_LINKED  # User-visible error from task_tools module


async def _task_list(ctx: ToolContext, args: Dict[str, Any]) -> str:
    tctx = await _tasks_ctx(ctx)
    if tctx is None:
        return not_linked()
    report(source=tctx.kind)
    return await task_tools.list_text(tctx, args)


register(ServerTool(
    "task_list", "List open tasks (optional filters: list, keywords, today/overdue/this week). "
    "Shared lists: by name («lista Casa») or shared_with=person («la lista condivisa con Anna»); "
    "assigned=«me» for tasks assigned to you. Each task has its reference in [].",
    task_tools.TASK_LIST_PARAMS, _task_list, source="tasks",
    ability="tasks"))


async def _task_add(ctx: ToolContext, args: Dict[str, Any]) -> str:
    tctx = await _tasks_ctx(ctx)
    if tctx is None:
        return not_linked()
    report(source=tctx.kind)
    return await task_tools.add_text(tctx, args)


register(ServerTool(
    "task_add", "Create a task (thing to do), with optional time, list, priority, tags, "
    "recurrence, reminder, or as a subtask of another (parent = its reference). Also in a "
    "shared list («aggiungi latte alla lista Casa») and assigned to someone in that list (assign_to).",
    task_tools.TASK_ADD_PARAMS, _task_add, source="tasks"))


# ── calendario ───────────────────────────────────────────────────────────────
def _fmt_when(ev: dict, tz: ZoneInfo) -> str:
    """«domenica 4 ottobre alle 17:59 (2026-10-04)»: day of week
    computed here (the model gets it wrong), ISO date for parameters."""
    s = ev.get("start") or ""
    try:
        if ev.get("all_day") or len(s) == 10:
            d = datetime.fromisoformat(s[:10]).date()
            return f"{dates.giorno(d)} ({s[:10]}, all day)"
        d = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(tz)
        return f"{dates.quando(d, relative=False)} ({d:%Y-%m-%d})"
    except ValueError:
        return s


async def _calendar(ctx: ToolContext, args: Dict[str, Any]) -> str:
    tz = ZoneInfo(settings().timezone)
    today = datetime.now(tz).date()
    start = (args.get("start") or today.isoformat())[:10]
    end = (args.get("end") or "")[:10]
    if not end:
        end = (datetime.fromisoformat(start).date() + timedelta(days=1)).isoformat()
    if end <= start:
        end = (datetime.fromisoformat(start).date() + timedelta(days=1)).isoformat()
    uid = ctx.principal.ensure(args.get("user_id"))
    d = await brain.calendar_events(uid, start, end)
    evs = d.get("events") or []
    report(results=len(evs))
    if not evs:
        return f"No events between {start} and {end} (exclusive)."
    lines = []
    for ev in evs[:25]:
        loc = f" @ {ev['location']}" if ev.get("location") else ""
        lines.append(f"- {_fmt_when(ev, tz)} {ev.get('summary', '')}{loc} [{ev.get('owner', '')}]")
    return f"Events {start} → {end} (exclusive):\n" + "\n".join(lines)


register(ServerTool(
    "calendar_list",
    "Calendar events in a date range. start/end YYYY-MM-DD; end is exclusive (for 'tomorrow' start=tomorrow, end=day-after-tomorrow). Default: today.",
    {"type": "object", "properties": {
        "start": {"type": "string"}, "end": {"type": "string"}}},
    # titles, places and invites are written by others: data (SPEC §39)
    _calendar, source="caldav", untrusted="calendar (events and invites)",
    ability="calendar"))


# ── contatti ─────────────────────────────────────────────────────────────────
def _fmt_contact(d: dict) -> str:
    """`d` is the response from /v1/crm/contacts/{id}: {contact, fields,
    addresses, activities, notes, reminders, tags}; or a list entry."""
    c = d.get("contact") if isinstance(d.get("contact"), dict) else d
    info = c.get("information") if isinstance(c.get("information"), dict) else {}
    out = [c.get("complete_name") or c.get("name") or "?"]
    career = info.get("career") or {}
    for k in ("job", "company"):
        v = career.get(k) or c.get(k)
        if v:
            out.append(f"{k}: {v}")
    if c.get("description") and c.get("description") != "None":
        out.append(f"description: {c['description']}")
    bd = ((info.get("dates") or {}).get("birthdate") or {}).get("date")
    if bd:
        out.append(f"birth: {str(bd)[:10]}")
    rels = info.get("relationships") or {}
    for kind, grp in rels.items():
        for rc in (grp or {}).get("contacts") or []:
            rel = (rc.get("relationship") or {}).get("name") or kind
            nm = (rc.get("contact") or {}).get("complete_name") or ""
            if nm:
                out.append(f"relationship ({rel}): {nm}")
    for f in (d.get("fields") or [])[:8]:
        t = (f.get("contact_field_type") or {}).get("name") or f.get("type") or ""
        out.append(f"{t}: {f.get('content') or f.get('data') or ''}")
    for a in (d.get("addresses") or [])[:2]:
        if isinstance(a, dict):
            out.append("address: " + ", ".join(str(a.get(k)) for k in
                                                ("street", "city", "country") if a.get(k)))
    for n in (d.get("notes") or [])[:3]:
        body = n.get("body") if isinstance(n, dict) else str(n)
        if body:
            out.append(f"note: {body[:200]}")
    for a in (d.get("activities") or [])[:3]:
        if isinstance(a, dict):
            out.append(f"activity {str(a.get('happened_at', ''))[:10]}: {(a.get('summary') or '')[:120]}")
    return "\n".join(out)


async def _contact(ctx: ToolContext, args: Dict[str, Any]) -> str:
    name = (args.get("name") or "").strip()
    if not name:
        return "A name is required."
    uid = ctx.principal.user_id
    d = await brain.contacts(uid, query=name, limit=5)
    cs = d.get("contacts") or []
    report(results=len(cs))
    if not cs:
        return f"No contacts for '{name}'."
    try:
        detail = await brain.contact(uid, cs[0]["id"])
        main = _fmt_contact(detail)
    except (ApiError, KeyError):
        main = _fmt_contact(cs[0])
    others = ", ".join(c.get("name", "") for c in cs[1:4])
    return clip(main + (f"\nOther matches: {others}" if others else ""), 2500)


register(ServerTool(
    "contact_info",
    "Profile of a person in the address book (Monica): phone, email, birthday, notes, relationships.",
    {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    _contact, source="monica",
    ability="contacts"))
