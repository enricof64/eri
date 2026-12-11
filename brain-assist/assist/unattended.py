# SPDX-License-Identifier: AGPL-3.0-only
"""The read-only agentic loop of unattended work: background tasks (P9 §4.8,
`bgtasks`) and scheduled tasks (SPEC §20, `schedules/runner`).

Nobody watches these runs, so the caller decides what is offered (read-only
built-ins, `egress.unattended_tools`, the user's MCP tools for a schedule)
and this loop only enforces it: a tool the model names that was not offered
is renamed so that `_exec_tool` refuses it, the last step goes without tools
so the model has to write its report, and whatever the tools left running
(background lookups, the speculative `ask_brain`) is cancelled at the end.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import llm

NOT_OFFERED = "__not_offered__"


def _inbox_names() -> frozenset:
    from .schedules.capability import INBOX_TOOLS         # late: schedules imports this module's callers
    return frozenset(INBOX_TOOLS)


async def run(ctx: Any, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]],
              offered: Iterable[str], model: str, max_steps: int,
              max_tokens: int, usage: Optional[Dict[str, Any]] = None,
              token_cap: int = 0, inbox: Any = None) -> Tuple[str, int, List[str]]:
    """Run the loop to its final answer. Returns (text, steps, names of the
    tools the model called). `messages` is extended in place.
    If `usage` dict is provided, accumulates prompt_tokens, completion_tokens, and ms.
    `token_cap` (SPEC §264, needs `usage`): once the run's tokens reach it the next step goes without tools,
    so the model must write its report with what it has.
    `inbox` (SPEC §880, a `schedules.capability.Inbox`): the run's class is `inbox`. Each call is admitted BY NAME
    before it executes: the three inbox tools within their caps, read-only tools as before, anything else refused
    with a text of its own. Without it the inbox tools never run here, whoever offered them."""
    from .orchestrator import _exec_tool          # late import: no cycles
    allowed = set(offered)
    # No privacy exemption here: this loop also runs the server-configured background tasks (mail and memories read with
    # nobody watching). A schedule that runs on an AGENT's own model gets the exemption where that choice is made
    # (schedules/runner.py), scoped to the run.
    if not getattr(ctx, "model", ""):
        ctx.model = model                # finance and health tools are refused on a non-local one (SPEC 73.9)
    steps, used = 0, []
    try:
        while True:
            capped = bool(token_cap and usage is not None
                          and usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0) >= token_cap)
            last = steps >= max_steps - 1 or capped
            steps += 1
            r = await llm.chat(messages, None if (last or not tools) else tools, model, max_tokens)
            if usage is not None:
                u = r.get("usage") or {}
                usage.setdefault("prompt_tokens", 0)
                usage.setdefault("completion_tokens", 0)
                usage.setdefault("ms", 0)
                usage["prompt_tokens"] += u.get("prompt_tokens", 0)
                usage["completion_tokens"] += u.get("completion_tokens", 0)
                from .paid_models import split_usage           # SPEC §373: the prompt-cache part of the prompt
                sp = split_usage(u)
                usage["cache_read_input_tokens"] = usage.get("cache_read_input_tokens", 0) + sp["cache_read"]
                usage["cache_creation_input_tokens"] = usage.get("cache_creation_input_tokens", 0) + sp["cache_write"]
                usage["ms"] += r.get("ms", 0)
            msg = r.get("message") or {}
            calls = [c for c in (msg.get("tool_calls") or []) if (c.get("function") or {}).get("name")]
            if not calls or last:
                return (msg.get("content") or "").strip(), steps, used
            refused: Dict[str, str] = {}
            for c in calls:
                c.setdefault("id", "call_" + uuid.uuid4().hex[:12])
                name = c["function"]["name"]
                # never a tool outside the offer, even one the model invents
                if name not in allowed:
                    c["function"]["name"] = NOT_OFFERED + name
                elif inbox is not None or name in _inbox_names():
                    # SPEC §880: by name, before anything runs; the arguments the class pins are rewritten here
                    from .schedules import capability
                    args, why = (inbox.admit(ctx, name, c["function"].get("arguments") or "{}") if inbox is not None
                                 else (None, capability.REFUSED_TEXT.format(name=name)))
                    if why:
                        refused[c["id"]] = why
                        c["function"]["name"] = NOT_OFFERED + name
                        if inbox is not None:
                            inbox.refused(name, why)
                    else:
                        c["function"]["arguments"] = args
                        if name in _inbox_names():
                            inbox.begin(c["id"], name, args)
                used.append(c["function"]["name"])
            messages.append({"role": "assistant", "content": msg.get("content") or "",
                             "tool_calls": calls})
            # _exec_tool returns (id, name, text, ok, ms[, log entry]): only the
            # first three are read, so an extra field never breaks the worker.
            ran = {}
            todo = [c for c in calls if c["id"] not in refused]
            for res in await asyncio.gather(*(_exec_tool(ctx, c) for c in todo)):
                ran[res[0]] = res
            for c in calls:
                if c["id"] in refused:
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": refused[c["id"]]})
                    continue
                res = ran[c["id"]]
                if inbox is not None:
                    inbox.done(c["id"], res[2], bool(res[3]) if len(res) > 3 else True)
                messages.append({"role": "tool", "tool_call_id": res[0], "content": res[2]})
    finally:
        for t in ctx.background:
            t.cancel()
        spec = (ctx.speculative or {}).get("task")
        if spec is not None and not spec.done():
            spec.cancel()
