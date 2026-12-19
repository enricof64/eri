# SPDX-License-Identifier: MPL-2.0
"""agent_notes_rewrite (SPEC §422): an agent replaces its own scratchpad notes.

Registered in REGISTRY but NEVER in CANONICAL and hidden from `visible()` (`allow` is False): it is not part of
any role's tool block. The orchestrator appends it with `offer()` only to a real turn of an agent whose notes are
on, and `AgentTurn.allows` refuses it everywhere else (plain ERI, a consulted sub-turn, a Studio test chat), so
the gate is checked twice, at offer time and at execution. Nothing here changes a switch, a budget or a setting.
"""
from __future__ import annotations

from typing import Any, Dict, List

from ..agents import notes as N
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report

NAME = N.TOOL


def offer(names: List[str], agent: Any) -> List[str]:
    """`names` with the tool LAST when this turn is a real turn of an agent with its notes on; else unchanged."""
    names = [n for n in names if n != NAME]
    if N.turn_has_notes(agent):
        names.append(NAME)
    return names


async def _handler(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from ..agents import service as svc
    aid = ctx.agent_id
    if not aid or not N.enabled():
        return "Not available here: only an agent with its notes switched on can keep notes."
    a = svc.store().get(aid)
    if a is None or a.get("archived") or not N.notes_on(a.get("meta")):
        return "Not available here: this agent's notes are off."
    seen = (ctx.speculative or {}).get("agent_notes") or {}
    if seen.get("agent") != aid:
        return "Your notes were not loaded in this run, so they cannot be replaced now. Try again in the next run."
    lines = args.get("lines")
    if not N.claim_rewrite(ctx.turn_id):
        return "You already rewrote your notes in this run: one rewrite per run. Say what else to keep next time."
    try:
        r = await N.rewrite(a, lines, int(seen.get("version") or 0), actor="agent", run=ctx.turn_id)
    except ApiError as e:
        N.release_rewrite(ctx.turn_id)
        report(err=e.code)
        if e.status_code == 409:
            return ("Not saved: your notes were changed since this run started (the person or another run). "
                    "Nothing was overwritten.")
        return f"Not saved: {e.message}."
    seen["version"] = r["version"]
    report(source="agent_notes", results=len(r["lines"]), no_undo=True)
    g = r["gauge"]
    extra = []
    if r["archived"]:
        extra.append(f"{r['archived']} oldest line(s) moved to the archive (budget {g['max']} lines / {g['max_bytes']} bytes)")
    if r["redacted"]:
        extra.append(f"{r['redacted']} credential-looking string(s) were replaced by «redacted»: never store secrets")
    return f"Notes saved: {g['loaded']} line(s) loaded next time." + ("".join(f" {x}." for x in extra))


register(ServerTool(
    NAME,
    "Replace YOUR OWN notes (a short scratchpad that comes back at the start of your next runs). Send the whole "
    "list, oldest line first, one short fact per line (last report figures, what to check next time, an open "
    "idea). It REPLACES the notes: lines you leave out are dropped (the person can undo). Never store secrets, "
    "passwords, tokens or personal identifiers. One call per run.",
    {"type": "object", "properties": {
        "lines": {"type": "array", "items": {"type": "string"},
                  "description": "the complete new list of notes, oldest first"}},
     "required": ["lines"]},
    _handler, source="agent_notes", timeout_s=15,
    allow=lambda p: False,          # not in any role's block: only `offer()` adds it, to the agent itself
    ability="keeping short notes between runs",
    idempotency="natural"))
