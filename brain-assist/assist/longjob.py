"""Long jobs («lavoro lungo», SPEC §109): a big request done step by step, with quality review.

One chat turn has a step budget and no task list, so «esamina tutto in
dettaglio e crea un progetto completo» used to end after a small piece. Here
the model (or the person, with «/lavoro …») writes a plan of 3–15 subtasks
with `piano_lavoro`; the plan is queued as a background task (`bgtasks`,
origin `long_job`, the plan and the per-subtask results in its `meta`) and
starts on its own as soon as the acknowledging turn ends. The user's explicit
requests are extracted from the chat and stored as a ledger; the final synthesis
is reviewed against that ledger and revised if gaps are found (SPEC §111). Then:

- every subtask is ONE detached chat turn in the same conversation
  (`orchestrator.start_turn`, client `chat`, the conversation's agent, every
  tool a normal turn has, the same approvals), with the plan, the condensed
  results so far and its own task. The chat shows it live like any detached
  turn (steps, status, the «Ferma» button); its user-side entry is the
  checklist («✅ 1. … ▶️ 2. … ⬜ 3. …»);
- a failed or timed-out subtask is marked and the job goes on; a subtask cut
  by a new message of the person is tried once more;
- a final synthesis turn writes the deliverable (an artifact when long) and
  what was done / not done; `bgtasks` then sends the push;
- «Ferma» on a subtask (or `POST /v1/app/tasks-bg/{id}/cancel`) stops the
  whole job: no synthesis, a note with the checklist, no push.

The results are saved after every subtask: a job cut by a restart is
re-queued by `bgtasks.recover` and resumes from the first unfinished subtask.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from .errors import ApiError

log = logging.getLogger("brain-assist.longjob")

TOOL = "piano_lavoro"
ORIGIN = "long_job"
PREFIX = "longjob-"
MIN_SUBTASKS = 3
NOTE_KIND = "long_job"
REPORT_KIND = "long_job_report"
# time kept for the synthesis when the budget runs out
SYNTH_RESERVE_S = 300.0
POLL_S = 1.0
BEAT_S = 30.0

CMD = re.compile(r"^\s*/lavoro\b[:\s]*", re.IGNORECASE)
COMMAND_BLOCK = ("[/lavoro command: this is a long job. Call piano_lavoro right away with a plan of "
                 "subtasks; do not do the work in this turn.]")

MARKS = {"done": "✅", "failed": "⚠️", "skipped": "⏭️", "current": "▶️", None: "⬜"}

_CANCELLED: set = set()
_RUNNING: Dict[str, Any] = {}          # task id -> the subtask turn running now


def _num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


def limits() -> Dict[str, float]:
    return {"max_subtasks": int(max(MIN_SUBTASKS, min(30, _num("LONGJOB_MAX_SUBTASKS", 15)))),
            "steps": int(max(2, _num("LONGJOB_STEPS", 20))),
            "budget": max(600.0, _num("LONGJOB_BUDGET_S", 3600)),
            "step_timeout": max(60.0, _num("LONGJOB_STEP_TIMEOUT_S", 900)),
            "result_chars": int(max(200, _num("LONGJOB_RESULT_CHARS", 1500)))}


def command(text: str) -> Tuple[str, bool]:
    """``/lavoro crea il progetto`` -> (``crea il progetto``, True)."""
    m = CMD.match(text or "")
    if not m:
        return text, False
    rest = text[m.end():].strip()
    return (rest or text), True


# ── the plan ────────────────────────────────────────────────────────────────

def clean_plan(raw: Any, max_n: int) -> List[Dict[str, str]]:
    """The model's subtasks, validated. ValueError (in words, for the model)."""
    out: List[Dict[str, str]] = []
    for it in raw if isinstance(raw, list) else []:
        if isinstance(it, str):
            it = {"title": it}
        if not isinstance(it, dict):
            continue
        title = " ".join(str(it.get("title") or "").split())[:160]
        if title:
            out.append({"title": title,
                        "expected": " ".join(str(it.get("expected") or "").split())[:400]})
    if len(out) < MIN_SUBTASKS:
        raise ValueError(f"servono almeno {MIN_SUBTASKS} sotto-compiti (per meno rispondi nel turno)")
    if len(out) > max_n:
        raise ValueError(f"al massimo {max_n} sotto-compiti: accorpa i passi")
    return out


def _results(meta: Dict[str, Any]) -> List[Optional[Dict[str, Any]]]:
    plan = meta.get("plan") or []
    res = list(meta.get("results") or [])
    return (res + [None] * len(plan))[:len(plan)]


def checklist(plan: List[Dict[str, Any]], results: List[Optional[Dict[str, Any]]],
              current: Optional[int] = None) -> str:
    lines = []
    for i, it in enumerate(plan):
        st = (results[i] or {}).get("status") if i < len(results) else None
        mark = MARKS["current"] if i == current else MARKS.get(st, MARKS[None])
        lines.append(f"{mark} {i + 1}. {it['title']}")
    return "\n".join(lines)


def public_plan(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The plan as the app sees it (`GET /v1/app/tasks-bg/{id}`)."""
    res = _results(meta)
    return [{"title": it["title"], "expected": it.get("expected", ""),
             "status": (res[i] or {}).get("status") or "pending",
             **({"error": res[i]["error"]} if (res[i] or {}).get("error") else {})}
            for i, it in enumerate(meta.get("plan") or [])]


def _condensed(plan: List[Dict[str, Any]], results: List[Optional[Dict[str, Any]]],
               chars: int = 8000) -> str:
    parts = []
    for i, it in enumerate(plan):
        r = results[i] or {}
        if r.get("status") == "done":
            parts.append(f"{i + 1}. {it['title']}:\n{r.get('summary') or ''}")
        elif r.get("status") in ("failed", "skipped"):
            parts.append(f"{i + 1}. {it['title']}: NON FATTO ({r.get('error') or r['status']})")
    text = "\n\n".join(parts)
    return text if len(text) <= chars else "…" + text[-chars:]


def step_prompt(goal: str, plan: List[Dict[str, Any]], results: List[Optional[Dict[str, Any]]],
                i: int, steps: int) -> str:
    it = plan[i]
    return "\n".join([
        f"[Lavoro lungo · passo {i + 1}/{len(plan)}]",
        f"Overall goal: {goal}",
        "Plan:", checklist(plan, results, i),
        "Results of the previous steps (summarized):", _condensed(plan, results) or "none",
        f"Your task NOW, this step only: {it['title']}",
        f"Expected result: {it.get('expected') or 'what the step needs'}",
        f"Use the tools you need (at most {steps} steps). At the end write the result of the "
        "step, complete but concise, in the user's language: it will be passed on to the next steps. "
        "Do not do the other steps and do not call piano_lavoro."])


def synthesis_prompt(goal: str, plan: List[Dict[str, Any]],
                     results: List[Optional[Dict[str, Any]]],
                     ledger: Optional[List[Dict[str, Any]]] = None) -> str:
    parts = [
        "[Lavoro lungo · sintesi finale]",
        f"Goal: {goal}",
        "Outcome of the steps:", checklist(plan, results),
        "Results of the steps:", _condensed(plan, results, 16000) or "none"]
    if ledger:
        parts.append("The user's explicit requests to cover (★ = priority):")
        for item in ledger:
            prefix = "- ★ " if item.get("weight") == "high" else "- "
            parts.append(prefix + item.get("req", ""))
        parts.append("If the result is a document or a plan, put it in a markdown artifact: "
                     "it will be checked again against these requests.")
    parts.extend([
        "Now write the final result for the user, complete, in the user's language. If it is long "
        "(a document, a project, code, more than ~40 lines) put it in an artifact with the artifact "
        "tool and write a short summary here. Close with «Fatto:» and «Non fatto:» (the steps that "
        "failed or were skipped, and why). Do not call piano_lavoro."])
    return "\n".join(parts)


# ── one detached turn ───────────────────────────────────────────────────────

def is_long_job(run: Any) -> bool:
    return run is not None and getattr(run, "long_job", None) is not None


async def _wait_free(cid: str, deadline: float, tid: str = "") -> None:
    from . import turns, workers
    last = 0.0
    while turns.running(cid) is not None and not cancelled(tid):
        if time.time() >= deadline:
            raise asyncio.TimeoutError
        if time.monotonic() - last > BEAT_S:
            workers.beat("bgtasks")
            last = time.monotonic()
        await asyncio.sleep(POLL_S)


async def _turn(tid: str, p: Any, cid: str, host: str, person: str, space: Optional[Dict[str, Any]],
                note_text: str, prompt: str, extra: Dict[str, Any], steps: int, timeout: float,
                channel_extra: Optional[Dict[str, Any]] = None) -> str:
    """One chat turn answering a user-side entry; its text. TimeoutError,
    or CancelledError when the turn was cancelled (by «Ferma» or a new message)."""
    from . import orchestrator, turns, workers
    from .history import service as history
    note = history.append_note(cid, host, note_text, NOTE_KIND, role="user",
                               extra={"event": {"type": "long_job", "task_id": tid, **extra}})
    if note is None:
        raise ApiError(404, "longjob.conversation_gone", "the conversation is gone")
    sess = orchestrator.get_session(p, None)
    sess.conversation_id = cid
    sess.client = "chat"
    turn_id = f"{PREFIX}{tid}-{uuid.uuid4().hex[:6]}"
    run = turns.TurnRun(turn_id, host, "chat", note_text, person=person, space=space)
    run.sess = sess
    run.notify_detached = False               # bgtasks sends the job's push
    run.long_job = tid
    viewers = turns.viewers(host, cid)
    if viewers:
        run.conn = viewers[0]

    async def go():
        async def delta(t: str) -> None:
            await run.emit({"type": "text_delta", "turn_id": turn_id, "delta": t})

        async def stat(t: str) -> None:
            await run.emit({"type": "status", "turn_id": turn_id, "text": t})
        # SPEC §218: a step re-run after a restart finds the keys of its first run
        channel = {"client": "chat", "long_job": tid, "max_steps": steps,
                   "idem_scope": f"job:{tid}:{extra.get('step')}"}
        if channel_extra:
            channel.update(channel_extra)
        res = await orchestrator.start_turn(
            p, sess, prompt, turn_id=turn_id, t0=time.perf_counter(), on_delta=delta,
            on_status=stat, on_event=run.emit, conversation_id=cid, regenerate_of=note,
            client="chat",
            # the person asked for this work: every tool of a normal chat turn
            # (allowed_tools None), with its approvals; only the step budget differs
            channel=channel)
        await run.emit({"type": "text_done", "turn_id": turn_id, "text": res.text})
        await run.emit({"type": "done", "turn_id": turn_id, "conversation_id": res.conversation_id,
                        "message_id": res.message_id, "expect_followup": False,
                        "timings": res.timings})
        return res

    turns.reserve(cid, run)
    run.task = asyncio.create_task(go())
    _RUNNING[tid] = run
    status, err = "done", None
    try:
        end = time.monotonic() + timeout
        while not run.task.done():
            left = end - time.monotonic()
            if left <= 0:
                run.task.cancel()
                await asyncio.wait({run.task}, timeout=5)
                status, err = "error", "timeout"
                raise asyncio.TimeoutError
            await asyncio.wait({run.task}, timeout=min(BEAT_S, left))
            workers.beat("bgtasks")
        if run.task.cancelled():
            status, err = "error", "cancelled"
            raise asyncio.CancelledError
        exc = run.task.exception()
        if exc is not None:
            status, err = "error", type(exc).__name__
            raise exc
        return (run.task.result().text or "").strip()
    except asyncio.CancelledError:
        if not run.task.done():                # the job itself is stopping
            run.task.cancel()
        status, err = "error", "cancelled"
        raise
    finally:
        _RUNNING.pop(tid, None)
        await turns.finish(run, status, err)


# ── the job ─────────────────────────────────────────────────────────────────

def cancelled(tid: str) -> bool:
    return tid in _CANCELLED


def cancel(tid: str) -> bool:
    """Stop a running long job (the subtask turn running now and the rest)."""
    _CANCELLED.add(tid)
    run = _RUNNING.get(tid)
    if run is not None and run.task is not None and not run.task.done():
        run.task.cancel()
    log.info("long job %s cancelled", tid)
    return True


def cancel_from(conn: Any, turn_id: str) -> bool:
    """`cancel` («Ferma») from a chat showing a subtask of a long job of the
    same person: the whole job stops."""
    from . import spaces, turns
    p = getattr(conn, "p", None)
    run = turns.running(getattr(conn, "conversation_id", None))
    if p is None or not is_long_job(run) or run.user_id != p.user_id or run.finished:
        return False
    if run.person != spaces.person(p) or (turn_id and turn_id != run.turn_id):
        return False
    return cancel(run.long_job)


async def run(tid: str, row: Dict[str, Any], p: Any,
              save: Callable[[Dict[str, Any], int], None]) -> Tuple[str, int]:
    """Run (or resume) the long job `tid`; returns (final text, subtasks done).
    `save(meta, done)` persists the progress after every subtask."""
    from . import bgtasks, spaces
    from .history import service as history
    lim = limits()
    meta = bgtasks._meta(row)
    plan = meta.get("plan") or []
    results = _results(meta)
    meta["results"] = results
    meta.setdefault("t0", time.time())
    cid = row.get("conversation_id") or ""
    host = p.user_id
    if not plan or not history.can_note(cid, host):
        raise ApiError(409, "longjob.no_chat", "a long job needs its plan and its chat")
    person = row.get("requested_by") or spaces.person(p)
    space = spaces.notify_space(p) if row.get("space_id") else None
    deadline = float(meta["t0"]) + lim["budget"]
    goal = row["goal"]
    n = len(plan)

    def done_count() -> int:
        return sum(1 for r in results if (r or {}).get("status") == "done")

    from . import quality
    if quality.flags()["loop"] and "ledger" not in meta:
        # SPEC §111: the person's explicit requests, once per job (base model)
        meta["ledger"] = await quality.extract_ledger(meta.get("asks") or [goal])
        save(meta, done_count())

    i = 0
    while i < n:
        r = results[i] or {}
        if r.get("status") in ("done", "failed", "skipped") or cancelled(tid):
            i += 1
            continue
        if time.time() > deadline - SYNTH_RESERVE_S:
            results[i] = {"status": "skipped", "error": "tempo massimo del lavoro esaurito"}
            save(meta, done_count())
            i += 1
            continue
        tries = int(r.get("tries") or 0) + 1
        try:
            await _wait_free(cid, deadline - SYNTH_RESERVE_S, tid)
            if cancelled(tid):
                continue
            note = (f"Lavoro lungo · passo {i + 1}/{n}: {plan[i]['title']}\n\n"
                    f"{checklist(plan, results, i)}")
            text = await _turn(tid, p, cid, host, person, space, note,
                               step_prompt(goal, plan, results, i, lim["steps"]),
                               {"step": i + 1, "steps": n}, lim["steps"],
                               min(lim["step_timeout"], max(60.0, deadline - SYNTH_RESERVE_S - time.time())))
            results[i] = ({"status": "done", "summary": text[:lim["result_chars"]]} if text else
                          {"status": "failed", "error": "nessun risultato"})
        except asyncio.CancelledError:
            if cancelled(tid):
                results[i] = {"status": "failed", "error": "fermato"}
            elif asyncio.current_task() is not None and asyncio.current_task().cancelling():
                raise                               # the worker / the budget stops the job
            else:                                   # cut by a new message: once more
                results[i] = ({"status": None, "tries": tries} if tries < 2 else
                              {"status": "failed", "error": "interrotto"})
                save(meta, done_count())
                continue
        except asyncio.TimeoutError:
            results[i] = {"status": "failed", "error": "tempo scaduto"}
        except ApiError as e:
            if e.code == "longjob.conversation_gone":
                raise
            results[i] = {"status": "failed", "error": e.code}
        except Exception as e:  # noqa: BLE001 - one subtask never kills the job
            log.exception("long job %s: subtask %d failed", tid, i + 1)
            results[i] = {"status": "failed", "error": type(e).__name__}
        save(meta, done_count())
        i += 1

    summary = checklist(plan, results)
    if cancelled(tid):
        text = f"Lavoro fermato su tua richiesta ({done_count()}/{n} passi fatti).\n\n{summary}"
        history.append_note(cid, host, text, REPORT_KIND, {"task_id": tid, "status": "cancelled"})
        return text, done_count()
    text = ""
    try:
        await _wait_free(cid, time.time() + SYNTH_RESERVE_S)
        channel_extra = {"ledger": meta.get("ledger")} if meta.get("ledger") else None
        text = await _turn(tid, p, cid, host, person, space,
                           f"Lavoro lungo · sintesi finale\n\n{summary}",
                           synthesis_prompt(goal, plan, results, meta.get("ledger")),
                           {"step": "synthesis", "steps": n},
                           lim["steps"], SYNTH_RESERVE_S, channel_extra=channel_extra)
    except asyncio.CancelledError:
        if not cancelled(tid):
            raise
    except Exception:  # noqa: BLE001 - the results are still reported
        log.exception("long job %s: synthesis failed", tid)
    if not text:
        # no synthesis: the condensed results, so nothing done is lost
        text = (f"Sintesi finale non riuscita: ecco i risultati dei passi.\n\n{summary}\n\n"
                f"{_condensed(plan, results, 20000)}")
        history.append_note(cid, host, text, REPORT_KIND, {"task_id": tid, "status": "partial"})
    meta["synthesis"] = True
    save(meta, done_count())
    return text, done_count()


def reset() -> None:
    _CANCELLED.clear()
    _RUNNING.clear()
