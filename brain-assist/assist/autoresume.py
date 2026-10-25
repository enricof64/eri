"""Continue a chat once an approval made in it has a final outcome (§26.5)."""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .auth import Principal
from .history import service as history
from . import egress, orchestrator, turns

log = logging.getLogger("brain-assist.autoresume")

# conversation_id -> outcomes waiting for the debounce: (row, title, summary)
_PENDING: Dict[str, List[Tuple[Dict[str, Any], str, str]]] = {}
# Chain limit: Dict[cid, (count, ts)] auto-continuations without user message
_CHAIN: Dict[str, Tuple[int, float]] = {}
# Pending flush tasks per cid: Dict[cid, Task] to avoid scheduling duplicates
_FLUSH_TASKS: Dict[str, asyncio.Task] = {}
# Global semaphore per event loop: (loop, semaphore)
_SEMAPHORE: Optional[Tuple[Any, asyncio.Semaphore]] = None


def _get_semaphore() -> asyncio.Semaphore:
    """Lazily create a semaphore for this event loop (tests use different loops)."""
    global _SEMAPHORE
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _SEMAPHORE is None or _SEMAPHORE[0] is not loop:
        max_concurrent = 1
        try:
            max_concurrent = max(1, int(os.getenv("AUTORESUME_MAX_CONCURRENT", "1")))
        except ValueError:
            pass
        _SEMAPHORE = (loop, asyncio.Semaphore(max_concurrent))
    return _SEMAPHORE[1]


def debounce_seconds() -> float:
    """AUTORESUME_DEBOUNCE_S (default 3.0, float)."""
    try:
        return max(0.0, float(os.getenv("AUTORESUME_DEBOUNCE_S", "3.0")))
    except ValueError:
        return 3.0


def max_chain() -> int:
    """AUTORESUME_MAX_CHAIN (default 2): consecutive auto-continuations."""
    try:
        return max(1, int(os.getenv("AUTORESUME_MAX_CHAIN", "2")))
    except ValueError:
        return 2


async def note_only(row: Dict[str, Any], title: str, summary_or_body: str) -> str:
    """Add a SILENT assistant-side note (expired/cancelled approvals).

    The outcome is recorded in the history but does NOT start a continuation.
    It's appended as a note, not a user message. The model reads it via
    _session_note so it understands what happened (2026-10-25)."""
    cid = row.get("conversation_id")
    owner = row.get("owner")
    if not cid or not owner:
        return "skipped"
    outcome = ". ".join(x for x in (title, summary_or_body) if x).strip()
    prompt = "[Esito dell'approvazione] " + outcome
    extra = {"event": _event(row, title, summary_or_body), "silent": True}
    if not history.can_note(cid, owner):
        return "skipped"
    if turns.running(cid) is not None:
        # Defer until the turn ends
        turns.after_turn(cid, lambda: _note_only_impl(row, cid, owner, prompt, extra))
        return "queued"
    return "noted" if _note_only_impl(row, cid, owner, prompt, extra) else "skipped"


def _note_only_impl(row: Dict[str, Any], cid: str, owner: str, prompt: str,
                    extra: Dict[str, Any]) -> bool:
    """Append a silent note and notify the session (no continuation turn)."""
    history.append_note(cid, owner, prompt, "approval_outcome", role="assistant", extra=extra)
    from . import approvals
    approvals._session_note(row, f"{extra['event']['title']}. {extra['event']['summary']}".strip())
    return True


async def after_approval(row: Dict[str, Any], title: str, summary: str, body: str) -> str:
    """Record a final outcome; continue the chat once for all of them (§26.7).

    The approval row is claimed by ``approvals._claim`` before this is called,
    so this function is deliberately not a retry mechanism: one approval can
    create at most one automatic continuation.

    `expired`/`cancelled`: only a silent note, never a turn (2026-10-25: every
    expiry restarted the chat, which asked the same approvals again, which
    expired again). `executed`/`failed`/`denied`: queued for
    `AUTORESUME_DEBOUNCE_S`, then ONE user-side entry with every outcome of the
    conversation and ONE continuation answering it (`regenerate_of`, no user
    message of its own), started only when no turn is streaming there.
    """
    cid = row.get("conversation_id")
    owner = row.get("owner")
    if not cid or not owner:
        return "skipped"
    if row.get("status") in ("expired", "cancelled"):
        return await note_only(row, title, summary or body)
    if not history.can_note(cid, owner):
        # The conversation is gone (deleted, never persisted) or not the
        # owner's: there is nothing to continue, and a turn there would only
        # fail.  The caller falls back to the session note.
        return "skipped"
    _PENDING.setdefault(cid, []).append((row, title, summary or body))
    t = _FLUSH_TASKS.get(cid)
    if t is None or t.done():
        delay = debounce_seconds()

        async def later() -> None:
            await asyncio.sleep(delay)
            _FLUSH_TASKS.pop(cid, None)
            await _flush(cid, owner)
        _FLUSH_TASKS[cid] = asyncio.get_running_loop().create_task(later())
    return "queued"


async def _respawn(cid: str, owner: str) -> None:
    """`turns.after_turn` callback: the flush in its own task, so waiting for
    the semaphore never holds up the conversation's other callbacks."""
    if cid in _FLUSH_TASKS and not _FLUSH_TASKS[cid].done():
        return                                  # a flush is already scheduled
    _FLUSH_TASKS[cid] = asyncio.get_running_loop().create_task(_flush(cid, owner))


def _event(row: Dict[str, Any], title: str, summary: str) -> Dict[str, Any]:
    return {"type": "approval", "approval_id": row["id"], "status": row.get("status"),
            "title": title, "summary": summary, "result": row.get("result") or ""}


async def _flush(cid: str, owner: str) -> None:
    """The outcomes queued for `cid`: one entry, at most one turn."""
    if turns.running(cid) is not None:
        turns.after_turn(cid, lambda: _respawn(cid, owner))
        return
    async with _get_semaphore():
        # at most AUTORESUME_MAX_CONCURRENT continuations in the process;
        # a turn may have started while waiting
        if turns.running(cid) is not None:
            turns.after_turn(cid, lambda: _respawn(cid, owner))
            return
        items = _PENDING.pop(cid, [])
        if not items or not history.can_note(cid, owner):
            return
        count, since = _CHAIN.get(cid, (0, 0.0))
        if turns.last_user_turn(cid) > since:
            count = 0                           # the person wrote in between
        if count >= max_chain():
            log.warning("autoresume: conversation %s, %d automatic continuations in a row: "
                        "outcomes recorded, no turn", cid, count)
            for row, title, summary in items:
                _note_only_impl(row, cid, owner, "[Esito dell'approvazione] "
                                + ". ".join(x for x in (title, summary) if x).strip(),
                                {"event": _event(row, title, summary), "silent": True})
            return
        _CHAIN[cid] = (count + 1, time.time())
        lines = [". ".join(x for x in (title, summary) if x).strip() for _r, title, summary in items]
        prompt = "[Esito dell'approvazione] " + "\n".join(lines)
        row0, title0, summary0 = items[0]
        # This is a real user-side event in the timeline, not hidden assistant
        # context.  Clients render it compactly and expose raw result separately.
        extra = {"event": _event(row0, title0, summary0),
                 "approvals": [_event(r, t, s) for r, t, s in items]}
        noted = history.append_note(cid, owner, prompt, "approval_outcome", role="user", extra=extra)
        if noted is None:
            log.info("conversation %s gone, no continuation", cid)
            return
        run = _start(items[-1][0], cid, owner, prompt, noted)
        try:
            if run is not None and run.task is not None:
                await run.task
        except Exception:  # noqa: BLE001 - logged by the turn itself
            pass


def _start(row: Dict[str, Any], cid: str, owner: str, prompt: str, note_id: str) -> "turns.TurnRun":
    """One detached chat turn continuing `cid` with the approval outcome
    (already in the timeline as the user-side note `note_id`, which the turn
    answers). Runs in background LLM lane (2026-10-25)."""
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
            from . import llm
            # Run in background LLM lane: do not block primary inference (2026-10-25)
            with llm.background():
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

    # Registered BEFORE the task exists (2026-10-25): until its first event
    # the turn was invisible to `turns.running`, and three expiries in one
    # sweep started three turns.
    turns.reserve(cid, run)
    run.task = asyncio.create_task(go())
    return run


def reset() -> None:
    """Tests only: clear pending outcomes and chain state."""
    global _SEMAPHORE
    _PENDING.clear()
    _CHAIN.clear()
    for t in list(_FLUSH_TASKS.values()):
        if not t.done():
            t.cancel()
    _FLUSH_TASKS.clear()
    _SEMAPHORE = None
