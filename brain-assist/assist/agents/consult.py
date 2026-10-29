"""Consulting a specialist agent from ERI's own turn (SPEC §117).

Main ERI does not carry every agent's tools. It knows which agents the person
can use (the roster, one line each, in the system prompt) and, when a request
belongs to one of them, calls `consult_agent`: ONE sub-turn of that agent runs
in-process, with its instructions, its allowlist and its own tool servers,
exactly as when the person talks to it, for the same principal and with the
same approvals. Its final answer (and its sources) go back to ERI, which
answers the person.

- Roster: generated from the agents (`consultable`), deterministic, constant
  while the agents do not change (prompt cache, SPEC §114).
- Offer: `consult_agent` is offered right after the built-in tools, only to
  a turn with an open tool profile (`allowed_tools` None) and only when the
  person has at least one agent: without agents the block is unchanged.
- Depth 1: an agent turn never consults (`AgentTurn.allows`, plus a context
  variable for the sub-turn itself).
- LLM slots (`llm._admit`): a slot is held for ONE model call, never for a
  turn. The main turn's step has returned its slot before its tools run, so
  the sub-turn's calls take a free slot (or queue with the same priority as
  the caller: interactive for a person waiting, background for background
  work); with `LLM_MAX_CONCURRENT=1` it still completes (tests).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import uuid
from contextvars import ContextVar
from typing import Any, Dict, List, Optional, Sequence

from ..errors import ApiError
from ..tools import ServerTool, ToolContext, current_call_id, register, report
from .service import SUMMARY_CHARS

log = logging.getLogger("brain-assist.consult")

NAME = "consult_agent"
# Inside a consult's sub-turn (depth 1): a nested consult is refused.
DEPTH: "ContextVar[int]" = ContextVar("consult_depth", default=0)
SUB_STEPS = 12            # nested tool calls kept on the consult's step
# Tools a consulted agent may not use: they talk to the person (cards, panel,
# timers, a later check) or start long work, and the person is not in this
# sub-turn: ERI is. Refused at execution, the tool block stays the role's.
# (`service.CONSULT_BLOCKED`, enforced by `AgentTurn.allows`.)
# Keys of the main turn's channel that must not follow into the sub-turn.
_CHANNEL_DROP = ("long_job", "follow_up_id", "max_steps")


def _num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def cfg() -> Dict[str, Any]:
    return {
        "enabled": os.environ.get("CONSULT_AGENTS", "1").strip().lower() not in ("0", "false", "off", "no"),
        "max_steps": max(1, int(_num("CONSULT_MAX_STEPS", 6))),
        "timeout_s": max(1.0, _num("CONSULT_TIMEOUT_S", 240)),
        "per_turn": max(0, int(_num("CONSULT_MAX_PER_TURN", 3))),
        "result_chars": max(500, int(_num("CONSULT_RESULT_CHARS", 4000))),
        "context_chars": max(0, int(_num("CONSULT_CONTEXT_CHARS", 1500))),
        "roster_max": max(1, int(_num("CONSULT_ROSTER_MAX", 20))),
    }


def _clip(s: Any, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def summary_of(a: Dict[str, Any]) -> str:
    """What the agent is for, one short line: its `summary` (meta), else the
    first sentence of its description."""
    meta = a.get("meta") or {}
    s = meta.get("summary") if isinstance(meta, dict) else None
    if not (isinstance(s, str) and s.strip()):
        desc = " ".join(str(a.get("description") or "").split())
        s = re.split(r"(?<=[.!?])\s", desc, maxsplit=1)[0] if desc else ""
    return _clip(s, SUMMARY_CHARS)


def consultable(p: Any) -> List[Dict[str, Any]]:
    """The agents `p` may consult, in roster order: the agents it may use in
    its space (the same rules as a chat with the agent, SPEC §17/§53), one
    per name (own first, then a shared account's, then public ones), sorted
    by name. Never raises."""
    if p is None or not cfg()["enabled"]:
        return []
    space = getattr(p, "space", None)
    if space is not None and getattr(space, "selected", False):
        return []           # a project-scoped member: plain ERI only (SPEC §53)
    try:
        from ..history import service as history
        from . import service as svc
        acc = history.cached_access(p)
        rows = svc.store().list(list(acc.owners), include_public=True, archived=False,
                                space_id=acc.space_id)
        rows = [a for a in rows if svc.can_use(a, acc)]
    except Exception:  # noqa: BLE001 - the turn works without agents
        log.exception("consult: agents unreadable")
        return []
    if space is not None:
        # SPEC §53: in a work space only the space's own agents
        rows = [a for a in rows if a.get("owner") == p.user_id]

    def rank(a: Dict[str, Any]) -> tuple:
        own = 0 if a.get("owner") == p.user_id else 1 if acc.can_read(a.get("owner") or "") else 2
        return (own, a.get("id") or "")
    best: Dict[str, Dict[str, Any]] = {}
    for a in sorted(rows, key=rank):
        key = " ".join(str(a.get("name") or "").split()).casefold()
        if key and key not in best:
            best[key] = a
    out = [best[k] for k in sorted(best)]
    return out[:cfg()["roster_max"]]


ROSTER_HEAD = ("Specialist agents (consult_agent): each one has its own instructions, tools and "
               "data. When a request belongs to an agent's domain (for example personal finances "
               "or health), call consult_agent with that agent instead of guessing or answering "
               "from general knowledge; then quote its answer faithfully and say which agent "
               "answered. The person can also open a chat with an agent directly.")


def roster_block(p: Any) -> str:
    """The roster for the system prompt: '' without agents. Same agents →
    same bytes."""
    rows = consultable(p)
    if not rows:
        return ""
    lines = []
    for a in rows:
        s = summary_of(a)
        name = _clip(a.get("name"), 80)
        lines.append(f"- {name}: {s}" if s else f"- {name}")
    return ROSTER_HEAD + "\n" + "\n".join(lines)


def offer(names: List[str], p: Any) -> List[str]:
    """`consult_agent` after the built-in tools (before the per-client ones),
    only when the person has an agent to consult: otherwise the list is
    exactly what it was."""
    names = [n for n in names if n != NAME]
    if NAME in _registry() and consultable(p):
        names.append(NAME)
    return names


def _registry() -> Dict[str, Any]:
    from ..tools import REGISTRY
    return REGISTRY


def resolve(p: Any, ref: str) -> Optional[Dict[str, Any]]:
    """The roster's agent named `ref` (case and spaces ignored), or by id."""
    want = " ".join(str(ref or "").split()).casefold()
    if not want:
        return None
    rows = consultable(p)
    for a in rows:
        if " ".join(str(a.get("name") or "").split()).casefold() == want:
            return a
    for a in rows:
        if a.get("id") == ref.strip():
            return a
    # «ERI Finance» for «Finance», or the reverse: one unambiguous match only
    hits = [a for a in rows if want in str(a.get("name") or "").casefold()
            or str(a.get("name") or "").casefold() in want]
    return hits[0] if len(hits) == 1 else None


def _question(question: str, context: str, n: int) -> str:
    q = str(question or "").strip()
    c = str(context or "").strip()
    if c and n:
        c = c if len(c) <= n else c[:n - 1] + "…"
        return f"{q}\n\n[Context from the conversation with ERI: {c}]"
    return q


# ── the consult's step (SPEC §23): nested tool calls on ERI's own step ──────

def _parent(ctx: ToolContext, call_id: str) -> Optional[Dict[str, Any]]:
    log_ = getattr(ctx, "steps", None)
    if log_ is None or not call_id:
        return None
    return next((s for s in reversed(log_.steps) if s.get("kind") == "tool"
                 and s.get("name") == NAME and str(s.get("id") or "").endswith("-" + call_id)), None)


async def _update_parent(ctx: ToolContext, call_id: str, agent: str,
                         sub: List[Dict[str, Any]]) -> None:
    cur = _parent(ctx, call_id)
    if cur is None or cur.get("status") != "running":
        return
    try:
        await ctx.steps.put({**cur, "agent": agent, "sub": [dict(x) for x in sub[-SUB_STEPS:]]})
    except Exception:  # noqa: BLE001 - the timeline never fails a turn
        pass


async def _status(ctx: ToolContext, text: str) -> None:
    if ctx.emit is None:
        return
    try:
        await ctx.emit({"type": "status", "turn_id": getattr(ctx.steps, "turn_id", "") or ctx.turn_id,
                        "text": text})
    except Exception:  # noqa: BLE001
        pass


# ── sources: the agent's [n] become ERI's numbers ───────────────────────────

_MARK = re.compile(r"\[(\d{1,3})\]")


def _merge_sources(text: str, found: Sequence[Dict[str, Any]], ts: Any) -> str:
    """The consulted answer with its `[n]` renumbered into the main turn's
    sources (ERI cites them like its own tools'); without a source list in
    the main turn, a short «Sources» list is appended instead."""
    if not found:
        return text
    if ts is None:
        rows = []
        for s in found[:8]:
            where = s.get("url") or s.get("title") or ""
            rows.append(f"[{s.get('n')}] {_clip(s.get('title'), 120)}"
                        + (f" — {where}" if s.get("url") else ""))
        return text + "\n\nSources:\n" + "\n".join(rows)
    remap: Dict[int, int] = {}
    for s in found:
        try:
            n = int(s.get("n"))
        except (TypeError, ValueError):
            continue
        if s.get("kind") == "web" and s.get("url"):
            m = ts.add_web(s["url"], s.get("title") or "", read=True)
        elif s.get("kind") == "brain" and s.get("doc_id"):
            m = ts.add_brain(s["doc_id"], s.get("title") or "", s.get("source") or "",
                             s.get("user_id") or "", s.get("link"))
        else:
            m = None
        if m is not None:
            remap[n] = m
    return _MARK.sub(lambda mm: f"[{remap[int(mm.group(1))]}]" if int(mm.group(1)) in remap else "", text)


# ── the tool ────────────────────────────────────────────────────────────────

def _err(text: str, code: str) -> str:
    report(err=code)
    return f"{NAME}: {text}"


async def run(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import orchestrator, untrusted
    c = cfg()
    if DEPTH.get() > 0 or ctx.agent_id or ctx.agent_name:
        return _err("an agent cannot consult other agents. Answer with your own tools.",
                    "consult.depth")
    used = int(getattr(ctx, "consults", 0) or 0)
    if used >= c["per_turn"]:
        return _err(f"at most {c['per_turn']} consultations per turn: answer with what you have.",
                    "consult.too_many")
    ctx.consults = used + 1
    question = str(args.get("question") or "").strip()
    if not question:
        return _err("`question` is required.", "consult.question")
    p = ctx.principal
    a = resolve(p, str(args.get("agent") or ""))
    if a is None:
        names = ", ".join(str(x.get("name")) for x in consultable(p)) or "none"
        return _err(f"unknown agent {str(args.get('agent') or '')[:60]!r}. Agents you can consult: "
                    f"{names}.", "consult.unknown_agent")
    name = str(a.get("name") or "")
    call_id = current_call_id()
    report(source=f"agent:{a['id'][:8]}")
    await _status(ctx, f"Chiedo a {name}…")
    main = ctx.session
    sub = orchestrator.Session(id="consult-" + uuid.uuid4().hex[:12], user_id=p.user_id,
                               token_name=getattr(main, "token_name", "") or "")
    sub.client = getattr(main, "client", "") or ""
    # the same phone tools in the block (same cached prefix as ERI's turn);
    # every phone call of the agent is refused (`AgentTurn.allows`)
    sub.device_tools = dict(getattr(main, "device_tools", None) or {})
    channel = {k: v for k, v in (ctx.channel or {}).items() if k not in _CHANNEL_DROP}
    channel["max_steps"] = c["max_steps"]
    channel["consult"] = True
    conv = (ctx.conversation or {}).get("id") or getattr(main, "conversation_id", None)
    if conv:
        channel["conversation_id"] = conv     # an approval card goes to ERI's conversation
        sub.conversation_id = conv            # (never recorded there: no binding, SPEC §117)
    nested: List[Dict[str, Any]] = []

    async def on_event(ev: Dict[str, Any]) -> None:
        if ev.get("type") != "step":
            return
        s = ev.get("step") or {}
        if s.get("kind") != "tool":
            return
        row = {k: s[k] for k in ("id", "name", "args", "status", "ms", "results", "error")
               if s.get(k) is not None}
        i = next((j for j, x in enumerate(nested) if x.get("id") == row.get("id")), -1)
        if i >= 0:
            nested[i] = row
        else:
            nested.append(row)
        await _update_parent(ctx, call_id, name, nested)

    await _update_parent(ctx, call_id, name, nested)
    tok = DEPTH.set(1)
    t0 = time.perf_counter()
    try:
        res = await asyncio.wait_for(orchestrator.start_turn(
            p, sub, _question(question, str(args.get("context") or ""), c["context_chars"]),
            turn_id=f"{ctx.turn_id}-c{used + 1}", t0=t0, agent_id=a["id"], channel=channel,
            client=sub.client, on_event=on_event, consult=True), timeout=c["timeout_s"])
    except asyncio.TimeoutError:
        return _err(f"{name} did not answer within {int(c['timeout_s'])} s. Tell the user and offer "
                    "to open a chat with it.", "consult.timeout")
    except ApiError as e:
        return _err(f"{name} could not answer ({e.code}: {e.message}).", e.code)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - a failed consult never fails ERI's turn
        log.exception("consult: %s failed", a["id"])
        return _err(f"{name} could not answer ({type(e).__name__}).", "consult.failed")
    finally:
        DEPTH.reset(tok)
    answer = (res.text or "").strip()
    if not answer:
        return _err(f"{name} gave no answer.", "consult.empty")
    answer = _merge_sources(answer, res.sources or [], ctx.sources)
    notes = []
    if res.confirm or res.awaiting:
        notes.append(f"{name} needs a confirmation from the user to go on: tell them to open a chat "
                     f"with {name}.")
    report(results=len(res.sources or []))
    body = answer if len(answer) <= c["result_chars"] else answer[:c["result_chars"] - 1] + "…"
    head = (f"[Answer of the agent «{name}» (it used its own tools). Quote it faithfully and say "
            f"that {name} answered.]")
    out = head + "\n" + (untrusted.wrap_untrusted(f"agent {name}", body) or body)
    if res.sources and ctx.sources is not None:
        from ..sources import TOOL_HINT
        notes.insert(0, TOOL_HINT)
    if notes:
        out += "\n" + " ".join(notes)
    return out


TOOL = register(ServerTool(
    NAME,
    "Ask one of the person's specialist agents (listed under «Specialist agents» in the system "
    "prompt) and get its answer. The agent runs with its own instructions and tools (for "
    "example the person's finances or health data), does the research and answers you; you then "
    "answer the user. Use it when the request belongs to an agent's domain instead of guessing. "
    "It does not see this conversation: put in `question` everything it needs, and only a short "
    "`context` if useful. One agent per call; it can take a minute.",
    {"type": "object", "properties": {
        "agent": {"type": "string", "description": "The agent's name, as in the list."},
        "question": {"type": "string", "description": "The full question for the agent, "
                     "self-contained, in the user's language."},
        "context": {"type": "string", "description": "Optional: a short summary of what the "
                    "conversation already established that the agent needs."},
    }, "required": ["agent", "question"]},
    run, timeout_s=cfg()["timeout_s"] + 15, source="agents",
    ability="ask the person's specialist agents (consult_agent)",
    # routing plan 2026-10-29: money is never answered from search hits
    hint="Money (spending, totals, balances, budgets, «how much did I spend on X in Y»): consult the finance agent of the list with consult_agent; never total or count from ask_brain hits."))
