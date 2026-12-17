# SPDX-License-Identifier: MPL-2.0
"""A narrow window on the Second Brain for the `eri` CLI (SPEC §482, from the first cut of 2026-11-16).

    GET  /v1/code/cli/brain                    what this surface offers (the allowlist, as data)
    POST /v1/code/cli/brain/ask                one question across memories, journal, sessions, documents, knowledge
    POST /v1/code/cli/brain/memories/search    the person's memories (and the family's), by meaning
    GET  /v1/code/cli/brain/sessions           the person's recent coding sessions, optionally of one project
    GET  /v1/code/cli/brain/recall             a SHORT context for the start of a session (never a dump)
    GET  /v1/code/cli/brain/tasks              the person's open tasks
    GET  /v1/code/cli/brain/notes              the person's notes matching a query
    GET  /v1/code/cli/brain/agenda             the person's calendar events in a range
    POST /v1/code/cli/brain/remember           ONE explicit write: a fact, only when CODE_CLI_BRAIN_WRITE=1

Why a window and not the brain MCP (:8767): an MCP token reaches every tool of the Brain, writes included, and
a terminal agent that reads a hostile web page or repository would hold all of it. A CLI device token reaches
ONLY these routes, which are:

- **reads, plus one write**: `remember` is the only route that writes, it is off unless `CODE_CLI_BRAIN_WRITE=1`, it
  stores ONE fact for the token's own person (never `family`, never another user), marked as the assistant's
  (unconfirmed, «Da rivedere») and it refuses text that still looks like a secret; the CLI asks the person first;
- **bound to the token's person**: the person is `principal.user_id`, from the token, never a body or query field
  (`extra="forbid"` turns an attempted `user_id` into a 422); the family scope is added only when the token itself
  has it (`principal.include_shared`); a work-space principal is refused (personal space only, as the mirror);
- **bounded**: query length, number of results, characters per result, one request per second on average
  (30 a minute per token), whatever the Brain answers;
- **safe to hand to a model**: the text is one delimited, neutralised data block (`untrusted.wrap_untrusted`), the
  structured rows are whitelisted fields only (no ids of other people, no provenance internals);
- **off unless `CODE_CLI_BRAIN=1`**, and open to the same clients as the model relay (`service.require_code`).

Nothing of a query or an answer is logged.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

from brain_core import categories as _categories

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import brain, notes, untrusted
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import cli_sync
from . import service as svc

router = APIRouter()

MAX_QUERY = 500
MAX_RESULTS = 10
MAX_TEXT = 600
MAX_TOTAL = 8000
RATE_PER_MIN = 30
SOURCE = "ERI Brain"

_hits: Dict[str, Deque[float]] = defaultdict(deque)


def enabled() -> bool:
    return os.environ.get("CODE_CLI_BRAIN", "") in ("1", "true", "yes")


def reset() -> None:
    _hits.clear()
    _wrote.clear()


# what the surface offers: the manifest the CLI turns into tools, and the allowlist the tests pin
TOOLS = [
    {"name": "ask_brain", "tier": "personal", "method": "POST", "path": "/v1/code/cli/brain/ask",
     "description": "Ask the person's Second Brain one question: memories, journal, coding sessions, documents, "
                    "notes, open tasks. Read-only.",
     "params": {"query": "string, required, up to 500 characters", "limit": "integer 1-10 (default 6)"}},
    {"name": "search_memories", "tier": "personal", "method": "POST", "path": "/v1/code/cli/brain/memories/search",
     "description": "Search the person's remembered facts and preferences by meaning. Read-only.",
     "params": {"query": "string, required, up to 500 characters", "limit": "integer 1-10 (default 6)"}},
    {"name": "recall_coding_sessions", "tier": "work", "method": "GET", "path": "/v1/code/cli/brain/sessions",
     "description": "The person's recent coding sessions (what was done, in which project). Read-only.",
     "params": {"project": "string, optional project slug", "limit": "integer 1-10 (default 5)"}},
    {"name": "list_tasks", "tier": "personal", "method": "GET", "path": "/v1/code/cli/brain/tasks",
     "description": "The person's open tasks (own lists and lists shared with them). Read-only.",
     "params": {"query": "string, optional words", "when": "today | overdue | week, optional"}},
    {"name": "search_notes", "tier": "personal", "method": "GET", "path": "/v1/code/cli/brain/notes",
     "description": "The person's notes whose title or text contain the words. Read-only.",
     "params": {"query": "string, required", "limit": "integer 1-10 (default 6)"}},
    {"name": "agenda", "tier": "personal", "method": "GET", "path": "/v1/code/cli/brain/agenda",
     "description": "The person's calendar events from start to end (dates, end exclusive; default today). Read-only.",
     "params": {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}},
    {"name": "remember_project", "tier": "work", "method": "POST", "path": "/v1/code/cli/brain/remember", "write": True,
     "description": "Save ONE lasting fact about a PROJECT (a decision, a convention, a gotcha) to the person's Brain, filed under that project. "
                    "The person approves each call. Never a secret.",
     "params": {"fact": "string, required, up to 500 characters", "project": "string, required, the project slug"}},
    {"name": "remember", "tier": "personal", "method": "POST", "path": "/v1/code/cli/brain/remember", "write": True,
     "description": "Save ONE lasting fact about the person to the Brain. The person approves each call.",
     "params": {"fact": "string, required, up to 500 characters", "category": "optional"}},
]


PERSONAL_HEADER = "x-eri-personal"


def personal_asked(request: Request) -> bool:
    return (request.headers.get(PERSONAL_HEADER) or "").strip() == "1"


def _person(p: Principal, request: Optional[Request] = None, personal: bool = False) -> str:
    """The person this token is. Everything below uses it and nothing else. A `personal` route (memories, diary,
    tasks, notes, calendar, writes) answers only when the CLI says the person switched personal data on for this
    profile (`X-ERI-Personal: 1`): the CLI never sends it in a headless or CI run. Work routes (recall, sessions) always."""
    if not enabled():
        raise ApiError(404, "cli_brain.disabled", "the CLI window on the Second Brain is not enabled on this server")
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "cli_brain.personal_only", "the CLI window on the Second Brain is the personal space only")
    svc.require_code(p)
    if personal and not (request is not None and personal_asked(request)):
        raise ApiError(403, "cli_brain.personal_off", "personal data is off for this CLI profile (eri brain personal on)")
    return p.user_id


def _rate(p: Principal) -> None:
    key = f"{p.user_id}\0{p.token_name or ''}"
    now = time.monotonic()
    q = _hits[key]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_PER_MIN:
        raise ApiError(429, "cli_brain.rate", "too many requests: wait a minute")
    q.append(now)


def _clip(v: Any, n: int = MAX_TEXT) -> str:
    # the server's capture fence (SPEC §810) is peeled FIRST: a cap must never cut a marker in half; the one data block
    # the model reads is `wrap_untrusted`, built from already-clipped text
    s = " ".join(untrusted.unfence_recalled(v).split())
    return s if len(s) <= n else s[:n].rstrip() + " […]"


def _pack(rows: List[Dict[str, Any]], line: Any) -> Dict[str, Any]:
    """Rows kept as whitelisted fields, the total capped, and the text the model reads as one data block."""
    kept: List[Dict[str, Any]] = []
    used = 0
    for r in rows[:MAX_RESULTS]:
        used += len(r.get("text") or "") + 40
        if used > MAX_TOTAL:
            break
        kept.append(r)
    text = untrusted.wrap_untrusted(SOURCE, "\n".join(line(r) for r in kept)) if kept else ""
    return {"count": len(kept), "results": kept, "text": text, "untrusted": True}


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=MAX_QUERY)
    limit: int = Field(6, ge=1, le=MAX_RESULTS)


def _ask_row(r: Dict[str, Any]) -> Dict[str, Any]:
    meta = r.get("meta") or {}
    out = {"layer": _clip(r.get("layer"), 24), "date": _clip(r.get("date"), 32), "text": _clip(r.get("text"))}
    if meta.get("title"):
        out["title"] = _clip(meta.get("title"), 80)
    if r.get("layer") == "document" and meta.get("doc_id"):
        out["doc_id"] = _clip(meta.get("doc_id"), 120)
    return out


def _ask_line(r: Dict[str, Any]) -> str:
    head = f"[{r['layer'] or '?'}{' ' + r['date'] if r['date'] else ''}]"
    if r.get("title"):
        head += f" «{r['title']}»"
    return f"{head} {r['text']}"


def writes_enabled() -> bool:
    return os.environ.get("CODE_CLI_BRAIN_WRITE", "") in ("1", "true", "yes")


@router.get("/v1/code/cli/brain")
async def manifest(request: Request, p: Principal = Depends(require_principal)):
    _person(p)
    tools = [t for t in TOOLS if (not t.get("write") or writes_enabled())
             and (t["tier"] == "work" or personal_asked(request))]
    return {"enabled": True, "read_only": not writes_enabled(), "tools": tools,
            "limits": {"max_query": MAX_QUERY, "max_results": MAX_RESULTS, "rate_per_min": RATE_PER_MIN}}


@router.post("/v1/code/cli/brain/ask")
async def ask(req: AskIn, request: Request, p: Principal = Depends(require_principal)):
    who = _person(p, request, True)
    _rate(p)
    d = await brain.ask(req.query, who, include_shared=p.include_shared, limit=req.limit, timeout=15.0)
    rows = [_ask_row(r) for r in (d.get("results") or []) if isinstance(r, dict)]
    return _pack(rows, _ask_line)


@router.post("/v1/code/cli/brain/memories/search")
async def search_memories(req: AskIn, request: Request, p: Principal = Depends(require_principal)):
    who = _person(p, request, True)
    _rate(p)
    people = [who] + (["family"] if p.include_shared and "family" in (p.scopes or ()) else [])
    scored: List[tuple] = []
    for u in people:
        for m in await brain.search_memories(req.query, u, req.limit):
            if not isinstance(m, dict) or (m.get("user_id") and m["user_id"] not in people):
                continue                            # belt and braces: never a row of somebody else
            when = ((m.get("metadata") or {}).get("valid_from") or m.get("created_at") or "")[:10]
            scored.append((float(m.get("score") or 0), {
                "layer": "memory" if u == who else "family-memory", "date": _clip(when, 10),
                "text": _clip(m.get("memory"))}))
    scored.sort(key=lambda t: -t[0])
    rows = [r for _s, r in scored]
    return _pack(rows, _ask_line)


@router.get("/v1/code/cli/brain/sessions")
async def sessions(project: Optional[str] = Query(None, max_length=80, pattern=r"^[A-Za-z0-9._-]*$"),
                   limit: int = Query(5, ge=1, le=MAX_RESULTS), p: Principal = Depends(require_principal)):
    who = _person(p)
    _rate(p)
    params: Dict[str, Any] = {"user_id": who, "limit": limit}
    if project:
        params["project"] = project.lower()
    d = await brain._req("GET", brain._m("/v1/sessions/"), params=params, timeout=15.0)
    rows = []
    for s in (d or {}).get("results") or []:
        if not isinstance(s, dict) or (s.get("user_id") and s["user_id"] != who):
            continue
        meta = s.get("metadata") or {}
        rows.append({"layer": "session", "date": _clip(str(s.get("created_at") or "")[:10], 10),
                     "title": _clip(meta.get("project"), 80), "text": _clip(s.get("memory"))})
    return _pack(rows, _ask_line)


# ── session start, tasks, notes, agenda, remember ───────────────────────────────────────────────

RECALL_MEMORIES = 4
RECALL_SESSIONS = 2
RECALL_TOTAL = 1500


WORK_CATEGORIES = ("coding", "work")


@router.get("/v1/code/cli/brain/recall")
async def recall(project: Optional[str] = Query(None, max_length=80, pattern=r"^[A-Za-z0-9._ -]*$"),
                 ticket: Optional[str] = Query(None, max_length=64, pattern=r"^[A-Za-z0-9._#-]*$"),
                 p: Principal = Depends(require_principal)):
    """What to put in front of the model when a session starts, centred on THIS project (and ticket): the last coding
    sessions of the project and the few memories filed under coding/work that mention it. Never the person's
    profile, diary, health or money, never a dump: a hard cap on the whole."""
    who = _person(p)
    _rate(p)
    rows: List[Dict[str, Any]] = []
    if project:
        slug = project.lower().replace(" ", "-")
        try:
            d = await brain._req("GET", brain._m("/v1/sessions/"),
                                 params={"user_id": who, "limit": RECALL_SESSIONS, "project": slug}, timeout=10.0)
            for s_ in (d or {}).get("results") or []:
                if isinstance(s_, dict) and (not s_.get("user_id") or s_["user_id"] == who):
                    rows.append({"layer": "session", "date": _clip(str(s_.get("created_at") or "")[:10], 10),
                                 "title": _clip((s_.get("metadata") or {}).get("project"), 80),
                                 "text": _clip(s_.get("memory"), 300)})
        except ApiError:
            pass
    q = " ".join(x for x in (project, ticket) if x)
    if q:
        try:
            for m in await brain.search_memories(q, who, RECALL_MEMORIES * 3):
                meta = (m.get("metadata") or {}) if isinstance(m, dict) else {}
                cat = str(m.get("category") or meta.get("category") or "").lower() if isinstance(m, dict) else ""
                if isinstance(m, dict) and cat in WORK_CATEGORIES and (not m.get("user_id") or m["user_id"] == who):
                    rows.append({"layer": "memory", "date": _clip((m.get("created_at") or "")[:10], 10),
                                 "text": _clip(m.get("memory"), 300)})
                if len(rows) >= RECALL_MEMORIES + RECALL_SESSIONS:
                    break
        except ApiError:
            pass
    kept: List[Dict[str, Any]] = []
    used = 0
    for r in rows:
        used += len(r["text"]) + 40
        if used > RECALL_TOTAL:
            break
        kept.append(r)
    text = untrusted.wrap_untrusted(SOURCE, "\n".join(_ask_line(r) for r in kept)) if kept else ""
    return {"count": len(kept), "results": kept, "text": text, "untrusted": True}


@router.get("/v1/code/cli/brain/tasks")
async def tasks(request: Request, query: str = Query("", max_length=MAX_QUERY),
                when: str = Query("", pattern=r"^(today|overdue|week)?$"), p: Principal = Depends(require_principal)):
    who = _person(p, request, True)
    _rate(p)
    from ..tasks import service as task_service, tools as task_tools
    try:
        ctx = await task_service.for_user(who)
    except ApiError:
        return {"count": 0, "results": [], "text": "", "untrusted": True, "note": "no task store linked"}
    out = await task_tools.list_text(ctx, {"query": query, "when": when})
    body = _clip(out, MAX_TOTAL)
    # titles of a shared list are written by other people: data, not instructions
    return {"count": out.count("\n"), "results": [], "text": untrusted.wrap_untrusted(SOURCE, body), "untrusted": True}


@router.get("/v1/code/cli/brain/notes")
async def search_notes(request: Request, query: str = Query(..., min_length=1, max_length=MAX_QUERY),
                       limit: int = Query(6, ge=1, le=MAX_RESULTS), p: Principal = Depends(require_principal)):
    who = _person(p, request, True)
    _rate(p)
    try:
        res = await notes.list_notes(prune_before=None, category=None, exclude=None, if_none_match=None, p=p)
        data = json.loads(res.body or b"{}")
    except ApiError:
        return _pack([], _ask_line)
    except ValueError:
        raise ApiError(502, "cli_brain.upstream", "the notes store answered garbage")
    words = [w for w in re.split(r"\s+", query.casefold()) if w]
    rows: List[Dict[str, Any]] = []
    for n in (data.get("notes") or []) if isinstance(data, dict) else []:
        if not isinstance(n, dict):
            continue
        hay = f"{n.get('title') or ''} {n.get('content') or ''}".casefold()
        if all(w in hay for w in words):
            rows.append({"layer": "note", "date": _clip(str(n.get("modified") or "")[:10], 10),
                         "title": _clip(n.get("title"), 80), "text": _clip(n.get("content"))})
        if len(rows) >= limit:
            break
    return _pack(rows, _ask_line)


_DAY = r"^(\d{4}-\d{2}-\d{2})?$"


@router.get("/v1/code/cli/brain/agenda")
async def agenda(request: Request, start: str = Query("", pattern=_DAY), end: str = Query("", pattern=_DAY),
                 p: Principal = Depends(require_principal)):
    who = _person(p, request, True)
    _rate(p)
    from datetime import date as _date, timedelta
    from ..dates import tz as home_tz
    from datetime import datetime
    today = datetime.now(home_tz()).date()
    a = _date.fromisoformat(start) if start else today
    b = _date.fromisoformat(end) if end else a + timedelta(days=1)
    if b <= a:
        b = a + timedelta(days=1)
    b = min(b, a + timedelta(days=31))
    d = await brain.calendar_events(who, a.isoformat(), b.isoformat())
    rows = []
    for ev in (d or {}).get("events") or []:
        if not isinstance(ev, dict) or (ev.get("owner") and ev["owner"] not in (who, "family")):
            continue                                  # an event of another person is never a row
        loc = f" @ {_clip(ev.get('location'), 60)}" if ev.get("location") else ""
        rows.append({"layer": "event", "date": _clip(ev.get("start"), 25), "text": _clip(f"{ev.get('summary', '')}{loc}", 200)})
    return _pack(rows[:25], _ask_line)


class RememberIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact: str = Field(min_length=3, max_length=500)
    category: Optional[str] = Field(None, pattern=_categories.pattern())
    # SPEC §498: a fact about a PROJECT is work-tier (no personal switch needed): filed under that project, category coding
    project: Optional[str] = Field(None, min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")


_wrote: Dict[str, Deque[float]] = defaultdict(deque)
WRITE_PER_10MIN = 10


@router.post("/v1/code/cli/brain/remember")
async def remember(req: RememberIn, request: Request, p: Principal = Depends(require_principal)):
    who = _person(p, request, not req.project)        # a project fact is work; a fact about the person needs the personal switch
    if not writes_enabled():
        raise ApiError(404, "cli_brain.writes_disabled", "writing to the Second Brain from the CLI is not enabled on this server")
    q = _wrote[f"{who}\0{p.token_name or ''}"]
    now = time.monotonic()
    while q and now - q[0] > 600:
        q.popleft()
    if len(q) >= WRITE_PER_10MIN:
        raise ApiError(429, "cli_brain.rate", "too many facts saved from the CLI: wait a few minutes")
    if cli_sync._leaks(req.fact):
        raise ApiError(422, "cli_brain.secret", "the fact looks like it contains a secret: not saved")
    q.append(now)
    # always the token's own person; unconfirmed (the assistant wrote the sentence): it lands in «Da rivedere»
    slug = req.project.lower() if req.project else None
    if slug and req.category not in (None, "coding", "work"):
        raise ApiError(422, "cli_brain.bad_category", "a project fact is filed as coding or work")
    await asyncio.wait_for(brain.add_memory(req.fact.strip(), who, category=(req.category or "coding") if slug else req.category,
                                            infer=True, tags=["eri-cli", slug] if slug else None, project=slug,
                                            provenance={"kind": "cli", "via": "eri-cli", "said_by": "assistant"},
                                            source_ui="eri-cli"), timeout=30)
    return {"saved": True, **({"project": slug} if slug else {})}
