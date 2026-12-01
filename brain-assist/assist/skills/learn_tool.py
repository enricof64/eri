# SPDX-License-Identifier: AGPL-3.0-only
"""`save_skill` (SPEC §159): ERI saves, or improves, one of the person's
procedures during a turn. The gate is `learn.save`.

Offered in every turn of a person's own conversations, like `load_skill`
(a fixed tool set: the cached prefix does not depend on what ERI learned);
never in a shared account's conversation, never to a service token or a
channel role, never to an agent ERI consults (it answers ERI, not the
person).
"""
from __future__ import annotations

from typing import Any, Dict

from ..tools import ServerTool, ToolContext, register
from . import SCOPE_PERSONAL, SCOPE_WORK
from .learn import Refused, save, saved_line
from .tool import _allow, person_of

NAME = "save_skill"
WHY = {"task": "task", "correction": "correction", "explicit": "explicit"}


async def _save(ctx: ToolContext, args: Dict[str, Any]) -> str:
    p = ctx.principal
    space = getattr(p, "space", None)
    conv = (ctx.conversation or {}).get("id") if ctx.conversation else None
    try:
        action, s = save(person_of(p), name=str(args.get("name") or ""),
                         description=str(args.get("description") or ""), body=str(args.get("body") or ""),
                         why=WHY.get(str(args.get("why") or ""), "task"), sid=str(args.get("id") or "").strip(),
                         scope=SCOPE_WORK if space is not None else SCOPE_PERSONAL,
                         ctx={"conversation_id": conv, "agent_id": ctx.agent_id or None},
                         force_new=bool(args.get("new")))
    except Refused as e:
        return f"Not saved: {e.text}"
    return saved_line(action, s)


TOOL = register(ServerTool(
    name=NAME,
    description=(
        "Save a reusable PROCEDURE (how to do a recurring task for this user) as their skill, or improve "
        "one you saved. Save when a multi-step task just worked and will recur, when the user corrects "
        "how you did it, or asks you to remember how. Never facts (use remember), one-offs, secrets or "
        "needless personal details. If a listed procedure covers the task, load it and pass its id with "
        "the whole new text. English. Then say it in one short line (undo: Studio → Skill)."),
    parameters={"type": "object", "properties": {
        "name": {"type": "string", "description": "2-6 words: the task"},
        "description": {"type": "string", "description": "Use when <trigger>. <what it does>."},
        "body": {"type": "string", "description": "Markdown: ## When to use, ## Steps, ## Checks, ## Pitfalls"},
        "why": {"type": "string", "enum": ["task", "correction", "explicit"]},
        "id": {"type": "string", "description": "improve this procedure of yours"},
        "new": {"type": "boolean", "description": "a different task despite a similar name"}},
        "required": ["name", "description", "body"]},
    handler=_save, timeout_s=5, source="skills", allow=_allow,
    max_chars=1500, idempotency="key", idem_fields=("name",)))
