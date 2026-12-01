# SPDX-License-Identifier: AGPL-3.0-only
"""Turn continuations and failure paths: resuming a turn suspended on device actions,
the guarded runner and the interrupted/failed turn notes."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, List, Optional

from .. import reply_quote, lifecycle, toollog
from ..history import service as history
from ..errors import ApiError
from .. import suspended, untrusted
from ..turns import BACKGROUND_CLIENTS

from .context import DEVICE_RESULT_CHARS, _compact_turn, _user_content
from .loop import _run
from .state import DeltaCb, Session, StatusCb, TurnResult, TurnState, log
from .tooling import _phone_location_outcome, _settle_device, _timer_outcome


async def resume_turn(sess: Session, action_id: str, ok: bool, result: Any = None,
                      error: Optional[str] = None, on_delta: DeltaCb = None,
                      on_status: StatusCb = None) -> TurnResult:
    st = sess.pending
    if st is None or action_id not in st.awaiting:
        raise ApiError(409, "action.unexpected", "no pending device action with this id")
    st.results[action_id] = {"ok": bool(ok), "result": result, "error": error,
                             "ms": round((time.perf_counter() - st.paused_at) * 1000)}
    missing = [i for i in st.awaiting if i not in st.results]
    if missing:
        suspended.update_results(st)           # SPEC §219: the answers so far survive a restart
        return TurnResult(sess.id, "", [], st.timings, awaiting=missing)
    for cid in st.awaiting:
        res = st.results[cid]
        call = st.awaiting[cid]
        if res["ok"]:
            st.executed[call["name"]] = True
        if call.get("idem_key"):
            _settle_device(call["idem_key"], res)
        if call.get("timer_id"):
            _timer_outcome(st, call, res)
            continue
        if call.get("reruns") is not None:
            await _phone_location_outcome(st, call, res)
            continue
        await st.steps.tool_end(f"s{st.step}-{cid}", call["name"], call.get("args"), res["ok"],
                                res["ms"], toollog.count_results(res["result"]) if res["ok"] else None,
                                res["error"] or "failed")
        st.timings["tools"].append({**toollog.emit(
            st.ctx.turn_id, st.ctx.principal.user_id, call["name"], f"device:{call['name']}",
            call.get("args"), toollog.count_results(res["result"]) if res["ok"] else None,
            res["ms"], res["ok"], res["error"] or "failed"), "device": True})
        # SPEC §39: what the phone returns (notifications, messages, contacts...)
        # is external data, and goes through the same central cap.
        content = (untrusted.wrap_untrusted(f"telefono · {call['name']}",
                                            json.dumps({"ok": True, "result": res["result"]},
                                                       ensure_ascii=False))
                   if res["ok"] else json.dumps({"ok": False, "error": str(res["error"] or "failed")[:500]},
                                                ensure_ascii=False))
        content = untrusted.cap(f"device:{call['name']}", content, DEVICE_RESULT_CHARS)
        st.messages.append({"role": "tool", "tool_call_id": cid, "content": content})
    st.awaiting, st.results = {}, {}
    sess.pending = None
    suspended.discard(suspended.scope_of(st.ctx.principal), st.turn_id,
                      st.binding.conversation_id if st.binding is not None else None)
    # Timings accumulate over the whole turn; the phone round trip (action
    # execution + network) is measured separately, and is the only part of the
    # total that does not depend on the server.
    st.timings["device_roundtrip"] = round((time.perf_counter() - st.paused_at) * 1000)
    st.timings["resumed"] = True
    return await _run_guarded(sess, st, on_delta, on_status)


async def _run_guarded(sess: Session, st: TurnState, on_delta: DeltaCb, on_status: StatusCb) -> TurnResult:
    """SPEC §16.8: an interrupted turn (barge-in, app closed, socket dropped)
    still records the request — the user message plus a short note — so the
    next turn knows it was never executed. The cancel goes back up unchanged.
    Other exceptions (e.g. llm.timeout, llm.unreachable) also record the user
    message so the turn is not lost (2026-10-25, A1)."""
    try:
        return await _run(sess, st, on_delta, on_status)
    except asyncio.CancelledError:
        note_interrupted(st)
        raise
    except Exception as exc:
        note_failed(st, exc)
        raise


# SPEC §217: what the person reads when a deploy cut a chat/API turn
RESTART_NOTE = "Interrotto dal riavvio del server: la richiesta non è stata completata, riprova."


def note_interrupted(st: Optional[TurnState], client: str = "",
                     sess: Optional[Session] = None,
                     binding: Optional["history.Binding"] = None,
                     text: str = "", input_kind: str = "text") -> None:
    """SPEC §16.8.2: record a cancelled turn of a NON-background client
    (barge-in, app closed, explicit cancel) in the history AND in the
    session's own context: the request with the tool results it already got,
    closed by a note — a daily conversation does not inherit earlier turns,
    so without the in-memory copy the next turn of the same session (a
    barge-in repeat) would not know the request was left undone.
    `st` is None when the cancel landed before the turn state existed
    (prefetch, condensation): nothing was executed then, and the note is
    built from the raw request. Background clients (chat, api) intentionally
    discard their cancelled turns (outbox, §16.8.1): no note.
    SPEC §217: while the process is shutting down (`lifecycle.draining`) a
    background client's turn IS recorded, with a restart note: the person sees
    «interrotto dal riavvio, riprova» (interrupted by the restart, retry) instead of silence, and the re-sent
    message finds its user message again (same `turn_id`, no second bubble).
    Idempotent, never raises into the turn."""
    try:
        restart = lifecycle.draining()
        if st is not None:
            if st.recorded or st.binding is None:
                return
            restarted = restart and st.client in BACKGROUND_CLIENTS
            if st.client in BACKGROUND_CLIENTS and not restarted:
                return
            st.recorded = True          # tried: never twice
            done = sorted(st.executed)
            if restarted:
                lifecycle.bump("interrupted_turns")
                note = (f"{RESTART_NOTE} Eseguite prima dell'interruzione: {', '.join(done)}."
                        if done else RESTART_NOTE)
            else:
                note = (f"Turno interrotto: eseguite {', '.join(done)}; la risposta non è arrivata."
                        if done else
                        "Turno interrotto prima di rispondere: la richiesta non è stata eseguita.")
            binding, text, input_kind = st.binding, st.user_compact, st.input_kind
            sess = st.ctx.session
            turn = _close_dangling(_compact_turn(st, note))
            turn_id = st.turn_id if restarted else ""
        else:
            restarted = restart and client in BACKGROUND_CLIENTS
            if (client in BACKGROUND_CLIENTS and not restarted) or binding is None or sess is None:
                return
            if not (text or "").strip():
                return
            if restarted:
                lifecycle.bump("interrupted_turns")
            note = RESTART_NOTE if restarted else \
                "Turno interrotto prima di rispondere: la richiesta non è stata eseguita."
            turn_id = ""
            turn = [{"role": "user", "content": _user_content(text, None)},
                    {"role": "assistant", "content": note}]
        rec = history.record_interrupted(binding, sess, reply_quote.stored_text(text, st.reply_ext if st else None),
                                         input_kind, note, turn_id=turn_id,
                                         attachments=(st.attachments_meta if st is not None and turn_id else None),
                                         reply_to=(reply_quote.snapshot(st.reply_quote) or reply_quote.snapshot(st.reply_ext)) if st else None)
        if rec:
            # stored ids (SPEC §34): where a later condensation's summary ends
            turn[0]["_mid"], turn[-1]["_mid"] = rec["user_id"], rec["note_id"]
        sess.history += turn
    except Exception:  # noqa: BLE001
        log.exception("turno %s: nota di interruzione fallita", getattr(st, "turn_id", ""))


def note_failed(st: TurnState, exc: Exception) -> None:
    """2026-10-25 (A1): an LLM error or other exception during a turn records
    the user message (with turn_id) in the history, plus a note with the error.
    Unlike note_interrupted, this records for ALL clients (chat, api, etc.),
    because the user's message must never be lost. Idempotent, never raises."""
    try:
        if st.recorded or st.binding is None:
            return
        st.recorded = True
        if isinstance(exc, ApiError):
            error_code = exc.code
            if error_code in ("llm.model_unavailable", "models.no_private_endpoint"):
                note_text = exc.message                      # already short, localized, no provider text
            elif error_code in ("llm.timeout", "llm.busy", "llm.busy_offer", "llm.unreachable"):
                note_text = "Il modello è occupato e non ha risposto in tempo: la richiesta non è stata eseguita. Riprova tra poco."
            else:
                note_text = "Errore durante la risposta: la richiesta non è stata completata. Riprova."
        else:
            note_text = "Errore durante la risposta: la richiesta non è stata completata. Riprova."
        done = sorted(st.executed)
        if done:
            note_text = f"Turno fallito: eseguite {', '.join(done)}; {note_text}"
        binding, text, input_kind = st.binding, st.user_compact, st.input_kind
        sess = st.ctx.session
        turn = _close_dangling(_compact_turn(st, note_text))
        error_str = f"{getattr(exc, 'code', '')}: {str(exc)[:100]}" if isinstance(exc, ApiError) else str(type(exc).__name__)
        rec = history.record_interrupted(binding, sess, reply_quote.stored_text(text, st.reply_ext), input_kind,
                                        note_text, attachments=st.attachments_meta, turn_id=st.turn_id,
                                        error=error_str,
                                        reply_to=reply_quote.snapshot(st.reply_quote) or reply_quote.snapshot(st.reply_ext))
        if rec:
            turn[0]["_mid"], turn[-1]["_mid"] = rec["user_id"], rec["note_id"]
        sess.history += turn
    except Exception:  # noqa: BLE001
        log.exception("turno %s: nota di errore fallita", st.turn_id)


def _close_dangling(turn: List[dict]) -> List[dict]:
    """SPEC §16.8.2: an interrupted turn may hold tool calls whose result
    never arrived (the phone action was still pending). The provider wants a
    tool message for every tool_call, so each unanswered call is closed with
    an explicit «not executed» result — the next turn sees the call and its
    fate, not a broken sequence."""
    out: List[dict] = []
    for i, m in enumerate(turn):
        out.append(m)
        if m.get("role") == "assistant" and m.get("tool_calls"):
            answered = set()
            j = i + 1
            while j < len(turn) and turn[j].get("role") == "tool":
                answered.add(str(turn[j].get("tool_call_id")))
                j += 1
            for tc in m["tool_calls"]:
                if str(tc.get("id")) not in answered:
                    out.append({"role": "tool", "tool_call_id": tc.get("id"),
                                "content": "Not run: the turn was interrupted."})
    return out
