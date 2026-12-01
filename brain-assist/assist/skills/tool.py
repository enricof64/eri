# SPDX-License-Identifier: AGPL-3.0-only
"""`load_skill` (SPEC §42, §42.8): ERI reads one of the person's skills.

- `id` — a skill listed under «Skills on request» in the system prompt;
- `query` — a name or keywords: how ERI finds a skill of the person's
  **catalog** (installed, never listed in the prompt) when the person
  explicitly asks for it («usa la skill X»). One clear match is read at once;
  several are listed for ERI to pick (or ask); a skill that is installed but
  off is named, with where to turn it on.

Offered in every turn of a person's own conversations (a fixed tool set: the
prompt cache does not depend on which skills exist); never in a shared
account's conversation, never to a service token or a channel role (those
pass a closed `allowed_tools`). What it loads stays in the conversation
(the orchestrator keeps the result whole; the history replays it, §42.8).
"""
from __future__ import annotations

from typing import Any, Dict

from ..auth import Principal
from ..tools import ServerTool, ToolContext, register
from . import EXACT, TOOL_NAME, entries_for, limits, load_file_text, load_text, note_used, search

NAME = TOOL_NAME
LIST_MAX = 8
CATALOG_LIST_MAX = 40


def _allow(p: Principal) -> bool:
    # A person, or a person in a work space (SPEC §53: their work-scoped
    # skills); never a shared account's conversation, never a service.
    return not p.unrestricted and (not p.speaker or getattr(p, "space", None) is not None)


def _line(e) -> str:
    d = " ".join((e.skill.description or "").split())
    d = d if len(d) <= 140 else d[:139] + "…"
    return f"- {e.skill.id} — {e.skill.name}" + (f": {d}" if d else "")


def person_of(p: Principal) -> str:
    """Whose skills a turn uses: the speaker in a work space, else the user."""
    return p.speaker if getattr(p, "space", None) is not None else p.user_id


def _loaded(ctx: ToolContext, s) -> str:
    note_used(person_of(ctx.principal), s.id)     # SPEC §159: usage of a skill
    return load_text(s)


async def _load(ctx: ToolContext, args: Dict[str, Any]) -> str:
    sid = str(args.get("id") or "").strip()
    query = str(args.get("query") or "").strip()
    every = entries_for(ctx.principal)       # SPEC §53: the space's scope of skills
    mine = [e for e in every if e.enabled]
    exact = next((x for x in mine if x.skill.id == sid.lower()), None) if sid else None
    path = str(args.get("file") or "").strip()
    if path:
        # SPEC §184: one file the skill bundles, as data
        if exact is None:
            return "To read a skill's file, give the skill's exact id together with `file`."
        return load_file_text(exact.skill, path, limits()["body"])
    if exact is not None:
        return _loaded(ctx, exact.skill)
    q = query or sid
    if not q:
        cat = [e for e in mine if e.mode == "catalog"]
        if not cat:
            return "No skills in the user's catalog."
        more = len(cat) - CATALOG_LIST_MAX
        return (f"User's catalog: {len(cat)} skills.\n" + "\n".join(_line(e) for e in cat[:CATALOG_LIST_MAX])
                + (f"\n… and {more} more: search with query." if more > 0 else ""))
    hits = search(mine, q, LIST_MAX)
    if hits and (hits[0][0] >= EXACT or len(hits) == 1
                 or (hits[0][0] >= 3 and hits[0][0] >= 2 * hits[1][0])):
        return _loaded(ctx, hits[0][1].skill)
    if hits:
        return ("Multiple skills match «" + q[:80] + "»: pick the right one and call "
                "load_skill with its id (or ask the user which one):\n" + "\n".join(_line(e) for _, e in hits))
    off = search([e for e in every if not e.enabled], q, 3)
    if off:
        names = ", ".join(f"«{e.skill.name}»" for _, e in off)
        return (f"Skill «{q[:80]}» not found among the active ones. Installed but disabled: {names} — "
                "the user can enable them in Studio → Skills.")
    return (f"Skill «{q[:80]}» not found in the user's collection. They can import them in Studio → "
            "Skills («Importa da URL» or «Importa una raccolta»).")


TOOL = register(ServerTool(
    name=NAME,
    description=("Read the full text of one of the user's skills before following it: by `id` "
                 "(listed under «Skills on request» in the system prompt) or, for the user's skill "
                 "catalog (not listed), by `query` = the name or keywords the user said, only when "
                 "they explicitly ask to use a skill or which skills they have (empty query = list "
                 "the catalog). With `id` and `file`: one of the files that skill bundles (listed when "
                 "the skill is loaded). Text only: it grants no tool or permission."),
    parameters={"type": "object", "properties": {
        "id": {"type": "string", "description": "The skill id, as listed (e.g. 'meal-plan-1a2b')."},
        "query": {"type": "string", "description": "Name or keywords of a catalog skill "
                                                    "(e.g. 'brainstorming', 'diagram design')."},
        "file": {"type": "string", "description": "A file the skill bundles, as listed when it was "
                                                   "loaded (e.g. 'references/checklist.md')."}},
        "required": []},
    handler=_load, timeout_s=5, source="skills", allow=_allow,
    max_chars=limits()["body"] + 6000, idempotency="natural"))
