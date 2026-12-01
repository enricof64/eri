# SPDX-License-Identifier: AGPL-3.0-only
"""Deep Research shown live in its conversation (SPEC §76.5).

The research still runs as a persistent background task (`bgtasks`, one at a
time, re-queued after a restart, its push at the end). While it runs, it is
ALSO a server-initiated chat turn (`turns.TurnRun`, id `research-<task id>`)
in the conversation that asked for it, so the chat clients show it with the
mechanisms they already have:

- `turn_started` → a client looking at the chat adopts the turn; a client
  that opens the chat later finds it with `GET …/turn` / `attach` (§16.8);
- `step` events (§23): the brief («Cerco: …») as a `text` step, every search
  as a `web_search` step (results = sources kept), every page as a
  `read_url` step (ok = read, error = why not);
- `status`: the phase and the running count («Leggo le fonti · 2 lette»);
- the report as `text_delta` / `text_done`, then `done` with the stored
  message (its `steps` and `sources` are kept in the history);
- the chat's `cancel` («Ferma») stops the research (`cancel_from`).

A new message in the same chat does not stop it: the research detaches from
that connection and lands in the chat, with its push, when it ends.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from . import steps as steps_mod, turns
from .history import service as history

log = logging.getLogger("brain-assist.research")

PREFIX = "research-"
# The conversation's own turn (the one that started the research) is usually
# still writing its acknowledgement: wait for it, at most this long.
WAIT_TURN_S = 120.0
POLL_S = 0.5

PHASES = {"plan": "Pianifico le ricerche…", "write": "Scrivo il rapporto…"}


def is_research(run: Any) -> bool:
    return run is not None and str(getattr(run, "turn_id", "")).startswith(PREFIX)


class Live:
    """The live side of one research task."""

    def __init__(self, tid: str, host: str, person: str, space: Optional[Dict[str, Any]],
                 cid: str, brief: str):
        self.tid, self.cid, self.host, self.brief = tid, cid, host, brief
        self.turn_id = PREFIX + tid
        # user_text "": no user bubble is invented on attach (the request is
        # already in the chat, above the acknowledgement)
        self.run = turns.TurnRun(self.turn_id, host, "chat", "", person=person, space=space)
        self.run.notify_detached = False            # bgtasks sends the push
        self.run.live = self                        # for cancel_from
        self.log = steps_mod.StepLog(self.turn_id, emit=self.run.emit)
        self._round = (1, 1)                         # (round, rounds) of research.run
        self._q = 0
        self._reads: Dict[str, str] = {}
        self._t: Dict[str, float] = {}
        self.cancelled = False

    async def start(self) -> bool:
        """Register the turn once the chat is free. False: it stayed busy (the
        research then runs without the live view, as before)."""
        waited = 0.0
        while turns.running(self.cid) is not None:
            if waited >= WAIT_TURN_S:
                log.info("research %s live=off reason=chat_busy", self.tid)
                return False
            await asyncio.sleep(POLL_S)
            waited += POLL_S
        viewers = turns.viewers(self.host, self.cid)
        if viewers:
            self.run.conn = viewers[0]
        await self.run.emit({"type": "turn_started", "turn_id": self.turn_id,
                             "conversation_id": self.cid})
        await self.log.text("brief", f"Cerco: {self.brief}")
        await self._status(PHASES["plan"])
        log.info("research %s live=on viewers=%d", self.tid, len(viewers))
        return True

    async def _status(self, text: str) -> None:
        await self.run.emit({"type": "status", "turn_id": self.turn_id, "text": text})

    def _where(self) -> str:
        """«Giro 2/3 · » while a multi-round research runs (SPEC §76.6)."""
        return f"Giro {self._round[0]}/{self._round[1]} · " if self._round[1] > 1 else ""

    async def progress(self, ev: Dict[str, Any]) -> None:
        """The sink of `research.run`."""
        phase = ev.get("phase")
        if phase == "round":
            self._round = (int(ev.get("round") or 1), int(ev.get("rounds") or 1))
            await self._status(f"{self._where()}{int(ev.get('read') or 0)} fonti lette")
        elif phase in PHASES:
            await self._status(PHASES[phase] if phase != "write" else
                               f"Scrivo il rapporto ({ev.get('read', 0)} pagine lette)…")
        elif phase == "search" and "found" not in ev:
            self._q += 1
            sid = f"q{self._q}"
            self._t[sid] = time.monotonic()
            await self.log.tool_start(sid, "web_search", {"query": ev.get("query")})
            await self._status(f"{self._where()}Cerco: {ev.get('query')}")
        elif phase == "search":
            sid = f"q{self._q}"
            await self.log.tool_end(sid, "web_search", {"query": ev.get("query")}, True,
                                    self._ms(sid), results=int(ev.get("kept") or 0))
        elif phase == "read":
            url = str(ev.get("url") or "")
            sid = self._reads.setdefault(url, f"r{len(self._reads) + 1}")
            args = {"url": url}
            if ev.get("status") == "running":
                self._t[sid] = time.monotonic()
                await self.log.tool_start(sid, "read_url", args)
                await self._status(f"Leggo {urlsplit(url).hostname or 'la pagina'}…")
            else:
                ok = ev.get("status") == "ok"
                await self.log.tool_end(sid, "read_url", args, ok, self._ms(sid),
                                        error=None if ok else str(ev.get("reason") or "non letta"))
                await self._status(f"{self._where()}Leggo le fonti · {ev.get('read', 0)} "
                                   f"lette su {ev.get('total', 0)}")

    def _ms(self, sid: str) -> Optional[float]:
        t = self._t.pop(sid, None)
        return None if t is None else (time.monotonic() - t) * 1000

    def stored_steps(self) -> List[Dict[str, Any]]:
        # no step stays «running» in the history (a cancel, a timeout)
        return [dict(s, status="error") if s.get("status") == "running" else s
                for s in steps_mod.sanitize(self.log.steps)]

    async def finish(self, text: str, message_id: Optional[str], status: str,
                     sources: Optional[List[dict]] = None, error: Optional[str] = None) -> None:
        """The report (or why there is none) in the stream, then the end of the turn."""
        try:
            if text:
                await self.run.emit({"type": "text_delta", "turn_id": self.turn_id, "delta": text})
                await self.run.emit({"type": "text_done", "turn_id": self.turn_id, "text": text})
            done: Dict[str, Any] = {"type": "done", "turn_id": self.turn_id,
                                    "conversation_id": self.cid, "message_id": message_id,
                                    "expect_followup": False, "timings": {"mode": "deep_research"}}
            if sources:
                done["sources"] = sources
            if self.cancelled:
                done["cancelled"] = True
            await self.run.emit(done)
        finally:
            await turns.finish(self.run, "done" if status == "done" else "error",
                               "cancelled" if self.cancelled else error)


def cancel_from(conn: Any, turn_id: str) -> bool:
    """`cancel` from a chat looking at a live research of the same person:
    stop it. True when something was stopped."""
    p = getattr(conn, "p", None)
    cid = getattr(conn, "conversation_id", None)
    run = turns.running(cid)
    if p is None or not is_research(run) or run.user_id != p.user_id:
        return False
    from . import spaces
    if run.person != spaces.person(p) or (turn_id and turn_id != run.turn_id):
        return False
    task = run.task
    if task is None or task.done():
        return False
    live = getattr(run, "live", None)
    if live is not None:
        live.cancelled = True
    task.cancel()
    log.info("research %s cancelled from the chat", run.turn_id[len(PREFIX):])
    return True


def note_extra(live: Optional[Live]) -> Dict[str, Any]:
    """What the stored message keeps of the live run: its step timeline."""
    if live is None:
        return {}
    st = live.stored_steps()
    return {"steps": st} if st else {}


def conversation_ok(cid: Optional[str], host: str) -> bool:
    return bool(cid) and history.can_note(cid, host)
