# SPDX-License-Identifier: AGPL-3.0-only
"""Session store: registry, persistence, the event log, activity and LLM-activity feed."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional

import httpx

from . import modes
from .config import Settings, settings
from .policy import Policy
from .workspace import Workspace
from .session_common import (
    ACTIVE,
    _clip,
    log,
)
from .session_model import (
    ACTIVE_STATES,
    ACTIVITY_SEQ_GAP,
    LLM_KEYS,
    STICKY_PHASES,
    Session,
    Slot,
    activity_public,
)


class StoreMixin:
    """Session store: registry, persistence, the event log, activity and LLM-activity feed."""

    def __init__(self, s: Optional[Settings] = None, engine_factory: Optional[Callable] = None,
                 policy: Optional[Policy] = None):
        self.s = s or settings()
        self.sessions: Dict[str, Session] = {}
        self.slot = Slot(1)
        self.policy = policy or Policy.load()
        # (session, run_no, model) -> started engine object; tests inject a fake
        self.engine_factory = engine_factory or self._docker_engine
        # (session, openspec args) -> {rc, out, err}: the OpenSpec CLI in a
        # network-less sandbox on the workspace; tests inject a fake
        self.openspec_exec: Callable[[Session, List[str]], Awaitable[Dict[str, Any]]] = self._docker_openspec
        self.maint: Dict[str, Any] = {"last_gc": None, "last_gc_result": None, "last_reconcile": None,
                                      "orphans_killed": 0, "last_forks": None, "last_forks_result": None}
        self.selftest_running = False
        # session -> async iterator of the egress proxy's LLM activity snapshots
        # (SPEC §90); None = no follower. Tests inject a fake feed.
        self.llm_feed: Optional[Callable[[Session], AsyncIterator[Dict[str, Any]]]] = self._egress_feed

    def _register(self, sess: Session) -> None:
        self._refresh_host(sess)
        sess.full_access = bool(self.s.full_access)
        sess.cond = sess.cond or asyncio.Condition()
        self._reset_prompt_limits(sess)
        self.sessions[sess.id] = sess

    # ── storage ─────────────────────────────────────────────────────────────
    def _dir(self, sid: str) -> str:
        if sid in self.__dict__.get("_kid_st", ({}, {}, set(), {}))[2]:
            # a board child (SPEC §779, F3): its agent dir and log live apart, are never loaded as a session, and are
            # removed when the child ends
            return os.path.join(self.s.state_dir, "children", sid)
        return os.path.join(self.s.state_dir, "sessions", sid)

    def save(self, sess: Session) -> None:
        sess.updated = time.time()
        d = {k: getattr(sess, k) for k in Session.PERSIST}
        d["ws"] = sess.ws.to_dict()
        os.makedirs(self._dir(sess.id), exist_ok=True)
        tmp = os.path.join(self._dir(sess.id), "session.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, os.path.join(self._dir(sess.id), "session.json"))

    def load_all(self) -> int:
        base = os.path.join(self.s.state_dir, "sessions")
        n = 0
        for sid in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            try:
                with open(os.path.join(base, sid, "session.json"), encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                continue
            ws = Workspace.from_dict(d.pop("ws"))
            if d.get("code_mode") not in modes.CODE_MODES:
                # a session saved before #42: (session_mode, permission_mode) → one mode
                d["code_mode"], d["session_mode"] = modes.migrate(d.get("session_mode"), d.get("permission_mode"))
            sess = Session(ws=ws, **{k: d[k] for k in Session.PERSIST if k in d})
            try:
                with open(os.path.join(base, sid, "events.jsonl"), encoding="utf-8") as f:
                    sess.events = [json.loads(x) for x in f if x.strip()]
                # + a gap: the ephemeral `activity` events (SPEC §90) took seqs that are
                # not in the file, and a client that saw them drops any seq ≤ its last.
                # They come ≤ ~1/s and a silent prompt stalls after CODE_STALL_S.
                sess.seq = sess.events[-1]["seq"] + ACTIVITY_SEQ_GAP if sess.events else 0
            except (OSError, ValueError):
                pass
            self._register(sess)
            self.board_recover(sess)                      # SPEC §779.3 rule 6: a board never resumes by itself
            if sess.status in ACTIVE:
                # the runner died mid-run: the engine session survives in the agent
                # dir, so the client can resume it (POST …/message or …/resume)
                sess.status = "idle"
                sess.last_outcome = "interrupted"
                sess.error_code = "runner.restart"
                sess.error = "interrupted by a restart of the code runner"
                self.save(sess)
                self._append(sess, {"type": "done", "status": "interrupted", "text": "", "files": [],
                                    "usage": sess.usage, "error_code": "runner.restart",
                                    "error": sess.error})
                self._append(sess, {"type": "status", "status": "idle"})
            if (sess.status not in ("finished", "discarded") and not sess.ws.extra.get("parked")
                    and not os.path.isdir(sess.ws.path)):
                sess.error_code = "workspace.missing"
                sess.error = "the session folder no longer exists"
                sess.last_outcome = sess.last_outcome or "error"
            n += 1
        return n

    def _append(self, sess: Session, ev: Dict[str, Any]) -> Dict[str, Any]:
        sess.seq += 1
        ev = {"seq": sess.seq, "ts": round(time.time(), 3), **ev}
        if getattr(sess, "board", None):             # (test doubles may lack it)
            self._board_track(sess, ev)                  # tags the running card's log events (SPEC §779)
        elif (getattr(sess, "meta", None) or {}).get("child_of"):
            self._kid_track(sess, ev)                    # a board child's steps and files, on its card (F3)
        sess.events.append(ev)
        try:
            os.makedirs(self._dir(sess.id), exist_ok=True)
            with open(os.path.join(self._dir(sess.id), "events.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError:
            log.exception("event log not written for %s", sess.id)
        return ev

    async def emit(self, sess: Session, ev: Dict[str, Any]) -> None:
        self._append(sess, ev)
        if sess.cond is not None:
            async with sess.cond:
                sess.cond.notify_all()

    async def set_status(self, sess: Session, status: str, **extra: Any) -> None:
        sess.status = status
        self.save(sess)
        await self.emit(sess, {"type": "status", "status": status, **extra})

    # ── live activity (SPEC §90) ────────────────────────────────────────────
    async def set_activity(self, sess: Session, phase: str, since: Optional[float] = None,
                           **detail: Any) -> None:
        """What the agent does now. An `activity` event is EPHEMERAL: it is not
        written to events.jsonl and replaces the previous one in memory, so a
        long session does not pile them up; a client that attaches later gets
        the current one (and `activity` in the session)."""
        prev = getattr(sess, "activity", None) or {}     # test doubles may lack it
        same = prev.get("phase") == phase
        a: Dict[str, Any] = {"phase": phase,
                             "since": since if since is not None else (prev.get("since") if same else time.time())}
        a.update({k: v for k, v in detail.items() if v is not None})
        if "llm" not in a and prev.get("llm") and phase != "idle":
            a["llm"] = prev["llm"]
        sess.activity = a
        await self._emit_activity(sess)

    async def _emit_activity(self, sess: Session) -> None:
        sess.seq = getattr(sess, "seq", 0) + 1
        ev = {"seq": sess.seq, "ts": round(time.time(), 3), "type": "activity",
              **(activity_public(sess.activity) or {})}
        if not isinstance(getattr(sess, "events", None), list):
            return
        evs = sess.events
        for i in range(len(evs) - 1, max(-1, len(evs) - 64), -1):
            if evs[i].get("type") == "activity":
                del evs[i]
                break
        evs.append(ev)
        if getattr(sess, "cond", None) is not None:
            async with sess.cond:
                sess.cond.notify_all()

    def _ahead(self, sess: Session) -> List[Dict[str, Any]]:
        """Who holds or waits for the GPU slot before this session. Another
        person's session is only «another session»: no title (multi-user)."""
        order = list(self.slot.active) + list(self.slot.waiting)
        out: List[Dict[str, Any]] = []
        for sid in order:
            if sid == sess.id:
                break
            other = self.sessions.get(sid)
            own = other is not None and other.owner == sess.owner
            row: Dict[str, Any] = {"kind": "code", "own": own,
                                   "state": "running" if sid in self.slot.active else "queued"}
            if own and other is not None:
                row["title"] = _clip(other.title or other.task, 60)
            out.append(row)
        return out[:5]

    def _follow_llm(self, sess: Session) -> None:
        if self.llm_feed is None or (self.llm_feed == self._egress_feed and not sess.egress_tok):
            return
        self._unfollow_llm(sess)
        sess.llm_follow = asyncio.get_running_loop().create_task(self._llm_loop(sess))

    def _unfollow_llm(self, sess: Session) -> None:
        t_ = sess.llm_follow
        sess.llm_follow = None
        if t_ is not None and not t_.done():
            t_.cancel()

    async def _llm_loop(self, sess: Session) -> None:
        try:
            async for snap in self.llm_feed(sess):     # type: ignore[misc]
                await self._on_llm(sess, snap)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the activity line is never worth a failed run
            log.debug("session %s: activity follower stopped", sess.id, exc_info=True)

    async def _egress_feed(self, sess: Session) -> AsyncIterator[Dict[str, Any]]:
        """Long poll of the egress proxy (`GET /activity/{sid}`): one request
        open at a time, answered when something changed (at most ~1/s while
        tokens flow) or every 25 s."""
        base = self.s.egress_url[:-3] if self.s.egress_url.endswith("/v1") else self.s.egress_url
        v = 0
        async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=5)) as c:
            while True:
                try:
                    r = await c.get(f"{base}/activity/{sess.id}", params={"after": v, "wait": 25},
                                    headers={"Authorization": f"Bearer {sess.egress_tok}"})
                    snap = r.json() if r.status_code == 200 else None
                except (httpx.HTTPError, ValueError):
                    snap = None
                if not isinstance(snap, dict):
                    await asyncio.sleep(5)      # an older egress without /activity: try again slowly
                    continue
                nv = int(snap.get("v") or 0)
                if nv < v:
                    v = 0                       # the egress restarted: its versions start again
                if nv > v:
                    v = nv
                    yield snap

    async def _on_llm(self, sess: Session, snap: Dict[str, Any]) -> None:
        """An egress snapshot: the model phase, unless the runner knows better
        (a tool runs, an approval waits, the context is being condensed…)."""
        phase = snap.get("phase")
        if not phase or sess.status not in ACTIVE_STATES:
            return
        llm = {k: snap[k] for k in LLM_KEYS if snap.get(k) is not None}
        cur = sess.activity.get("phase")
        if cur in STICKY_PHASES or (cur == "retrying" and phase in ("done", "error")):
            sess.activity = {**sess.activity, "llm": llm}
            await self._emit_activity(sess)
            return
        # don't report "model_error" if the error is from a user-initiated abort
        if phase == "error" and sess.abort_requested:
            return
        mapped = {"done": "processing", "error": "model_error"}.get(phase, phase)
        since = None
        if mapped != cur and snap.get("elapsed_ms") is not None:
            since = time.time() - float(snap["elapsed_ms"]) / 1000
        await self.set_activity(sess, mapped, since=since, llm=llm)

    def get(self, sid: str) -> Session:
        sess = self.sessions.get(sid)
        if sess is None:
            raise KeyError(sid)
        return sess

    async def wait_events(self, sess: Session, after: int, timeout: float = 15.0) -> List[Dict[str, Any]]:
        """The events after `after`, waiting up to `timeout` for one. It waits
        for an EVENT, not for `seq`: after a restart `seq` jumps ACTIVITY_SEQ_GAP
        past the log, so a client that saw seq N (last logged < N < seq) has
        nothing to read while `seq > after` already holds. Returning at once
        there made the SSE loop spin without ever yielding to the event loop:
        the whole runner froze and every Code screen stayed on its spinner."""
        out = self._after(sess, after)
        if out or timeout <= 0:
            return out
        if sess.cond is None:
            sess.cond = asyncio.Condition()
        seen = sess.seq
        async with sess.cond:
            try:
                await asyncio.wait_for(sess.cond.wait_for(lambda: sess.seq > seen), timeout)
            except asyncio.TimeoutError:
                return []
        return self._after(sess, after)

    def _after(self, sess: Session, after: int) -> List[Dict[str, Any]]:
        return [self._fresh(sess, e) for e in sess.events if e["seq"] > after]

    @staticmethod
    def _fresh(sess: Session, ev: Dict[str, Any]) -> Dict[str, Any]:
        """The (only) activity event with its `elapsed_ms` as of now: a client
        that attaches late must not count the phase from when it was emitted."""
        if ev.get("type") != "activity" or not sess.activity.get("since"):
            return ev
        return {**ev, "elapsed_ms": max(0, round((time.time() - float(sess.activity["since"])) * 1000))}
