"""Continue a chat once an approval made in it has a final outcome (§26.5)."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, Dict

from .auth import Principal
from .history import service as history
from . import egress, orchestrator, turns

log = logging.getLogger("brain-assist.autoresume")


async def after_approval(row: Dict[str, Any], title: str, summary: str, body: str) -> str:
    """Record a compact outcome and start one detached chat turn when idle.

    The approval row is claimed by ``approvals._claim`` before this is called,
    so this function is deliberately not a retry mechanism: one approval can
    create at most one automatic continuation.

    The outcome is a user-side entry of the timeline, and the continuation
    ANSWERS THAT ENTRY (`regenerate_of`): it records no user message of its
    own — before, the same outcome showed twice (2026-10-14). While another
    turn is streaming the entry is added only when that turn ends, so it sits
    right before its answer instead of in the middle of the other exchange.
    """
    cid = row.get("conversation_id")
    owner = row.get("owner")
    if not cid or not owner:
        return "skipped"
    outcome = ". ".join(x for x in (title, summary or body) if x).strip()
    prompt = "[Esito dell'approvazione] " + outcome
    # This is a real user-side event in the timeline, not hidden assistant
    # context.  Clients render it compactly and expose raw result separately.
    extra = {"event": {"type": "approval", "approval_id": row["id"],
                       "status": row.get("status"), "title": title,
                       "summary": summary or body, "result": row.get("result") or ""}}
    if not history.can_note(cid, owner):
        # The conversation is gone (deleted, never persisted) or not the
        # owner's: there is nothing to continue, and a turn there would only
        # fail.  The caller falls back to the session note.
        return "skipped"
    if turns.running(cid) is not None:
        # B5: a turn is streaming in that conversation: continue right after
        # it (before, "queued" enqueued nothing and the continuation was lost)
        turns.after_turn(cid, lambda: _start_when_idle(row, cid, owner, prompt, extra))
        return "queued"
    return "started" if _note_and_start(row, cid, owner, prompt, extra) else "skipped"


async def _start_when_idle(row: Dict[str, Any], cid: str, owner: str, prompt: str,
                           extra: Dict[str, Any]) -> None:
    if turns.running(cid) is not None:          # another turn got there first
        turns.after_turn(cid, lambda: _start_when_idle(row, cid, owner, prompt, extra))
        return
    if not _note_and_start(row, cid, owner, prompt, extra):
        log.info("approval %s: conversation %s gone, no continuation", row["id"], cid)


def _note_and_start(row: Dict[str, Any], cid: str, owner: str, prompt: str,
                    extra: Dict[str, Any]) -> bool:
    noted = history.append_note(cid, owner, prompt, "approval_outcome", role="user", extra=extra)
    if noted is None:
        return False
    _start(row, cid, owner, prompt, noted)
    return True


def _start(row: Dict[str, Any], cid: str, owner: str, prompt: str, note_id: str) -> None:
    """One detached chat turn continuing `cid` with the approval outcome
    (already in the timeline as the user-side note `note_id`, which the turn
    answers)."""
    # A minimal owner principal is enough: history verifies it against the
    # conversation owner.  It intentionally grants no shared scopes.
    p = Principal(owner, (owner,), "approval-auto", owner, display_name=owner)
    space = None
    if row.get("space_id"):
        # SPEC §54.5: a work space's request continues as the member who asked,
        # in the space (rebuilt in `go`: never as the bare work scope)
        from . import spaces
        p = spaces.stub(p, {"space_id": row["space_id"], "speaker": row.get("requested_by")})
        space = {"id": row["space_id"]}
    # get_session has no `client` parameter: the client (which decides the
    # tools offered, e.g. artifacts) is a session attribute set right after.
    sess = orchestrator.get_session(p, None)
    sess.conversation_id = cid
    sess.client = "chat"
    turn_id = "approval-" + uuid.uuid4().hex[:16]
    run = turns.TurnRun(turn_id, owner, "chat", prompt,
                        person=str(row.get("requested_by") or "") if space else "", space=space)
    run.sess = sess
    viewers = turns.viewers(owner, cid)
    if viewers:
        # Exactly one websocket owns a stream just like an attached turn.
        run.conn = viewers[0]

    async def go() -> None:
        nonlocal p
        status, err = "done", None
        try:
            if space is not None:
                from .auth import current_scope
                p = await current_scope(p)        # space.member_gone once they left
            async def delta(text: str) -> None:
                await run.emit({"type": "text_delta", "turn_id": turn_id, "delta": text})
            async def stat(text: str) -> None:
                await run.emit({"type": "status", "turn_id": turn_id, "text": text})
            res = await orchestrator.start_turn(p, sess, prompt, turn_id=turn_id, t0=time.perf_counter(),
                                                on_delta=delta, on_status=stat, on_event=run.emit,
                                                conversation_id=cid, regenerate_of=note_id, client="chat",
                                                channel={"client": "chat", "auto_resume": True},
                                                # The outcome is server output, not the user:
                                                # read-only built-ins, no egress. The agent's
                                                # own tool servers stay (the agent can check
                                                # and report), but every non-read call there
                                                # needs the phone (registry.invoke).
                                                allowed_tools=egress.AUTORESUME_TOOLS,
                                                agent_servers=True)
            await run.emit({"type": "text_done", "turn_id": turn_id, "text": res.text})
            await run.emit({"type": "done", "turn_id": turn_id, "conversation_id": res.conversation_id,
                            "message_id": res.message_id, "expect_followup": False,
                            "timings": res.timings})
        except Exception as exc:  # turn status + detached push still matter
            status, err = "error", type(exc).__name__
            log.exception("approval %s automatic continuation failed", row["id"])
            await run.emit({"type": "error", "turn_id": turn_id, "code": "approval.resume_failed",
                            "message": "automatic continuation failed"})
        finally:
            await turns.finish(run, status, err)

    run.task = asyncio.create_task(go())
