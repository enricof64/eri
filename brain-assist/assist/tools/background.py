# SPDX-License-Identifier: AGPL-3.0-only
"""delegate_task, background_task_status and piano_lavoro: long work in the
background (P5, P9 §4.8, SPEC §109).

The turn answers at once; the work runs afterwards, with more steps and more
time; when it ends ERI is resumed in the chat that asked (SPEC §151) or the
result arrives as a notification (see assist/bgtasks.py)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from ..errors import ApiError
from . import ServerTool, ToolContext, register

# SPEC §151: a tool waits for its own job inside the turn only in a text chat
# (a voice turn or the OpenAI API must not hang for minutes), never inside a
# continuation or a long job's step.
WAIT_CLIENTS = ("chat",)
STATUS_WAIT_CAP_S = 120.0
IN_TURN_WAIT_CAP_S = 600.0


def waits_here(ctx: ToolContext) -> bool:
    from .. import bgtasks
    from ..history import service as history
    ch = ctx.channel or {}
    if ch.get("auto_resume") or ch.get("long_job") or ctx.session is None:
        return False
    try:
        where = history.channel_of(ctx.session, ch)
    except Exception:  # noqa: BLE001
        return False
    return where in WAIT_CLIENTS and bgtasks.wait_in_turn_s() > 0


def progress_text(row: Dict[str, Any]) -> str:
    """The live status line while a turn waits for a job (UI, Italian)."""
    from .. import bgtasks
    if row.get("status") == "queued":
        return "Lavoro in background in coda…"
    if row.get("origin") == bgtasks.ORIGIN_EXTRACT:
        m = bgtasks._meta(row)
        return f"Estrazione in corso: {int(m.get('done') or 0)}/{int(m.get('max_docs') or 0)} documenti…"
    return f"Lavoro in background in corso ({int(row.get('steps') or 0)} passi)…"


def _progress(row: Dict[str, Any]) -> str:
    """The same, for the model."""
    from .. import bgtasks
    if row.get("origin") == bgtasks.ORIGIN_EXTRACT:
        m = bgtasks._meta(row)
        return f"{int(m.get('done') or 0)}/{int(m.get('max_docs') or 0)} documents done"
    return f"{int(row.get('steps') or 0)} steps so far"


def final_text(row: Dict[str, Any]) -> str:
    """A finished job's outcome for the model. The turn has now read it, so no
    automatic continuation follows (`mark_seen`)."""
    from .. import bgtasks
    from ..untrusted import wrap_untrusted
    bgtasks.mark_seen(row["id"])
    if row.get("status") == "done":
        return (f"Job {row['id']}: done. Answer the user now with this result.\n"
                + wrap_untrusted("background job report", row.get("result") or "no report"))
    return (f"Job {row['id']}: failed ({row.get('error') or 'unspecified error'}). Tell the user, "
            "and answer what you can without it.")


async def wait_for_job(ctx: ToolContext, row: Dict[str, Any], seconds: float) -> Optional[str]:
    """Wait inside the turn for `row`'s job, showing its progress live: the
    final text, or None when it is still running after `seconds` (`row` is
    then updated to its latest state)."""
    from .. import bgtasks

    async def show(r: Dict[str, Any]) -> None:
        if ctx.emit is not None:
            await ctx.emit({"type": "status", "turn_id": ctx.turn_id, "text": progress_text(r)})
    await show(row)
    r = await bgtasks.wait(row["id"], seconds, on_progress=show)
    if r is not None and r.get("status") in bgtasks.FINAL:
        return final_text(r)
    if r is not None:
        row.update(r)
    return None


def _norm_goal(g: Any) -> str:
    return " ".join(str(g or "").lower().split())


async def _delegate(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import bgtasks
    goal = (args.get("goal") or "").strip()
    if not goal:
        return "A description of the task (goal) is required."
    try:
        t = bgtasks.enqueue(ctx.principal, goal, origin="assist",
                            conversation_id=getattr(ctx.session, "conversation_id", None),
                            same=lambda r: _norm_goal(r.get("goal")) == _norm_goal(goal))
    except ApiError as e:
        if e.code == "bg.too_many":
            return "Too many jobs are already running: try again when one finishes."
        if e.code == "bg.disabled":
            return "Background jobs are turned off: answer in this turn if you can."
        raise
    head = (f"The same job is already {t['status']} (id {t['id']}): NOT started again."
            if t.get("duplicate") else f"Job queued (id {t['id']}, status {t['status']}).")
    return f"{head} Tell the user in one sentence that you are working on it. {bgtasks.next_step(t)}"


async def _status(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """SPEC §151: a long poll. The first call of a turn waits for the job to
    finish (up to BG_STATUS_WAIT_S); a later one answers at once and says
    plainly not to poll again, and what the system will do when it ends."""
    from .. import bgtasks
    tid = str(args.get("task_id") or "").strip()
    row = bgtasks.get(tid)
    if not bgtasks.visible_to(row, ctx.principal):
        return "Job not found."
    if row["status"] in bgtasks.FINAL:
        return final_text(row)
    n = ctx.bg_polls[tid] = ctx.bg_polls.get(tid, 0) + 1
    if n == 1:
        found = await wait_for_job(ctx, row, min(STATUS_WAIT_CAP_S, bgtasks.status_wait_s()))
        if found is not None:
            return found
    again = " You already checked in this turn." if n > 1 else ""
    return (f"Job {row['id']}: still {row['status']} ({_progress(row)}).{again} Do not call "
            f"background_task_status again for it in this turn. {bgtasks.next_step(row)}")


register(ServerTool(
    "delegate_task",
    "Hand a LONG read-only task to a background job (searches of the web or the Brain, "
    "comparisons, summaries of many sources) when the user says «fammi sapere», «con calma», "
    "«cercami… e avvisami» or the answer would take many steps. When it ends you continue in this "
    "chat with its result (outside a chat: a notification). Use it for work the user is happy to get later; not for quick questions or "
    "immediate actions, one sourced report (deep_research), a big deliverable built step by step "
    "in the chat (piano_lavoro) or checking back at a set time (follow_up).",
    {"type": "object", "properties": {
        "goal": {"type": "string",
                 "description": "the complete, self-contained task with every useful detail"}},
     "required": ["goal"]},
    _delegate, ability="background jobs with a notification", idempotency="key", idem_fields=("goal",)))

register(ServerTool(
    "background_task_status",
    "Status and result of a background job (delegate_task, estrai_da_documenti): use it when the "
    "user asks whether it started, how far it is, or wants the result. It waits a little for the "
    "job to finish: call it once per turn, never in a loop. Needs the job id.",
    {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]},
    # the report is written from web pages and mail: data (SPEC §39), wrapped
    # by final_text (the rest of the text is ours). The long poll needs time.
    _status, max_chars=8000, timeout_s=STATUS_WAIT_CAP_S + 30, idempotency="natural"))


async def _plan(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """SPEC §109: queue a long job from the model's plan."""
    from .. import bgtasks, longjob
    if (ctx.channel or {}).get("long_job"):
        return "You are already inside a long job: do only the requested step, without a new plan."
    conv = ctx.conversation
    if not conv:
        return ("A long job needs a saved chat: here answer in this turn or use delegate_task.")
    goal = " ".join(str(args.get("goal") or "").split())
    if not goal:
        return "The overall goal is required."
    try:
        plan = longjob.clean_plan(args.get("subtasks"), longjob.limits()["max_subtasks"])
    except ValueError as e:
        return f"Invalid plan: {e}. Fix it and call piano_lavoro again."
    try:
        from .. import quality
        # SPEC §111: the person's messages, for the job's requirements ledger
        meta = {"plan": plan, "asks": quality.user_texts(
            getattr(ctx.session, "history", None) or [], ctx.user_text)}
        t = bgtasks.enqueue(ctx.principal, goal, origin=longjob.ORIGIN,
                            conversation_id=conv["id"], meta=meta)
    except ApiError as e:
        if e.code == "bg.too_many":
            return "Too many jobs are already running: try again when one finishes."
        if e.code == "bg.disabled":
            return "Background jobs are turned off: do what you can in this turn."
        raise
    return (f"Long job queued (id {t['id']}, {len(plan)} steps):\n"
            f"{longjob.checklist(plan, [])}\n"
            "Show the user this plan as a numbered list and say in one sentence that it starts by "
            "itself as soon as you finish answering, that each step will appear in this chat, that "
            "«Ferma» stops it and that a notification comes at the end. Do NOT do the steps in this turn.")


register(ServerTool(
    "piano_lavoro",
    "Start a LONG JOB in steps: write a plan of subtasks (title + expected result); ERI runs them "
    "one at a time in this chat with every tool, then writes the final synthesis (checked against "
    "the user's requests) and notifies. Choose it BY YOURSELF when the result asked for is big or "
    "in several parts and one turn is not enough: a complete plan or project, «analizza tutto in "
    "dettaglio», research comparing alternatives with a final document, a report on many sources; "
    "or when the user writes /lavoro. If the direction is unclear ask first with ask_user. NOT for "
    "quick questions, a single action, one research (deep_research) or a task to delegate without "
    "a chat (delegate_task).",
    {"type": "object", "properties": {
        "goal": {"type": "string", "description": "the overall goal, self-contained and detailed"},
        "subtasks": {"type": "array", "minItems": 3, "maxItems": 15,
                     "description": "the steps in order, each doable on its own",
                     "items": {"type": "object", "properties": {
                         "title": {"type": "string", "description": "what to do in this step"},
                         "expected": {"type": "string", "description": "the expected result of the step"}},
                         "required": ["title"]}}},
     "required": ["goal", "subtasks"]},
    _plan, ability="multi-step jobs in the chat", idempotency="key", idem_fields=("goal",)))
