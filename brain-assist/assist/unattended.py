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
from typing import Any, Dict, Iterable, List, Tuple

from . import llm

NOT_OFFERED = "__not_offered__"


async def run(ctx: Any, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]],
              offered: Iterable[str], model: str, max_steps: int,
              max_tokens: int) -> Tuple[str, int, List[str]]:
    """Run the loop to its final answer. Returns (text, steps, names of the
    tools the model called). `messages` is extended in place."""
    from .orchestrator import _exec_tool          # late import: no cycles
    allowed = set(offered)
    steps, used = 0, []
    try:
        while True:
            last = steps >= max_steps - 1
            steps += 1
            r = await llm.chat(messages, None if (last or not tools) else tools, model, max_tokens)
            msg = r.get("message") or {}
            calls = [c for c in (msg.get("tool_calls") or []) if (c.get("function") or {}).get("name")]
            if not calls or last:
                return (msg.get("content") or "").strip(), steps, used
            for c in calls:
                c.setdefault("id", "call_" + uuid.uuid4().hex[:12])
                # never a tool outside the offer, even one the model invents
                if c["function"]["name"] not in allowed:
                    c["function"]["name"] = NOT_OFFERED + c["function"]["name"]
                used.append(c["function"]["name"])
            messages.append({"role": "assistant", "content": msg.get("content") or "",
                             "tool_calls": calls})
            # _exec_tool returns (id, name, text, ok, ms[, log entry]): only the
            # first three are read, so an extra field never breaks the worker.
            for res in await asyncio.gather(*(_exec_tool(ctx, c) for c in calls)):
                messages.append({"role": "tool", "tool_call_id": res[0], "content": res[2]})
    finally:
        for t in ctx.background:
            t.cancel()
        spec = (ctx.speculative or {}).get("task")
        if spec is not None and not spec.done():
            spec.cancel()
