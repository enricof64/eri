# SPDX-License-Identifier: MPL-2.0
"""What happens after a decision: settling the outcome (cards, push, conversation, auto-resume), held
batch outcomes, the expiry sweeper and recovery after a restart."""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import notify, notify_owner, workers
from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from .rules import log


# ── after the approval ──────────────────────────────────────────────────────

_TASKS: set = set()


async def drain() -> None:
    """Wait for the executions in progress (tests and orderly shutdown)."""
    while _TASKS:
        await asyncio.gather(*list(_TASKS), return_exceptions=True)


def _session_note(r: Dict[str, Any], text: str) -> None:
    """The outcome reaches the model's context of the sessions bound to the
    request's conversation (or the session that asked): queued in their
    `inbox`, read at their next turn (also when a turn is running now)."""
    from .. import orchestrator
    orchestrator.note_to_sessions(r["owner"], r.get("conversation_id"), r.get("session_id"),
                                  f"(Aggiornamento: {text})")


# Kinds whose outcome goes into the conversation and may continue it (§26.5).
# ERI Code follows its own session: its approvals never start a chat turn; a
# code task started from the chat writes its own notes there (SPEC §144).
NO_RESUME_KINDS = ("code", "code_task")
_BATCH_HELD: Dict[str, List[Tuple[float, Dict[str, Any], str, str, str]]] = {}
_BATCH_OPEN: set = set()          # batch ids whose decision call is still being applied
HOLD_MAX_S = 330.0                # longest an outcome is held (a little over the longest executor timeout)
SETTLE_WINDOW_S = 1800.0      # an expiry found later than this is just recorded


def _claim(aid: str) -> bool:
    """At most one settlement per request (and so at most one auto-resume)."""
    return _ap._write("UPDATE approvals SET settled=1 WHERE id=? AND settled=0", (aid,)) == 1


async def _outcome(r: Dict[str, Any], title: str, body: str, *, push: bool = True) -> None:
    """A request was decided, executed, failed or expired (§26.4, §26.5):
    1. the cards in the chats update (clients move them out of the pinned
       area into the timeline);
    2. a push with the outcome, unless the chat that showed it is still open
       (and never for an expiry: the request's notification times out by itself);
    3. the conversation it came from gets the outcome as a compact entry and,
       when nothing else is running there, the agent continues by itself. Expired
       and cancelled get a silent note only, no continuation (2026-10-25)."""
    if not _claim(r["id"]):
        return
    summary = r.get("summary") or _ap.summarize(body)
    if not summary and str(body).lstrip()[:1] in "{[":
        summary = "Dettagli nell'app."          # never raw JSON in a notification
    shown = False
    for conn in _ap._viewers(r):
        try:
            await conn.send({"type": "approval_update", "conversation_id": r.get("conversation_id"),
                             "approval": {**_ap.card(r, getattr(conn, "p", None), car=_ap.conn_is_car(conn)), "outcome_title": title,
                                          "summary": summary}})
            shown = True
        except Exception:  # noqa: BLE001
            continue
    if _ap._code_viewers(r):
        shown = True               # the Code screen on view updates its card itself
    # Asked and seen in the chat, never pushed, and the chat is still open:
    # the outcome shows there, no push.
    # A batch decision (one call from a screen the person is using) never sends
    # one push per item: the cards update in place and the continuation is one.
    from .. import outcome_check
    # SPEC §775: the request is answered, so its archive row is read (66 stayed «unread» for good) and gone elsewhere
    if r.get("notification_id"):
        try:
            from .. import inbox
            done = inbox.mark_read_ids(_ap.target(r), [r["notification_id"]])
            if done:
                await notify.dismiss(_ap.target(r), done)
        except Exception:  # noqa: BLE001 - the outcome below matters more
            log.exception("APPROVAZIONE %s: request not marked read", r["id"])
    force = outcome_check.should_push(r)         # SPEC §420: a wrong target is never noise (once: after `_claim`)
    if force or (push and not r.get("batch_id") and not (shown and r.get("inline") and not r.get("pushed"))):
        payload = {"type": "approval_result", "title": title, "body": summary or body,
                   "deep_link": f"brain://approvals/{r['id']}",
                   "approval": {"id": r["id"], "status": r["status"]}}
        try:
            await notify.notify(_ap.target(r), payload, channel="push", category="approval",
                                source="azione_server" if (r.get("kind") or "ops") == "ops" else str(r["kind"]),
                                app=_ap._approver_app(_ap.target(r), r.get("app") or notify_owner.approvals_app()), **_ap._sp_kw(r))
        except Exception:  # noqa: BLE001 - a lost push must not lose the outcome below
            log.exception("APPROVAZIONE %s: outcome push failed", r["id"])
    handler = _ap.OUTCOME_HANDLERS.get(r.get("kind") or "ops")
    if handler is not None:
        try:
            await handler(r)
        except Exception:  # noqa: BLE001 - the outcome below still reaches the model
            log.exception("APPROVAZIONE %s: outcome handler %s", r["id"], r.get("kind"))
    if (r.get("kind") or "ops") in NO_RESUME_KINDS:
        _ap._session_note(r, f"{title}. {summary or body}".strip())
        return
    # Expired or cancelled: silent note only, no continuation (2026-10-25)
    if r.get("status") in ("expired", "cancelled"):
        from .. import autoresume
        try:
            await autoresume.note_only(r, title, summary or body)
        except Exception:  # noqa: BLE001 - never lose the outcome for the model
            log.exception("APPROVAZIONE %s: note_only failed", r["id"])
            _ap._session_note(r, f"{title}. {summary or body}".strip())
        log.info("APPROVAZIONE %s: esito %s (silent note)", r["id"], r["status"])
        return
    # executed/failed/denied: enqueue for debounced turn
    from .. import autoresume
    batch_rows = [(r, title, summary, body)]
    bid = r.get("batch_id")
    if bid:
        # A batch: its outcomes are held until the whole decision call is applied AND the last
        # item has finished, then released together, so ONE continuation answers all of them
        # (the 3 s debounce alone would split a batch whose items take longer than that).
        if bid in _BATCH_OPEN or any(x["id"] != r["id"] for x in _ap._rows(
                "SELECT id FROM approvals WHERE batch_id=? AND status='approved'", (bid,))):
            _BATCH_HELD.setdefault(bid, []).append((time.time(), r, title, summary, body))
            log.info("APPROVAZIONE %s: esito trattenuto (batch %s ancora in corso)", r["id"], bid)
            return
        batch_rows = [(x[1], x[2], x[3], x[4]) for x in _BATCH_HELD.pop(bid, [])] + batch_rows
    how = await _resume_all(batch_rows, r)
    if how in ("skipped", "error"):
        _ap._session_note(r, f"{title}. {summary or body}".strip())
    log.info("APPROVAZIONE %s: esito %s nella conversazione: %s", r["id"], r["status"], how)


async def _resume_all(batch_rows: list, r: Optional[Dict[str, Any]] = None) -> str:
    """Hand the outcomes to the auto-resume together (one debounce -> one continuation)."""
    from .. import autoresume
    how = "error"
    for br, bt, bs, bb in batch_rows:
        try:
            how = await autoresume.after_approval(br, bt, bs, bb)
        except Exception:  # noqa: BLE001 - never lose the outcome for the model
            log.exception("APPROVAZIONE %s: automatic continuation failed", br["id"])
            how = "error"
        if br is not r and how in ("skipped", "error"):
            _ap._session_note(br, f"{bt}. {bs or bb}".strip())
    return how


async def release_held(now: Optional[float] = None, force_batch: str = "") -> int:
    """Release the held outcomes of batches that are done (no item still `approved`, decision
    call over) or held longer than HOLD_MAX_S (a hung executor must not swallow them)."""
    now = time.time() if now is None else now
    n = 0
    for bid in list(_BATCH_HELD):
        if bid in _BATCH_OPEN and bid != force_batch:
            continue
        held = _BATCH_HELD.get(bid) or []
        running = _ap._rows("SELECT id FROM approvals WHERE batch_id=? AND status='approved'", (bid,))
        if running and held and now - min(h[0] for h in held) < HOLD_MAX_S:
            continue
        _BATCH_HELD.pop(bid, None)
        n += len(held)
        await _resume_all([(h[1], h[2], h[3], h[4]) for h in held])
    return n


async def sweep(now: Optional[float] = None) -> int:
    """Expired requests get their outcome like the others: the card leaves the
    chat and the conversation continues («è scaduta», §26.5). Run every few
    seconds by `start_sweeper`; returns how many were settled."""
    now = now if now is not None else time.time()
    _ap.expire_old(now)
    try:
        await release_held(now)
    except Exception:  # noqa: BLE001
        log.exception("APPROVAZIONI: release of held batch outcomes failed")
    try:
        await _ap.release_code_holds(now)
    except Exception:  # noqa: BLE001
        log.exception("APPROVAZIONI: release of held Code requests failed")
    try:
        await _ap.remind(now)
    except Exception:  # noqa: BLE001
        log.exception("APPROVAZIONI: reminder pass failed")
    try:
        _ap._prune_images(now)
    except OSError:
        pass
    rows = _ap._rows("SELECT * FROM approvals WHERE status IN ('expired','cancelled') AND settled=0 "
                 "AND created>?", (now - SETTLE_WINDOW_S,))
    n = 0
    for r in rows:
        if r["status"] == "cancelled":
            # withdrawn (requester gone, push undelivered, wrong nonces): the
            # turn that asked already said so — only the cards update
            if _claim(r["id"]):
                for conn in _ap._viewers(r):
                    try:
                        await conn.send({"type": "approval_update", "conversation_id": r.get("conversation_id"),
                                         "approval": _ap.card(r, getattr(conn, "p", None), car=_ap.conn_is_car(conn))})
                    except Exception:  # noqa: BLE001
                        continue
            continue
        await _ap._outcome(r, f"Scaduta: {_ap._text(r)}",
                       "Nessuna risposta in tempo: non è stato eseguito nulla.", push=False)
        n += 1
    return n


async def recover(now: Optional[float] = None) -> int:
    """At startup (B6): a request still `approved` was being executed, or was
    about to be, when the process stopped. Whether the action ran is unknown,
    so it is NOT run again (at most once, like the scheduled runs §20): it
    becomes `failed` and the outcome reaches the owner and the chat as for any
    other failure. Older than SETTLE_WINDOW_S: only recorded."""
    now = time.time() if now is None else now
    text = ("Interrotta da un riavvio del server: esito sconosciuto, non è stata rieseguita. "
            "Controlla lo stato e, se serve, chiedila di nuovo.")
    n = 0
    for r in _ap._rows("SELECT * FROM approvals WHERE status='approved'"):
        if _ap._write("UPDATE approvals SET status='failed', finished=?, rc=?, result=?, summary=? "
                  "WHERE id=? AND status='approved'", (now, -1, text, _ap.summarize(text), r["id"])) != 1:
            continue
        n += 1
        log.warning("APPROVAZIONE %s interrotta da un riavvio: segnata come fallita", r["id"])
        r = _ap.get(r["id"]) or r
        if now - float(r.get("decided_at") or r.get("created") or 0) > SETTLE_WINDOW_S:
            _claim(r["id"])
            continue
        try:
            await _ap._outcome(r, f"Non riuscito: {_ap._text(r)}", text)
        except Exception:  # noqa: BLE001 - recorded anyway
            log.exception("APPROVAZIONE %s: esito dopo il riavvio non consegnato", r["id"])
    return n


_SWEEPER: Optional[asyncio.Task] = None
SWEEP_S = 5.0


async def _sweeper() -> None:
    while True:
        await asyncio.sleep(SWEEP_S)
        workers.beat("approvals")
        try:
            await sweep()
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("approvals: sweep failed")


def start_sweeper() -> None:
    """Started in the lifespan (`APPROVALS_SWEEP=0` turns it off, tests drive `sweep`)."""
    global _SWEEPER
    if os.getenv("APPROVALS_SWEEP", "1") in ("0", "false", "no"):
        return
    if _SWEEPER is not None and not _SWEEPER.done():
        return
    try:
        _SWEEPER = workers.supervise("approvals", _sweeper, stale_after=120, critical=True)
    except RuntimeError:
        return


async def stop_sweeper() -> None:
    global _SWEEPER
    if _SWEEPER is not None:
        _SWEEPER.cancel()
        try:
            await _SWEEPER
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _SWEEPER = None
