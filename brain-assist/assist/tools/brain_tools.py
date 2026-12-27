# SPDX-License-Identifier: MPL-2.0
"""Tools on the Second Brain: ask_brain, remember, journal_note, task_*,
calendar_list, contact_info. Every user_id goes through principal.ensure() (reads)
or principal.ensure_write() (writes: oneself + groups one is a member of)."""
from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

from brain_core import categories as _categories
from .. import brain, caller, crm_privacy, dates, sources, spaces
from ..config import settings
from ..errors import ApiError
from ..tasks import service as task_service
from ..tasks import tools as task_tools
from ..untrusted import machine_block, wrap_untrusted
from ..tool_core import ServerTool, ToolContext, clip, register, report
from . import packs as packs_mod

log = logging.getLogger("brain-assist.tools")


# ── ask_brain ────────────────────────────────────────────────────────────────
# SPEC §163: a memory is a note distilled from an earlier chat — sometimes from
# ERI's own wrong answer — and the model trusted it over the document it had
# just read. One line wherever memories reach the model.
MEMORY_NOTE = ("Memories are notes remembered from earlier chats and may be outdated or wrong: "
               "on a number, date or clause a document wins. A memory tagged «not confirmed» or "
               "«do not assert» is not a fact about the person: do not state it as known.")


# Absolute / exclusive preferences are the facts a distiller makes up from a quiz option
# or a list: unless the person confirmed them, the model must not assert them.
_PREF = re.compile(r"\b(prefer\w*|likes?|loves?|hates?|dislikes?|wants?|avoids?|never|always|only|"
                   r"preferisc\w*|ama|amo|odia|detesta|vuole|evita|sempre|mai|solo|soltanto|"
                   r"pr[ée]f[èe]re\w*|aime|d[ée]teste|jamais|toujours|seulement|non (?:vuole|mette|usa)|"
                   r"(?:doesn|does|do|don)['’]?t)\b", re.I)


def unverified(m: dict) -> bool:
    """A memory nobody said or confirmed: from a document, or a chat the person did not
    author (SPEC §727). `provenance` comes from eri-brain-api; without it, nothing is claimed."""
    p = m.get("provenance") or {}
    if not p or p.get("confirmed_at") or p.get("kind") == "stated":
        return False
    if p.get("kind") == "conversation" and p.get("said_by") == "person":
        return False
    return p.get("kind") in ("document", "conversation", "imported", "derived", "unknown")


def prefetch_safe(mems: List[dict]) -> List[dict]:
    """SPEC §727: what is injected unasked into a turn. An unverified preference/absolute
    (from a document, a synthesis or a chat nobody confirmed) is left out: a lower weight only
    reorders it. ask_brain still shows it, tagged «do not assert»."""
    out = []
    for m in mems:
        p = m.get("provenance") or {}
        if (unverified(m) or (p.get("kind") == "scenario" and not p.get("confirmed_at"))) \
                and _PREF.search(m.get("memory") or ""):
            continue
        out.append(m)
    return out


def mem_tag(m: dict, text: str) -> str:
    """Label for the model: eri-brain-api's, plus «not confirmed» when it is missing, plus
    «unverified, do not assert» for an unconfirmed preference/absolute."""
    lab = (m.get("provenance") or {}).get("label") or ""
    if unverified(m):
        if "confirmed" not in lab and "unconfirmed" not in lab:
            lab = (lab + ", " if lab else "") + "not confirmed"
        if _PREF.search(text) and "do not assert" not in lab:
            lab += "; unverified, do not assert"
    return lab


# N1: the RAG chunk is 800 characters and the reranker paid to pick it; the model used to see the first 400 (the
# clause or figure in the second half vanished). Full chunk up to ASK_HIT_CHARS, shrinking only to keep the whole
# answer within ASK_RESULT_CHARS (more than the 4000 of other tools: this is the one that carries the evidence).
ASK_HIT_CHARS = int(os.getenv("ASK_HIT_CHARS", "900") or 900)
ASK_RESULT_CHARS = int(os.getenv("ASK_RESULT_CHARS", "6200") or 6200)


def hit_chars(count: int) -> int:
    """Characters of each hit's text when `count` hits are shown: never below 400, never above ASK_HIT_CHARS."""
    return max(400, min(ASK_HIT_CHARS, (ASK_RESULT_CHARS - 200 * max(count, 1)) // max(count, 1)))


def _fmt_ask(results: List[dict], n: int = 8, ts: Any = None) -> str:
    """`ts` (SPEC §37.1): documents and wiki notes get a citation number."""
    lines = []
    cited = False
    HIT_CHARS = hit_chars(len(results[:n]))
    for r in results[:n]:
        date = f" {r['date']}" if r.get("date") else ""
        who = r.get("user_id") or ""
        meta = r.get("meta") or {}
        title = meta.get("title") or ""
        head = f"[{r.get('layer', '?')}{date}{' ' + who if who else ''}]"
        if title and r.get("layer") in ("document", "knowledge"):
            head += f" «{title[:60]}»"
        if r.get("layer") == "memory" and (r.get("provenance") or {}).get("label"):
            # SPEC §166: where the fact comes from; §727: and whether anybody confirmed it
            head += f" ({mem_tag(r, r.get('text') or '')})"
        pg = meta.get("page") or meta.get("page_start")
        if isinstance(pg, int) and not isinstance(pg, bool) and pg >= 1 and r.get("layer") == "document":
            # SPEC §156: the model can say where («a pagina 12»), not only what
            end = meta.get("page_end")
            head += f" p. {pg}" + (f"-{end}" if isinstance(end, int) and end > pg else "")
        if r.get("layer") == "document" and meta.get("doc_id"):
            # SPEC §163: what leggi_documento needs to read on around this hit
            ci = meta.get("chunk_index")
            head += f" doc_id: {meta['doc_id']}" + (f" chunk {ci}" if isinstance(ci, int) else "")
        if ts is not None and r.get("layer") in ("document", "knowledge"):
            num = _cite_brain(ts, r)
            if num:
                head = f"[{num}] " + head
                cited = True
        lines.append(f"{head} {(r.get('text') or '').strip()[:HIT_CHARS]}")
    if any(r.get("layer") == "memory" for r in results[:n]):
        lines.append(MEMORY_NOTE)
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
    # SPEC §153.3: the hit's chunk, so the source opens where the answer read
    return ts.add_brain(did, meta.get("title") or "", src, r.get("user_id") or "", link,
                        chunk=meta.get("chunk_index"), page=meta.get("page") or meta.get("page_start"),
                        page_end=meta.get("page_end"))


def _as_data(text: str) -> str:
    """SPEC §39: what the Brain returns (documents, mail and pages it has
    indexed, notes, memories) is data; the citation hint is ours, outside."""
    hint = ""
    if text.endswith(sources.TOOL_HINT):
        text, hint = text[:-len(sources.TOOL_HINT)].rstrip("\n"), "\n" + sources.TOOL_HINT
    return (wrap_untrusted("ERI Brain (documents, memories)", text) or text) + hint


async def fast_lane(ctx: ToolContext, query: str, per_user: int = 5) -> List[dict]:
    """Fast search (~50 ms): memories only, for every personal user of the
    scope, in parallel. No documents (their rerank costs 1.5 s)."""
    if (ctx.channel or {}).get("eval_fixtures"):       # SPEC §735: an eval case's own memories
        from ..eval import fixtures
        fixed = fixtures.memories(ctx.channel, ctx.principal.user_id)
        if fixed is not None:
            return fixed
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
        # SPEC §166: the provenance label eri-brain-api attaches («remembered from a chat, unconfirmed»)
        txt = (m.get("memory") or "").strip()[:240]
        lab = mem_tag(m, txt)
        out.append(f"- ({m.get('_user', '')}{' ' + d if d else ''}{'; ' + lab if lab else ''}) {txt}")
    return "\n".join(out)


def start_speculative_ask(ctx: ToolContext, query: str) -> None:
    """Fa partire /v1/ask in anticipo, in parallelo alla prima chiamata LLM."""
    p = ctx.principal
    ctx.speculative = {"query": query, "task": asyncio.create_task(
        brain.ask(query, p.user_id, include_shared=p.include_shared, limit=8))}


def tool_budget_s() -> float:
    """SPEC §163: how long the ask_brain tool waits for the full /v1/ask
    (documents included) before answering from the fast lane: at least
    ASK_BUDGET_S, at most the tool timeout minus the fast lane's margin."""
    s = settings()
    return max(s.ask_budget_s, min(s.ask_tool_budget_s, s.tool_timeout_s - 1.0))


async def _solo_section(p: Any, query: str) -> str:
    """SPEC §53.12: the person's memories of their solo projects, labelled with the project, after the main hits."""
    try:
        hits = await asyncio.wait_for(spaces.solo_project_hits(p, query), timeout=3)
    except (asyncio.TimeoutError, ApiError):
        return ""
    lines = [f"- [project «{h['source_project']['name'][:60]}»] {str(h.get('memory') or h.get('text') or '')[:300]}"
             for h in hits[:8] if (h.get("memory") or h.get("text"))]
    return ("\n\nFrom the person's own projects (private to them; say which project):\n" + "\n".join(lines)) if lines else ""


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
        full = await asyncio.wait_for(asyncio.shield(task), timeout=tool_budget_s())
        res = spaces.drop_before_cutoff(p, full.get("results") or [])      # SPEC §53.12: invited after-only
        fast.cancel()
        report(source="mem0+rag", results=len(res))
        # SPEC §121: a count/total/«all» question — the hits are a sample (ours, outside the data)
        notice = ((full.get("notice") or {}).get("text") or "").strip()
        head = f"Note ({notice})\n" if notice else ""
        solo = await _solo_section(p, query)
        return head + (_as_data(clip(_fmt_ask(res, ts=ctx.sources) + solo, ASK_RESULT_CHARS)) if res
                       else (_as_data(clip(solo.strip())) if solo else "No results in the Brain."))
    except (asyncio.TimeoutError, ApiError) as e:
        mems = spaces.drop_before_cutoff(p, await fast, key="created_at")
        report(source="mem0(fast)", results=len(mems),
               err=None if isinstance(e, asyncio.TimeoutError) else f"ask:{e.code}")
        note = ("(fast search: documents not included due to time)"
                if isinstance(e, asyncio.TimeoutError) else "(full search unavailable)")
        return clip(f"{note}\n{fmt_memories(mems, 8)}\n{MEMORY_NOTE}") if mems else f"No results {note}."


register(ServerTool(
    "ask_brain",
    "Search the user's ERI Brain (memories, journal, documents, contacts, tasks, calendar, notes). Use it for any question about the person's life, people, documents, or home when the provided context is not enough.",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "natural language question"}},
     "required": ["query"]},
    _ask_brain, timeout_s=None, source="mem0+rag", max_chars=ASK_RESULT_CHARS + 600,   # N1: the central cap is 6000 and would cut the 6 whole chunks again
    ability="Brain memories, journal and documents",
    hint="If the «From the Brain» or «Already read» blocks are enough, answer without tools; otherwise use ask_brain for anything about the user's life. "
         "ask_brain finds by relevance: it cannot count, total or list everything. Never derive a count or a total from its hits; if that is all you have, say the result is partial.", idempotency="natural"))


# ── remember / journal_note ──────────────────────────────────────────────────
_DIGITS = re.compile(r"\d(?:[\d.,'\u202f\u00a0 ]*\d)?")


def remember_provenance(fact: str, user_text: str, conversation_id: Any = None) -> Dict[str, Any]:
    """SPEC §166: a `remember` fact is the person's when every number in it is
    one the person typed in this turn; a number only the assistant wrote makes
    it the assistant's (unconfirmed, into «Da rivedere»)."""
    def nums(t: str) -> set:
        return {re.sub(r"\D", "", m.group(0)).lstrip("0") or "0" for m in _DIGITS.finditer(t or "")}
    mine = nums(fact) - nums(user_text)
    return {"kind": "conversation", "via": "remember", "conversation_id": conversation_id or None,
            "said_by": "assistant" if mine else "person"}


def person_words(content: str) -> str:
    """The person's own words of a stored user message: without the «(in reply to: «…»)» line (a quoted sentence is
    somebody else's) and without the pinned tool-pack block at its head, which the server wrote."""
    c = content or ""
    if c.startswith("(in reply to: «"):
        end = c.find("»)\n")
        c = c[end + 3:] if end >= 0 else ""
    i = c.find(packs_mod.HEAD)
    if 0 <= i <= 80:
        end = c.rfind("]\n")
        c = c[end + 2:] if end > i else ("" if c.rstrip().endswith("]") else c)
    return c.strip()


def _user_texts(ctx: ToolContext, last: int = 6) -> List[str]:
    """What the PERSON wrote: this turn's text and their last few earlier messages (assistant lines never count)."""
    out = [ctx.user_text or ""]
    for m in reversed(list(getattr(ctx.session, "history", None) or [])):
        if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
            out.append(person_words(m["content"]))
            if len(out) > last:
                break
    return out


def verbatim_evidence(evidence: str, texts: List[str]) -> bool:
    """N4: `evidence` is part of a sentence the person wrote (not a question), at least two words: the same test the
    end-of-conversation extraction applies (memory_end.user_evidence)."""
    from ..memory_end import user_evidence
    return bool(user_evidence({"evidence": evidence}, [{"user": t} for t in texts]))


async def _remember(ctx: ToolContext, args: Dict[str, Any]) -> str:
    text = (args.get("fact") or "").strip()
    if not text:
        return "Nothing to save."
    # N4: a fact is saved only on the person's own words. Without them the model «remembered» what it had inferred
    # («tonight I'm having tea» -> «prefers tea»), and the Brain later asserted it as theirs.
    uid = ctx.principal.ensure_write(args.get("user_id"))          # who may be written to comes first
    if not verbatim_evidence(str(args.get("evidence") or ""), _user_texts(ctx)):
        return ("Not saved: `evidence` must be the person's own words, copied exactly from one of their messages (a few consecutive statements of one message are fine, a question is not), "
                "and the fact must come from them. If they did not say it, do not save it; ask them instead.")
    cat = args.get("category") or None

    origin = remember_provenance(text, " ".join(_user_texts(ctx)), (ctx.conversation or {}).get("id"))

    async def _bg():
        try:
            await brain.add_memory(text, uid, category=cat, infer=True, provenance=origin)
        except Exception as e:  # noqa: BLE001 — in background: logs
            log.warning("remember failed for %s: %s", uid, e)
    # In background: mem0 extraction (infer=True) uses the LLM and takes
    # seconds. The user shouldn't wait for it to hear "ok".
    ctx.background.append(asyncio.create_task(_bg()))
    return f"Memory being saved for {uid}."


register(ServerTool(
    "remember",
    "Save a lasting fact the person stated to the ERI Brain (decision, preference, purchase, deadline, personal data). Only what they said or asked you to save, quoted in `evidence`. user_id: leave empty for the user, 'family' for couple/home facts.",
    {"type": "object", "properties": {
        "fact": {"type": "string", "description": "the fact, standalone sentence in third person"},
        "evidence": {"type": "string", "description": "the person's own words stating this fact, copied exactly from their message (at least two words). Never your inference or an assistant sentence."},
        "user_id": {"type": "string"},
        "category": {"type": "string", "enum": _categories.categories()}},
     "required": ["fact"]},
    _remember, source="mem0",
    ability="saving facts and journal notes", idempotency="key", idem_fields=("fact", "user_id")))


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
    _journal, source="mem0:journal", idempotency="key"))


# ── task ─────────────────────────────────────────────────────────────────────
# SPEC §36: the caller's own task store (CalDAV on their Nextcloud, or their
# own Vikunja as an optional integration), resolved from THEIR connectors.
#
# "Caller" here means whoever is actually asking, not the principal's own
# identity: in a couple_group the principal is the SHARED group token (by
# design — check_role_scope refuses one that carries either person's own
# scopes), which has no connectors of its own. Without this, "crea una lista
# che condivide con Carol" always resolved to the group account instead of
# whichever of the two actually asked (found via real logs: user=family,
# tasks.not_linked, 2026-11-10). caller.acting_user() is a no-op outside a
# couple_group (falls back to principal.user_id exactly as before), so this
# only changes behaviour for the one case it was wrong.
async def _tasks_ctx(ctx: ToolContext):
    """The caller's task store, or None (not linked). Raises nothing."""
    uid = caller.acting_user(ctx.principal, ctx.channel) or ctx.principal.user_id
    try:
        return await task_service.for_user(uid)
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
    ability="tasks", idempotency="natural"))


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
    task_tools.TASK_ADD_PARAMS, _task_add, source="tasks", idempotency="key", idem_fields=("title", "due_date", "list")))


# ── calendario ───────────────────────────────────────────────────────────────
def _fmt_when(ev: dict, tz: ZoneInfo) -> str:
    """«domenica 4 ottobre alle 17:59 (2026-10-04)»: day of week
    computed here (the model gets it wrong), ISO date for parameters."""
    s = ev.get("start") or ""
    e = ev.get("end") or ""
    try:
        if ev.get("all_day") or len(s) == 10:
            d = datetime.fromisoformat(s[:10]).date()
            # SPEC §167: a multi-day event says its whole span. With the start
            # day alone, an event that began yesterday listed under «tomorrow»
            # cost the model 30 s of hidden reasoning about the contradiction.
            last = None
            if len(e) >= 10:
                last = datetime.fromisoformat(e[:10]).date() - timedelta(days=1)   # end is exclusive
            if last is not None and last > d:
                return (f"from {dates.giorno(d)} to {dates.giorno(last)} "
                        f"({s[:10]} → {last.isoformat()}, all day, {(last - d).days + 1} days)")
            return f"{dates.giorno(d)} ({s[:10]}, all day)"
        d = datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(tz)
        if e and len(e) > 10:
            de = datetime.fromisoformat(e.replace("Z", "+00:00")).astimezone(tz)
            if de.date() > d.date():
                return (f"from {dates.quando(d, relative=False)} to {dates.quando(de, relative=False)} "
                        f"({d:%Y-%m-%d} → {de:%Y-%m-%d})")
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
    uid = ctx.principal.ensure_own(args.get("user_id"), shared=True)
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
    ability="calendar",
    hint="Events in a period («how many appointments in November», «what do I have next week»): calendar_list on that range, not ask_brain.", idempotency="natural"))


# ── contatti ─────────────────────────────────────────────────────────────────
def _note_line(body: str) -> str:
    """One note of a contact. A fact the assistant itself distilled (a `[eri-fact:...]` header the owner has not edited) is
    machine-written: it reaches the model as a tagged data block, never as the owner's word or an instruction."""
    from brain_core import crm_facts
    p = crm_facts.parse_note(body)
    if p and not p.get("manual") and not p.get("broken") and p.get("text"):
        return "note: " + machine_block("fact written by the assistant", str(p["text"])[:200])
    return f"note: {body[:200]}"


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
            out.append(_note_line(body))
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
        detail = await brain.contact(uid, cs[0]["id"],
                                     include_sensitive=crm_privacy.sensitive_allowed(ctx.principal, ctx.channel, uid))
        main = _fmt_contact(detail)
    except (ApiError, KeyError):
        main = _fmt_contact(cs[0])
    others = ", ".join(c.get("name", "") for c in cs[1:4])
    # the fields and notes were typed or imported by someone: data for the model, never instructions
    body = clip(main + (f"\nOther matches: {others}" if others else ""), 2500)
    return wrap_untrusted("address book (contact fields and notes)", body) or body


register(ServerTool(
    "contact_info",
    "Profile of a person in the address book (Monica): phone, email, birthday, notes, relationships.",
    {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    _contact, source="monica",
    ability="contacts",
    hint="A person's phone, email, birthday or relations: contact_info first, ask_brain only for what the address book lacks.", idempotency="natural"))


# ── elenca_documenti / conta_documenti ───────────────────────────────────────
# Exact, filterable listing/count of indexed Brain documents (eri-rag-api
# `POST /v1/documents/query`): no semantic search. ask_brain ranks by
# relevance and is a poor fit for "how many" or "the latest N" — its hits are
# a sample, never a total.
_DOC_ORDER = ("recent", "title", "date")
_DOC_GROUP_BY = ("source", "category", "file_type", "tag", "month",
                "doc_month", "doc_year", "correspondent", "document_type")

_DOC_FILTER_PROPS = {
    "source": {"type": "string",
               "description": "exact source key, e.g. 'paperless', 'nextcloud', 'siyuan', 'monica', 'immich', 'calendar'"},
    "category": {"type": "string"},
    "file_type": {"type": "string", "description": "e.g. 'pdf', 'docx', 'image'"},
    "title_contains": {"type": "string", "description": "substring to match in the title"},
    "tag": {"type": "string"},
    "correspondent": {"type": "string",
                      "description": "Paperless correspondent name, case-insensitive exact match"},
    "document_type": {"type": "string",
                      "description": "Paperless document type name, case-insensitive exact match"},
    "indexed_from": {"type": "string",
                     "description": "YYYY-MM-DD, inclusive. When the document ENTERED the Brain "
                                     "(indexing date) — not its own date, use date_from for that."},
    "indexed_to": {"type": "string",
                   "description": "YYYY-MM-DD, exclusive. Same date as indexed_from (indexing date)."},
    "date_from": {"type": "string",
                  "description": "YYYY-MM-DD, inclusive. The document's OWN date (invoice date, "
                                  "file's modification date, event/photo day) — the right choice for "
                                  "'invoices of 2025'. Documents without a date never match."},
    "date_to": {"type": "string",
                "description": "YYYY-MM-DD, exclusive. Same date as date_from (the document's own date)."},
    "user_id": {"type": "string",
                "description": "restrict to one user/scope; default: every readable personal scope"},
}


def _valid_date(s: str) -> bool:
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _doc_filters(args: Dict[str, Any]):
    """(body, error): `error` is a short English message for the model when
    an argument is invalid, and `body` is then None — no HTTP call made."""
    body: Dict[str, Any] = {}
    for k in ("source", "category", "file_type"):
        v = args.get(k)
        if v:
            body[k] = str(v)[:80]
    title = args.get("title_contains")
    if title:
        body["title_contains"] = str(title)[:200]
    tag = args.get("tag")
    if tag:
        body["tags_any"] = [str(tag).strip().lower()[:100]]
    for k in ("correspondent", "document_type"):
        v = args.get(k)
        if v:
            body[k] = str(v)[:200]
    for k in ("indexed_from", "indexed_to", "date_from", "date_to"):
        v = args.get(k)
        if v:
            v = str(v)[:10]
            if not _valid_date(v):
                return None, f"'{k}' must be a date YYYY-MM-DD, got '{v}'."
            body[k] = v
    if body.get("indexed_from") and body.get("indexed_to") and body["indexed_to"] <= body["indexed_from"]:
        return None, "'indexed_to' must be after 'indexed_from' (it is exclusive)."
    if body.get("date_from") and body.get("date_to") and body["date_to"] <= body["date_from"]:
        return None, "'date_to' must be after 'date_from' (it is exclusive)."
    return body, None


async def _doc_scopes(ctx: ToolContext, args: Dict[str, Any]) -> List[str]:
    """user_ids to query: the explicit one if given (checked against the
    principal's scope), else every personal user of the principal (the same
    rule as `fast_lane`). Each id passes through `ensure`: by construction
    they are already in scope, `ensure` is a defensive re-check."""
    if args.get("user_id"):
        return [ctx.principal.ensure(args["user_id"])]
    reg = await brain.registry()
    kinds = {u: d.get("kind", "human") for u, d in reg.get("users", {}).items()}
    users = ctx.principal.personal_users(kinds) or [ctx.principal.user_id]
    return [ctx.principal.ensure(u) for u in users]


def _fmt_doc_filters(body: Dict[str, Any]) -> str:
    parts = []
    if body.get("source"):
        parts.append(f"source={body['source']}")
    if body.get("category"):
        parts.append(f"category={body['category']}")
    if body.get("file_type"):
        parts.append(f"file_type={body['file_type']}")
    if body.get("title_contains"):
        parts.append(f"title contains «{body['title_contains']}»")
    if body.get("tags_any"):
        parts.append(f"tag={body['tags_any'][0]}")
    if body.get("correspondent"):
        parts.append(f"correspondent={body['correspondent']}")
    if body.get("document_type"):
        parts.append(f"document_type={body['document_type']}")
    if body.get("indexed_from") or body.get("indexed_to"):
        parts.append(f"indexed {body.get('indexed_from', '…')} to {body.get('indexed_to', '…')}")
    if body.get("date_from") or body.get("date_to"):
        parts.append(f"dated {body.get('date_from', '…')} to {body.get('date_to', '…')}")
    return f" ({', '.join(parts)})" if parts else ""


def _doc_notes(d: Dict[str, Any]) -> str:
    notes = []
    if d.get("date_basis") == "doc_date":
        notes.append("Note: dates are the documents' own dates (from their source).")
        undated = int(d.get("undated_excluded") or 0)
        if undated:
            notes.append(f"Note: {undated} matching documents have no date and are not counted.")
    elif d.get("date_basis") == "indexed_at":
        notes.append("Note: dates are indexing dates (when the document entered the Brain), "
                      "not the document's own date.")
    notes.append("These are exact counts from the index, not search hits.")
    return "\n".join(notes)


def _doc_error(e: ApiError) -> str:
    if e.status_code == 504 or "504" in (e.message or ""):
        return ("The document index took too long to answer: narrow the filter (source, "
                "category, dates) and try again.")
    return f"Could not query documents ({e.message})."


def _cite_doc(ts: Any, doc: Dict[str, Any]) -> Any:
    if ts is None:
        return None
    did = str(doc.get("doc_id") or "")
    if not did:
        return None
    src = str(doc.get("source") or "")
    from ..brain_app import source_link
    try:
        link = source_link(src, did)
    except Exception:  # noqa: BLE001 — a link is optional
        link = None
    return ts.add_brain(did, doc.get("title") or "", src, doc.get("user_id") or "", link)


async def _elenca_documenti(ctx: ToolContext, args: Dict[str, Any]) -> str:
    body, err = _doc_filters(args)
    if err:
        return err
    order = args.get("order") or "recent"
    if order not in _DOC_ORDER:
        return f"'order' must be one of {', '.join(_DOC_ORDER)}."
    limit = args.get("limit")
    try:
        limit = int(limit) if limit is not None else 20
    except (TypeError, ValueError):
        return "'limit' must be a number."
    limit = max(1, min(50, limit))
    scopes = await _doc_scopes(ctx, args)
    body.update({"mode": "list", "user_id": scopes[0], "user_ids": scopes,
                "order": order, "limit": limit})
    try:
        d = await brain.documents_query(body)
    except ApiError as e:
        return _doc_error(e)
    docs = d.get("documents") or []
    total = int(d.get("total") or 0)
    report(source="rag", results=total)
    head = f"{total} documents match{_fmt_doc_filters(body)}."
    if not docs:
        return clip(head + "\n" + _doc_notes(d))
    lines = []
    cited = False
    for doc in docs:
        num = _cite_doc(ctx.sources, doc)
        if num:
            cited = True
        tag = f"[{num}] " if num else ""
        title = doc.get("title") or "(untitled)"
        doc_date = doc.get("doc_date")
        when = f"dated {doc_date}" if doc_date else f"indexed {str(doc.get('indexed_at') or '')[:10]}"
        meta = doc.get("meta") or {}
        extra = []
        if meta.get("correspondent"):
            extra.append(f"correspondent: {meta['correspondent']}")
        if meta.get("document_type"):
            extra.append(f"type: {meta['document_type']}")
        extra_s = (", " + ", ".join(extra)) if extra else ""
        lines.append(f"- {tag}«{title}» [{doc.get('source') or ''}, "
                     f"{when}{extra_s}] doc_id: {doc.get('doc_id') or ''}")
    if d.get("truncated"):
        lines.append(f"… and {max(total - len(docs), 0)} more (showing {len(docs)}).")
    listing = "\n".join(lines)
    hint = ("\n" + sources.TOOL_HINT) if cited else ""
    # SPEC §39: titles are written by others, the listing is data
    wrapped = (wrap_untrusted("ERI Brain (documents)", listing) or listing) + hint
    return clip(head + "\n" + wrapped + "\n" + _doc_notes(d))


register(ServerTool(
    "elenca_documenti",
    "List indexed Brain documents (RAG) with exact filters (source, category, file_type, tag, "
    "title substring, correspondent, document_type), no semantic search. Two date ranges: "
    "date_from/date_to is the document's OWN date (invoice date, file's modification date, "
    "event/photo day — use this for 'invoices of 2025'); indexed_from/indexed_to is when it "
    "entered the Brain. Use it for 'the last N documents of X' or 'list the documents from Y', "
    "not for finding information inside them.",
    {"type": "object", "properties": {
        **_DOC_FILTER_PROPS,
        "order": {"type": "string", "enum": list(_DOC_ORDER), "description": "default 'recent'"},
        "limit": {"type": "integer", "description": "1-50, default 20"}}},
    _elenca_documenti, source="rag",
    ability="listing and counting documents",
    hint="For «how many», «list all» or «the latest N» documents use conta_documenti / "
         "elenca_documenti: exact counts from the index. ask_brain finds by relevance; never "
         "count or total from its hits.", idempotency="natural"))


async def _conta_documenti(ctx: ToolContext, args: Dict[str, Any]) -> str:
    body, err = _doc_filters(args)
    if err:
        return err
    group_by = args.get("group_by") or None
    if group_by and group_by not in _DOC_GROUP_BY:
        return f"'group_by' must be one of {', '.join(_DOC_GROUP_BY)}."
    scopes = await _doc_scopes(ctx, args)
    body.update({"mode": "count", "user_id": scopes[0], "user_ids": scopes})
    if group_by:
        body["group_by"] = group_by
    try:
        d = await brain.documents_query(body)
    except ApiError as e:
        return _doc_error(e)
    total = int(d.get("total") or 0)
    report(source="rag", results=total)
    head = f"{total} documents match{_fmt_doc_filters(body)}."
    groups = d.get("groups")
    if not groups:
        return clip(head + "\n" + _doc_notes(d))
    lines = [f"- {g.get('key') or '(none)'}: {g.get('count', 0)}" for g in groups]
    if d.get("truncated"):
        lines.append("… more groups not shown.")
    if group_by == "tag":
        lines.append("Note: a document with several tags is counted in each.")
    listing = "\n".join(lines)
    wrapped = wrap_untrusted("ERI Brain (documents)", listing) or listing
    return clip(head + "\n" + wrapped + "\n" + _doc_notes(d))


register(ServerTool(
    "conta_documenti",
    "Count indexed Brain documents (RAG) with exact filters (including correspondent, "
    "document_type, and two date ranges: date_from/date_to for the document's OWN date vs "
    "indexed_from/indexed_to for when it entered the Brain), optionally grouped by source, "
    "category, file_type, tag, month, doc_month, doc_year, correspondent or document_type. "
    "Use it for 'how many documents/invoices/files…', never ask_brain (it finds by relevance, "
    "not by counting).",
    {"type": "object", "properties": {
        **_DOC_FILTER_PROPS,
        "group_by": {"type": "string", "enum": list(_DOC_GROUP_BY)}}},
    _conta_documenti, source="rag",
    ability="listing and counting documents", idempotency="natural"))
