"""delegate_task, background_task_status and piano_lavoro: long work in the
background (P5, P9 §4.8, SPEC §109).

The turn answers at once; the work runs afterwards, with more steps and more
time, and the result arrives as a notification (see assist/bgtasks.py)."""
from __future__ import annotations

from typing import Any, Dict

from ..errors import ApiError
from . import ServerTool, ToolContext, register


async def _delegate(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import bgtasks
    goal = (args.get("goal") or "").strip()
    if not goal:
        return "A description of the task (goal) is required."
    try:
        t = bgtasks.enqueue(ctx.principal, goal, origin="assist",
                            conversation_id=getattr(ctx.session, "conversation_id", None))
    except ApiError as e:
        if e.code == "bg.too_many":
            return "Too many jobs are already running: try again when one finishes."
        if e.code == "bg.disabled":
            return "Background jobs are turned off: answer in this turn if you can."
        raise
    return (f"Job queued (id {t['id']}, status {t['status']}). Tell the user in one sentence that you are "
            "working on it and a notification will bring the result; to check it use background_task_status.")


async def _status(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import bgtasks
    tid = str(args.get("task_id") or "").strip()
    row = bgtasks.get(tid)
    if not bgtasks.visible_to(row, ctx.principal):
        return "Job not found."
    task = bgtasks._public(row, full=True)
    status = task["status"]
    if status == "done":
        return f"Job {task['id']}: done. Result: {task.get('result') or 'no report'}"
    if status == "failed":
        return f"Job {task['id']}: failed ({task.get('error') or 'unspecified error'})."
    return f"Job {task['id']}: {status} ({task.get('steps') or 0} steps so far)."


register(ServerTool(
    "delegate_task",
    "Hand a LONG read-only task to a background job (searches of the web or the Brain, "
    "comparisons, summaries of many sources) when the user says «fammi sapere», «con calma», "
    "«cercami… e avvisami» or the answer would take many steps. The result arrives later as a "
    "notification. Use it for work the user is happy to get later; not for quick questions or "
    "immediate actions, one sourced report (deep_research), a big deliverable built step by step "
    "in the chat (piano_lavoro) or checking back at a set time (follow_up).",
    {"type": "object", "properties": {
        "goal": {"type": "string",
                 "description": "the complete, self-contained task with every useful detail"}},
     "required": ["goal"]},
    _delegate, ability="background jobs with a notification"))

register(ServerTool(
    "background_task_status",
    "Status and result of a job started with delegate_task: use it when the user asks whether it "
    "started, how far it is, or wants the result. Needs the id delegate_task returned.",
    {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]},
    # the report is written from web pages and mail: data (SPEC §39)
    _status, untrusted="background job report", max_chars=8000))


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
    _plan, ability="multi-step jobs in the chat"))
