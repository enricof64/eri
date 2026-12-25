# SPDX-License-Identifier: MPL-2.0
"""Turns that outlive their WebSocket (SPEC §16.8).

A chat turn (`client` `chat` or `api`) does NOT stop when its connection
closes: the phone went to background, the browser tab was closed, the network
dropped. The turn keeps running on the server, its answer is recorded in the
history as usual, and:

- a client that reconnects sends `attach {conversation_id}` and gets the text
  written so far (`turn_state`), then the rest of the stream as if nothing
  happened;
- if nobody is attached when the turn ends, the user gets a notification
  (category `message`) that opens the conversation — unless a live client of
  the same person is showing that conversation (it gets `turn_state` and
  reloads instead), also after a short grace (`TURN_NOTIFY_GRACE_S`, default
  3 s) for a client that is reconnecting: no push for a chat on screen.

The Assist (side key, voice, car) keeps the old rule: a disconnect is a
barge-in and cancels the turn. An explicit `cancel` always stops a turn.

The registry is in memory (one process); the status of the last turn of each
conversation (`streaming | done | error`) is also written to the history store,
so `GET /v1/history/conversations/{id}/turn` answers after a restart too (a
`streaming` row without a live turn is reported as an interrupted `error`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import weakref
from typing import Any, Awaitable, Callable, Dict, List, Optional

from . import events, notify
from . import voice as _voice
from .history import service as history

log = logging.getLogger("brain-assist.turns")

# Clients whose turns survive a disconnect. `assist` (and the other voice
# surfaces) are NOT here: for them a disconnect is a barge-in.
BACKGROUND_CLIENTS = frozenset({"chat", "api"})
# Turns started by the server, not by the person (autoresume): not a «user turn»
AUTO_TURN_PREFIXES = ("approval-", "job-")
STATUSES = ("streaming", "done", "error")
# Events replayed to a client that attaches mid-turn, besides the text.
_REPLAYED = ("artifact", "device_action")
NOTIFY_BODY_CHARS = 300

_RUNS: Dict[str, "TurnRun"] = {}          # conversation_id -> running turn
# «ERI ha risposto» pushes waiting out the grace (kept: a bare task may be collected)
_PENDING_NOTIFY: "set[asyncio.Task]" = set()
# conversation_id -> callbacks to start once its running turn ends (B5: an
# approval outcome arriving during a turn continues the chat afterwards)
_AFTER: Dict[str, List[Callable[[], Awaitable[Any]]]] = {}
# conversation_id -> timestamp of last user turn (2026-10-25: chain limit)
_USER_AT: Dict[str, float] = {}


class TurnRun:
    """One turn, decoupled from the connection that started it. Every message
    of the turn goes through `emit`: it is remembered (for a later `attach`)
    and forwarded to the attached connection, if any."""

    def __init__(self, turn_id: str, user_id: str, client: str, user_text: str = "",
                 person: str = "", space: Optional[Dict[str, Any]] = None):
        self.turn_id = turn_id
        self.user_id = user_id
        # SPEC §54: in a work space `user_id` is the work scope (shared by every
        # member); `person` is who runs the turn and `space` ({id, name}) goes
        # with its push. Personal: person = user_id, space None.
        self.person = person or user_id
        self.space = space
        self.client = client
        self.user_text = user_text
        self.background = client in BACKGROUND_CLIENTS
        self.conversation_id: Optional[str] = None
        self.conn: Any = None               # attached connection (ws.Conn) or None
        self.text = ""
        self.status_text = ""
        self.events: List[dict] = []
        self.seq = 0                        # SPEC §843.2: grows by one per emitted event
        self.status = "streaming"
        self.started_at = time.time()
        self.task: Any = None
        self.sess: Any = None               # orchestrator.Session of the turn
        self.speaker: Any = None
        # turn suspended on device actions: (sp, on_delta, on_status) for resume
        self.pending: Optional[tuple] = None
        # action_result ids being processed (B9: a duplicate is ignored)
        self.acting: set = set()
        self.acted: set = set()             # ... and already handled
        self.finished = False
        # ended detached -> «ERI ha risposto» push; a follow-up (SPEC §48)
        # sends its own and turns this off
        self.notify_detached = True
        # SPEC §161: the transcript was taken at the user's pause, this many ms
        # before `audio_end` (None = transcribed after `audio_end` as usual)
        self.early_stt_ms: Optional[int] = None
        # SPEC §224: numbers recorded before the model runs (VAD tail, shadow counters)
        self.voice: Dict[str, Any] = {}

    # ── messages ────────────────────────────────────────────────────────────
    async def emit(self, obj: dict) -> None:
        self.seq += 1
        events.stamp(obj, self.seq)         # additive `v` + `seq` (SPEC §843.2); a replay keeps its first seq
        if log.isEnabledFor(logging.DEBUG):
            for problem in events.validate(obj):
                log.debug("event contract: %s", problem)
        _voice.live_on_emit(self, obj)          # SPEC §221: one dict lookup when nobody watches
        t = obj.get("type")
        if t == "text_delta":
            self.text += str(obj.get("delta") or "")
            self.status_text = ""
        elif t == "text_done":
            self.text = str(obj.get("text") or "") or self.text
        elif t == "status":
            self.status_text = str(obj.get("text") or "")
        elif t == "turn_started":
            self._register(str(obj.get("conversation_id") or ""))
        elif t == "step":
            # SPEC §23: replayed on attach, latest version of each step only.
            # An interim `text` step takes the text streamed so far with it.
            step = obj.get("step") or {}
            if step.get("kind") == "text":
                self.text = ""
            sid = step.get("id")
            self.events = [e for e in self.events if not (
                e.get("type") == "step" and sid and (e.get("step") or {}).get("id") == sid)]
            self.events.append(obj)
        elif t in _REPLAYED:
            self.events.append(obj)
        conn = self.conn
        if conn is None:
            return
        try:
            await conn.send(obj)
        except Exception:  # noqa: BLE001 — the socket died under us: carry on detached
            if self.conn is conn:
                self.detach()

    async def send_bytes(self, data: bytes) -> None:
        conn = self.conn
        if conn is None:
            return
        try:
            await conn.send_bytes(data)
        except Exception:  # noqa: BLE001
            if self.conn is conn:
                self.detach()

    # ── attach / detach ─────────────────────────────────────────────────────
    def detach(self) -> None:
        """The connection is gone: no more audio, the rest goes to the buffer."""
        self.conn = None
        if self.speaker is not None:
            self.speaker.cancel()

    def snapshot(self) -> Dict[str, Any]:
        return {"type": "turn_state", "conversation_id": self.conversation_id,
                "status": "streaming", "turn_id": self.turn_id, "text": self.text,
                "status_text": self.status_text, "user_text": self.user_text,
                "started_at": self.started_at, "awaiting_device": self.pending is not None,
                # SPEC §153.2: how long it has run, so a client counts the elapsed
                # time without comparing its clock with the server's
                "age_ms": max(0, round((time.time() - self.started_at) * 1000))}

    def _register(self, cid: str) -> None:
        if not cid or self.conversation_id == cid:
            return
        self.conversation_id = cid
        if not self.background:
            return
        _RUNS[cid] = self
        history.set_turn_status(cid, self.user_id, self.turn_id, "streaming")
        # Track last user turn for chain limit (2026-10-25): skip approval turns
        # (and the continuation after a background job, SPEC §151)
        if not self.turn_id.startswith(AUTO_TURN_PREFIXES):
            _USER_AT[cid] = time.time()


# ── live clients (who is looking at what) ──────────────────────────────────
# Every open WebSocket of the Assist (ws.Conn). An approval asked from a
# conversation is shown in the clients viewing it instead of a push (SPEC
# §26.3). A client declares it stopped looking with `view {visible:false}`.
_CONNS: "weakref.WeakSet" = weakref.WeakSet()


def add_conn(conn: Any) -> None:
    _CONNS.add(conn)


def drop_conn(conn: Any) -> None:
    _CONNS.discard(conn)


def is_live(conn: Any) -> bool:
    return conn in _CONNS and getattr(conn, "viewing", True)


def viewers(user_id: str, conversation_id: Optional[str] = None,
            session_id: Optional[str] = None) -> List[Any]:
    """Open, visible connections of `user_id` showing `conversation_id` (or,
    for a client without a conversation such as the Assist pill, driving the
    session `session_id`)."""
    out = []
    for c in list(_CONNS):
        p = getattr(c, "p", None)
        if p is None or p.user_id != user_id or not getattr(c, "viewing", True):
            continue
        run = getattr(c, "run", None)
        cid = getattr(c, "conversation_id", None) or (run.conversation_id if run is not None else None)
        sess = getattr(c, "sess", None)
        if conversation_id and cid == conversation_id:
            out.append(c)
        elif session_id and sess is not None and sess.id == session_id and \
                (not cid or not conversation_id or cid == conversation_id):
            out.append(c)
    return out


# Live updates of a conversation on screen (SPEC §153.1): sends in flight are
# kept here (a bare task may be collected before it runs).
_ANNOUNCING: "set[asyncio.Task]" = set()


def announce(user_id: str, cid: Optional[str], reason: str, exclude: Any = None,
             **extra: Any) -> int:
    """Tell every live client showing `cid` that the conversation changed
    outside its own stream (SPEC §153.1): a background job's report, the
    «[Lavoro in background finito]» entry, an approval outcome, a turn another
    client streamed. The client reloads the page (or attaches to the running
    turn). Fire-and-forget, never raises; returns how many clients were told.
    `exclude`: the connection that already streams it."""
    if not cid or not user_id:
        return 0
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return 0
    msg = {"type": "conversation_updated", "conversation_id": cid, "reason": reason, **extra}
    conns = [c for c in viewers(user_id, cid) if c is not exclude]

    async def send(c: Any) -> None:
        try:
            await c.send(msg)
        except Exception:  # noqa: BLE001 — a dead socket is just not a viewer
            pass
    for c in conns:
        t = loop.create_task(send(c))
        _ANNOUNCING.add(t)
        t.add_done_callback(_ANNOUNCING.discard)
    return len(conns)


def running(cid: Optional[str]) -> Optional[TurnRun]:
    run = _RUNS.get(cid or "")
    return run if run is not None and not run.finished else None


def last_user_turn(cid: str) -> float:
    """When the last turn NOT started by an approval outcome began in `cid`
    (0 = none since the process started): the chain limit of §26.7."""
    return _USER_AT.get(cid, 0.0)


def reserve(cid: str, run: "TurnRun") -> None:
    """Synchronously register a TurnRun BEFORE starting its task (2026-10-25).

    This makes `running(cid)` non-None at once, so the continuation is not
    attempted concurrently by another path. The run's _register will be called
    again when it emits turn_started, and will be a no-op then."""
    run.conversation_id = cid
    if run.background:
        _RUNS[cid] = run
        history.set_turn_status(cid, run.user_id, run.turn_id, "streaming")


def state(cid: str) -> Dict[str, Any]:
    """`turn_state` of a conversation: the live turn, else the stored status
    of its last turn, else `none`."""
    run = running(cid)
    if run is not None:
        return run.snapshot()
    row = history.turn_status(cid)
    if not row:
        return {"type": "turn_state", "conversation_id": cid, "status": "none"}
    status, error = row["status"], row.get("error")
    if status == "streaming":           # the process restarted mid-turn
        status, error = "error", "interrupted"
    out = {"type": "turn_state", "conversation_id": cid, "status": status,
           "turn_id": row["turn_id"], "started_at": row["started_at"],
           "updated_at": row["updated_at"]}
    if error:
        out["error"] = error
    return out


def seen(cid: Optional[str], turn_id: str, user_id: str) -> Optional[str]:
    """A `text` whose `turn_id` this conversation already has (SPEC §16.8.1:
    the phone re-sends a message it is not sure the server got). "running":
    that turn is still going (the sender attaches to it); "done": it is stored
    (the sender gets `turn_state` and reloads). None: never seen, or it failed
    or was interrupted by a restart, so it may run (again)."""
    if not cid or not turn_id:
        return None
    run = running(cid)
    if run is not None and run.turn_id == turn_id:
        return "running" if run.user_id == user_id else None
    row = history.turn_status(cid)
    if row and row.get("turn_id") == turn_id and row.get("status") == "done" \
            and row.get("user_id") == user_id:
        return "done"
    return None


def drain_seconds() -> float:
    """`TURN_DRAIN_S` (default 20, 0 = off). `lifecycle.drain_budget()` clamps
    it to what the container's stop grace period (45 s) leaves after
    `SHUTDOWN_GRACEFUL_S` (SPEC §217)."""
    try:
        return max(0.0, float(os.getenv("TURN_DRAIN_S", "20")))
    except ValueError:
        return 20.0


def notify_grace_seconds() -> float:
    """`TURN_NOTIFY_GRACE_S` (default 3, 0 = push at once): how long a turn
    that ended detached waits for its client to come back before the push."""
    try:
        return max(0.0, float(os.getenv("TURN_NOTIFY_GRACE_S", "3")))
    except ValueError:
        return 3.0


def watching(run: TurnRun) -> List[Any]:
    """Live connections of the turn's PERSON showing its conversation (in a
    work space another member looking at it does not count)."""
    if not run.conversation_id:
        return []
    from . import spaces
    out = []
    for c in viewers(run.user_id, run.conversation_id):
        p = getattr(c, "p", None)
        try:
            who = spaces.person(p) if p is not None else None
        except Exception:  # noqa: BLE001
            who = None
        if who == run.person:
            out.append(c)
    return out


async def _tell_watchers(run: TurnRun) -> bool:
    """The answer is ready and someone is looking at the conversation: they
    get `turn_state` (the chat reloads it) and there is no push."""
    conns = watching(run)
    if not conns:
        return False
    st = state(run.conversation_id or "")
    for c in conns:
        try:
            await c.send(st)
        except Exception:  # noqa: BLE001 — a dead socket is just not a watcher
            pass
    log.info("turn %s finished detached, conversation on screen in %d client(s): no push",
             run.turn_id, len(conns))
    return True


async def _notify_unless_watched(run: TurnRun, status: str, grace: float) -> None:
    if await _tell_watchers(run):
        return
    if grace > 0:
        await asyncio.sleep(grace)
        if await _tell_watchers(run):
            return
    await _notify(run, status)


async def drain(timeout: float) -> int:
    """At shutdown (a deploy recreates the container): wait up to `timeout`
    seconds for the chat turns still running, detached since uvicorn closed
    their sockets, so their answers are recorded (and notified) instead of
    being cut off. Returns how many were still running when it gave up."""
    tasks = [r.task for r in list(_RUNS.values())
             if not r.finished and r.task is not None and not r.task.done()]
    if not tasks or timeout <= 0:
        return len(tasks)
    log.info("shutdown: waiting up to %.0f s for %d running turn(s)", timeout, len(tasks))
    _done, pending = await asyncio.wait(tasks, timeout=timeout)
    if _PENDING_NOTIFY:
        # pushes still in their grace: send them before the process goes (while
        # shutting down never past what is left of the stop grace, SPEC §217)
        from . import lifecycle
        cap = notify_grace_seconds() + 5
        await asyncio.wait(list(_PENDING_NOTIFY),
                           timeout=min(cap, lifecycle.remaining()) if lifecycle.draining() else cap)
    if pending:
        log.warning("shutdown: %d turn(s) still running after %.0f s: interrupted", len(pending), timeout)
    return len(pending)


async def shutdown(budget: float) -> Dict[str, Any]:
    """The whole shutdown of the live turns (SPEC §217), in the lifespan:

    1. a turn suspended on a phone action can never be answered by this
       process: its request is recorded with a restart note and it ends
       `interrupted` (the phone's late `action_result` gets `action.unexpected`);
    2. the running turns get `budget` seconds (`drain`);
    3. what is still running is cancelled and awaited briefly, so each one
       records its own restart note instead of dying with the interpreter.

    Returns a summary for the shutdown log line and the `last_shutdown` record.
    """
    from . import lifecycle, orchestrator, suspended
    lifecycle.report_drain_start()
    for run in [r for r in list(_RUNS.values()) if not r.finished and r.pending is not None]:
        st = getattr(run.sess, "pending", None)
        run.pending = None
        run.notify_detached = False         # no push from a process that is going away
        if suspended.has((run.user_id, run.person, (run.space or {}).get("id", "")),
                         run.conversation_id or "", run.turn_id):
            # SPEC §219: its row survives the restart; the phone's answer resumes it,
            # and an expired row leaves the note then
            log.info("shutdown: turn %s stays resumable", run.turn_id[:40])
        else:
            orchestrator.note_interrupted(st)
        await finish(run, "error", "interrupted")
    left = await drain(min(budget, lifecycle.remaining()))
    cancelled = 0
    tasks = [r.task for r in list(_RUNS.values())
             if not r.finished and r.task is not None and not r.task.done()]
    for t in tasks:
        t.cancel()
        cancelled += 1
    if tasks:
        # long enough for each to write its note, short enough for the grace
        await asyncio.wait(tasks, timeout=max(1.0, min(5.0, lifecycle.remaining())))
    out = {"budget_s": round(budget, 1), "left_after_drain": left, "cancelled": cancelled,
           **{k: v for k, v in lifecycle.drain_report().items()}}
    log.warning("shutdown: %s", out) if (left or cancelled) else log.info("shutdown: %s", out)
    return out


def owned_by(cid: str, user_id: str, person: Optional[str] = None) -> bool:
    """A turn of `user_id` (and, when given, of that PERSON: in a work space
    every member's principal has the work scope as user_id) is running in `cid`."""
    run = running(cid)
    return (run is not None and run.user_id == user_id
            and (person is None or run.person == person))


async def finish(run: TurnRun, status: str, error: Optional[str] = None) -> None:
    """The turn ended (answer recorded, failed or cancelled)."""
    if run.finished:
        return
    run.finished = True
    run.status = status
    _voice.live_turn_end(run, status, error)
    cid = run.conversation_id
    if not (run.background and cid):
        return
    if _RUNS.get(cid) is run:
        _RUNS.pop(cid, None)
    history.set_turn_status(cid, run.user_id, run.turn_id, status, error)
    # SPEC §153.1: the other clients showing this chat (the phone while the web
    # streamed it, or the reverse) reload it now instead of on the next open
    announce(run.user_id, cid, "turn_done", exclude=run.conn, turn_id=run.turn_id)
    if run.conn is None and error != "cancelled" and run.notify_detached:
        grace = notify_grace_seconds()
        if grace <= 0:
            await _notify_unless_watched(run, status, 0)
        else:
            t = asyncio.get_running_loop().create_task(_notify_unless_watched(run, status, grace))
            _PENDING_NOTIFY.add(t)
            t.add_done_callback(_PENDING_NOTIFY.discard)
    _run_after(cid)


def after_turn(cid: str, cb: Callable[[], Awaitable[Any]]) -> None:
    """Run `cb()` once the turn running in `cid` has finished."""
    _AFTER.setdefault(cid, []).append(cb)


def _run_after(cid: str) -> None:
    cbs = _AFTER.pop(cid, [])
    if not cbs:
        return
    loop = asyncio.get_running_loop()

    async def go() -> None:
        for cb in cbs:
            try:
                await cb()
            except Exception:  # noqa: BLE001 - one callback must not drop the others
                log.exception("conversation %s: queued continuation failed", cid)
    loop.create_task(go())


async def _notify(run: TurnRun, status: str) -> None:
    cid = run.conversation_id or ""
    from .speaker import speaker_name
    name = speaker_name(run.person or run.user_id)
    conv = history.conversation_row(cid) or {}
    title = (conv.get("title") or "").strip() or _clip(run.user_text, 60)
    if status == "done":
        head = f"{name} ha risposto"
        body = _clip(run.text, NOTIFY_BODY_CHARS)
    else:
        head = f"{name} non è riuscito a rispondere"
        body = _clip(run.user_text, NOTIFY_BODY_CHARS)
    payload = {"title": f"{head}: {title}" if title else head, "body": body or head,
               "deep_link": history.deep_link(cid), "turn_id": run.turn_id}
    try:
        # the chat's own app (ERI Chat); Second Brain if it has no registration
        res = await notify.notify(run.person or run.user_id, payload, category="message",
                                  source="chat_turn", app="chat",
                                  **({"space": run.space} if run.space else {}))
        log.info("turn %s finished detached (%s): notified=%s", run.turn_id, status, res.delivered)
    except Exception:  # noqa: BLE001 — a lost notification must not fail anything else
        log.exception("turn %s: notification failed", run.turn_id)


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def reset() -> None:
    """Tests only."""
    _RUNS.clear()
    _AFTER.clear()
    _PENDING_NOTIFY.clear()
    _ANNOUNCING.clear()
    _CONNS.clear()
    _USER_AT.clear()
