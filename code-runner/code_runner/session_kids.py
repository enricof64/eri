# SPDX-License-Identifier: AGPL-3.0-only
"""The board's children (SPEC §779, phase F3): headless sub-agents of a board card, behind `CODE_SUBAGENTS`.

A child is a small, transient `Session` of its own (own id, own agent dir, own engine process, own context) that runs
UNDER the slot its parent already holds: it never goes through `_run`. It receives one text, `board.clean_packet`
(the card and the results of its dependencies, nothing else), and returns one text, which becomes the card's result.

Two uses, both off by default:
  - parallel sub-agents: a `parallel_ok` card (read-only analysis) runs beside the writing card, up to the
    `subagents {on, cap}` cap (default 2, at most 4). Writing cards stay one at a time in the main session.
  - the clean packet of a PRIVATE session: a card may go to a cloud model only as a child with NO tool at all, which
    gets the packet the person previewed and confirmed (pinned by its hash), never the session's history or files.

Isolation, each one a test: the engine's argv and files come from `kid_engine_args` / the child's `_docker_engine`
branch (no MCP, no forge, host, board or sub-agent tools, no skills, no context.md, no `GH` identity, no registries,
no advisor); what needs a yes is refused (`_ask_owner`), the child inherits the parent's exfiltration-guard state, its
usage is added to the parent's, a failure blocks that card only.
"""
from __future__ import annotations

import asyncio
import shutil
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from . import board as bd
from . import modes
from .session_common import _clip, log  # noqa: F401
from .session_model import Session

# ── the pure rules ──────────────────────────────────────────────────────────

def kid_cap(board: Dict[str, Any]) -> int:
    """How many children may run at once: the person's cap when the switch is on, else one (a clean card alone)."""
    sub = board.get("subagents") or {}
    return max(1, min(bd.MAX_SUBAGENTS, int(sub.get("cap") or bd.DEFAULT_SUBAGENTS))) if sub.get("on") else 1


def is_kid_card(board: Dict[str, Any], card: Dict[str, Any], kids_on: bool) -> bool:
    """Does this card run as a child? A clean model card always (the packet is the point); a `parallel_ok` card only
    with the person's switch on. Everything else, and every card with the flag off, runs in the main session."""
    if not kids_on or card["source"] in bd.VIEW_SOURCES:
        return False
    ex = card["executor"]
    if ex.get("kind") == "model" and card.get("context") == "clean":
        return True
    return bool(card.get("parallel_ok") and (board.get("subagents") or {}).get("on"))


def kid_kind(card: Dict[str, Any]) -> str:
    """The child's tool set: none for a cloud model (it cannot read the worktree), the four read tools otherwise."""
    return "none" if card["executor"].get("where") == "api" else "readonly"


def kid_engine_args(kind: str) -> Dict[str, Any]:
    """The arguments of `Engine.command` for a child: never the session's tool set (pure, unit-tested)."""
    return {"host_tools": False, "host_request": False, "full_access": False, "skills_dir": "", "skills_always": False,
            "toolchains_note": "", "advisor": False, "board": (), "kid": kind, "context_files": kind != "none"}


def kid_start(board: Dict[str, Any], cid: str, now: float) -> None:
    """Like `board.start` but beside a running card: `running_card` (the one writer) is left alone."""
    c = bd.find(board, cid)
    if board["state"] != "running" or c["column"] != "todo":
        raise bd.BoardError("board.bad_op", "this card cannot start now")
    c.update(column="doing", started_at=now, elapsed_s=0, test={"state": "none", "summary": ""}, steps=[], blocked=None)
    c["attempts"] += 1
    board["rev"] += 1


def kid_done(board: Dict[str, Any], cid: str, summary: str) -> None:
    """The child's answer is the card's result. A read-only child changed nothing: «non verificata», never a check."""
    bd.report_done(board, cid, summary)
    c = bd.find(board, cid)
    c["test"] = {"state": "none", "summary": "sub-agent: not verified"}
    if not board["review_each"]:
        c["column"] = "done"
    board["rev"] += 1
    bd._finish_if_done(board)
    if board["only"] == cid and board["state"] == "running":
        board["only"], board["state"] = None, "paused"


# ── the mixin ───────────────────────────────────────────────────────────────

class KidsMixin:
    """Children of the session board: scheduling, the headless runner, cancel."""

    # runtime only: {sid: {card id: task}}, {(sid, card id): child Session}, child ids, {(sid, card id): reason}
    def _kid_state(self) -> Tuple[Dict[str, Dict[str, asyncio.Task]], Dict[Tuple[str, str], Session], Set[str],
                                  Dict[Tuple[str, str], str]]:
        st = self.__dict__.get("_kid_st")
        if st is None:
            st = self.__dict__["_kid_st"] = ({}, {}, set(), {})
        return st

    def _kids_on(self) -> bool:
        return bool(getattr(self.s, "subagents_enabled", False)) and bool(getattr(self.s, "board_enabled", False))

    def _kids_live(self, sess: Session) -> Dict[str, asyncio.Task]:
        return self._kid_state()[0].setdefault(sess.id, {})

    def _is_kid_card(self, sess: Session, card: Dict[str, Any]) -> bool:
        return is_kid_card(sess.board, card, self._kids_on())

    def _next_main_card(self, sess: Session) -> Optional[str]:
        """`board.next_card`, minus the cards that run as children (identical when the flag is off)."""
        b = sess.board
        if not self._kids_on():
            return bd.next_card(b)
        if b["state"] != "running" or b["running_card"] or any(c["column"] == "verify" for c in b["cards"]):
            return None
        for c in b["cards"]:
            if b["only"] and c["id"] != b["only"]:
                continue
            if c["source"] in bd.VIEW_SOURCES or self._is_kid_card(sess, c):
                continue
            if c["column"] == "todo" and bd._deps_done(b, c):
                return c["id"]
        return None

    # ── scheduling ──────────────────────────────────────────────────────────
    async def _kids_top_up(self, sess: Session) -> None:
        """Start the eligible child cards while there is room under the cap. No await between the checks and the
        start of each card, so two callers (the driver, a child that just ended) never start the same one."""
        if not self._kids_on() or not sess.board:
            return
        b = sess.board
        if b["state"] != "running" or b["pause_now"] or any(c["column"] == "verify" for c in b["cards"]):
            return
        live = self._kids_live(sess)
        cap = kid_cap(b)
        started: List[str] = []
        for c in b["cards"]:
            if len(live) >= cap:
                break
            if b["only"] and c["id"] != b["only"]:
                continue
            if (c["column"] != "todo" or c["id"] in live or not self._is_kid_card(sess, c)
                    or not bd._deps_done(b, c)):
                continue
            if modes.perm_of(sess) in modes.AUTO_PERMS and self._auto_cap(sess):
                break                                      # the session's own Auto caps are spent: nothing new starts
            kid_start(b, c["id"], time.time())
            live[c["id"]] = asyncio.get_running_loop().create_task(self._kid_task(sess, c["id"]))
            started.append(c["id"])
        if started:
            await self._board_emit(sess, started)

    async def _kids_wait(self, sess: Session) -> bool:
        """The driver has no main card to take: wait for a child to end. False = no child is running."""
        live = list(self._kids_live(sess).values())
        if not live:
            return False
        await asyncio.wait(live, return_when=asyncio.FIRST_COMPLETED)
        return True

    async def _kids_finish(self, sess: Session, cancel: bool) -> None:
        """The driver is leaving: no child outlives it."""
        live = self._kids_live(sess)
        if cancel:
            for cid in list(live):
                await self._kid_cancel(sess, cid, "pause" if sess.board and sess.board.get("pause_now") else "abort")
        if live:
            await asyncio.gather(*list(live.values()), return_exceptions=True)

    async def _kid_cancel(self, sess: Session, cid: str, reason: str) -> None:
        """Abort ONE child: its engine gets `abort` (its pump then ends `aborted` and its process is stopped); only if
        the engine is not up yet is the task cancelled."""
        _tasks, children, _ids, reasons = self._kid_state()
        reasons[(sess.id, cid)] = reason
        child = children.get((sess.id, cid))
        if child is not None and child.eng is not None:
            child.abort_requested = True
            try:
                await child.eng.abort()
            except Exception:  # noqa: BLE001
                pass
        else:
            task = self._kids_live(sess).get(cid)
            if task is not None:
                task.cancel()

    # ── one child ───────────────────────────────────────────────────────────
    async def _kid_task(self, sess: Session, cid: str) -> None:
        live = self._kids_live(sess)
        try:
            try:
                outcome, text, why, needed = await self._kid_run(sess, cid)
            except asyncio.CancelledError:
                outcome, text, why, needed = "aborted", "", "", None
            except Exception as e:  # noqa: BLE001 - one child's failure must not reach the others
                log.exception("session %s: child of card %s failed", sess.id, cid)
                outcome, text, why, needed = "error", "", f"{type(e).__name__}: {str(e)[:200]}", None
            await self._kid_end(sess, cid, outcome, text, why, needed)
        except Exception:  # noqa: BLE001
            log.exception("session %s: ending the child of card %s", sess.id, cid)
        finally:
            live.pop(cid, None)
            self._kid_state()[3].pop((sess.id, cid), None)
        try:
            await self._kids_top_up(sess)                  # the room it left goes to the next child card
        except Exception:  # noqa: BLE001
            log.exception("session %s: starting the next child", sess.id)

    def _kid_session(self, sess: Session, card: Dict[str, Any], model: str, kind: str, n: int) -> Session:
        """A child's Session: its own id and agent dir; the parent's exfiltration-guard state (never laxer), no host
        tools, the read-only permission, ONE model (the egress token it gets names only that one)."""
        spec = [dict(m) for m in sess.models if m["id"] == model] or [{"id": model}]
        meta: Dict[str, Any] = {"child_of": sess.id, "card": card["id"], "kid_kind": kind, "host_off": True}
        for k in ("private_read", "net_ok", "space_id"):
            if sess.meta.get(k):
                meta[k] = sess.meta[k]
        child = Session(id=f"{sess.id}-k{n}", owner=sess.owner, task=card["title"], ws=sess.ws, model=model,
                        models=spec, engine=sess.engine, title=_clip(card["title"], 80), code_mode="plan",
                        session_mode="classic", actor=sess.actor, meta=meta)
        child.runs = 1
        self._reset_prompt_limits(child)
        lim = card["limits"]
        child.budget_limits["max_llm_calls"] = min(int(child.budget_limits["max_llm_calls"]), int(lim["max_steps"]))
        child.budget_limits["wall_s"] = min(float(child.budget_limits["wall_s"]), float(lim["wall_s"]))
        return child

    async def _kid_run(self, sess: Session, cid: str) -> Tuple[str, str, str, Optional[Dict[str, str]]]:
        """Run the card as a child. Returns (outcome, result text, why, the request it could not make)."""
        b = sess.board
        card = bd.find(b, cid)
        ex = card["executor"]
        model = ex["model"] if ex.get("kind") == "model" and ex.get("model") else sess.model
        cloud = ex.get("where") == "api"
        packet = bd.clean_packet(b, card)
        if ex.get("packet") and ex["packet"] != bd.packet_hash(packet):
            return "failed", "", "the packet changed after the person confirmed it: delegate the card again", None
        if cloud and sess.meta.get("private_read") and not ex.get("packet"):
            return ("failed", "", "this session read private data: confirm the clean packet of this card first "
                    "(delegate it again with `clean`)", None)
        kind = kid_kind(card)
        tasks, children, ids, _reasons = self._kid_state()
        n = sess.meta["kid_n"] = int(sess.meta.get("kid_n") or 0) + 1
        child = self._kid_session(sess, card, model, kind, n)
        ids.add(child.id)
        children[(sess.id, cid)] = child
        t0 = time.monotonic()
        outcome = "error"
        try:
            try:
                child.eng = await self.engine_factory(child, 1, model)
            except Exception as e:  # noqa: BLE001
                return "error", "", f"the sub-agent did not start: {type(e).__name__}", None
            child.current_model = model
            outcome = await self._phase(child, model, packet, "execute")
            text = str(child.meta.get("run_text") or child.last_text or "").strip()
            return outcome, text, str(child.error or ""), child.meta.get("kid_needed")
        finally:
            eng, child.eng = child.eng, None
            stop = getattr(getattr(eng, "pipe", None), "stop", None)
            if stop is not None:
                try:
                    await stop(self.s)
                except Exception:  # noqa: BLE001
                    log.exception("stopping the child's engine")
            await self._kid_rollup(sess, child, time.monotonic() - t0)
            children.pop((sess.id, cid), None)
            await asyncio.to_thread(shutil.rmtree, self._dir(child.id), True)
            ids.discard(child.id)

    async def _kid_rollup(self, sess: Session, child: Session, wall: float) -> None:
        """What the child spent is the parent's: its calls and tokens, and the Auto caps' wall time."""
        for k, v in child.usage.items():
            sess.usage[k] = int(sess.usage.get(k) or 0) + int(v or 0)
        for m, u in child.usage_by_model.items():
            per = sess.usage_by_model.setdefault(m, {"llm_calls": 0, "input": 0, "output": 0, "cache_read": 0})
            for k, v in u.items():
                per[k] = int(per.get(k) or 0) + int(v or 0)
        if modes.perm_of(sess) in modes.AUTO_PERMS and sess.auto.get("used") is not None:
            used = sess.auto["used"]
            used["llm_calls"] = int(used.get("llm_calls") or 0) + int(child.usage.get("llm_calls") or 0)
            used["wall_s"] = round(float(used.get("wall_s") or 0) + wall, 1)
        await self.emit(sess, {"type": "usage", **sess.usage})

    async def _kid_end(self, sess: Session, cid: str, outcome: str, text: str, why: str,
                       needed: Optional[Dict[str, str]]) -> None:
        """The card's transition. A child's failure blocks ITS card only: the board keeps running."""
        b = sess.board
        card = bd.find(b, cid)
        reason = self._kid_state()[3].get((sess.id, cid))
        if card["column"] != "doing":
            return
        alone = b["only"] == cid          # «run this card»: a failure ends that run (the others do not start behind it)
        if outcome == "aborted":
            if reason == "pause":
                bd.back_to_todo(b, cid)
            else:
                cont = bool(b["stop"] == cid and b["stop_continue"])
                bd.block(b, cid, "stopped", "stopped by the person" if reason == "stop" else "the session was stopped",
                         pause=not cont and reason == "stop")
        elif outcome == "budget" and card["executor"].get("kind") == "model":
            bd.block(b, cid, "budget", "the budget of the key or the session ran out; never retried by itself",
                     pause=alone)
        elif outcome != "ok":
            bd.block(b, cid, "failed", _clip(why or {"budget": "limit: LLM calls", "timeout": "limit: time",
                                                     "stall": "no progress", "loop": "stopped by the loop guard"
                                                     }.get(outcome, outcome), 300), pause=alone)
        elif not text:
            bd.block(b, cid, "approval" if needed else "failed",
                     _clip(f"a sub-agent cannot ask: {needed.get('tool')} {needed.get('args')}" if needed
                           else "no result", 300), pause=alone)
        else:
            kid_done(b, cid, text)
        if b["stop"] == cid:
            b["stop"] = None
        await self._board_emit(sess, [cid])
        await self.emit(sess, {"type": "step", "step": {
            "id": f"card-{card['n']}", "kind": "task", "name": str(card["n"]), "text": _clip(card["title"], 200),
            "status": "ok" if bd.find(b, cid)["column"] in ("verify", "done") else "error"}})

    # ── what the child leaves in the parent's board ─────────────────────────
    def _kid_track(self, child: Session, ev: Dict[str, Any]) -> None:
        """Called by `_append` for a child's events: its last steps and files go to ITS card of the parent's board.
        Never raises."""
        try:
            parent = self.sessions.get(str(child.meta.get("child_of")))
            cid = child.meta.get("card")
            if parent is None or not parent.board or not cid or ev.get("type") not in ("step", "file_changed"):
                return
            if ev["type"] == "step":
                st = ev.get("step") or {}
                if st.get("kind") == "tool" and st.get("status") in ("ok", "error"):
                    bd.add_step(parent.board, cid, f"{st.get('name') or 'tool'} {st.get('text') or ''}".strip())
            elif ev.get("path"):
                bd.add_file(parent.board, cid, str(ev["path"]), str(ev.get("status") or "edit"))
        except Exception:  # noqa: BLE001
            log.exception("child tracking failed")
