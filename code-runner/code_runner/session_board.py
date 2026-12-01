# SPDX-License-Identifier: AGPL-3.0-only
"""The session board's driver and API (SPEC §779): one card at a time, only after the person's ▶.

The pure rules are in `board.py`; this mixin holds them to a live session:
  - `board_get` / `board_ops`      the routes (`GET …/board`, `POST …/board/ops`)
  - `_drive_board`                 the run kind `board`: takes the eligible card, feeds it to the engine in the
                                   SAME conversation (shared context), then verifies; nothing starts by itself
  - `_board_tool`                  the model's board_* tools (answered over the forge channel, like pr_status)
  - `board_recover`                after a runner restart: paused, the `doing` card `blocked(interrupted)`
The state is written (saved + emitted) BEFORE it is acted on, so what the board shows is what happened.
Everything is behind `Settings.board_enabled` (off by default); the model-written plan (`board_plan`, the model's
`board_add`) behind a second switch, `board_model_plan`.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Dict, List, Optional

from . import board as bd
from . import modes
from .session_common import _clip, log
from .session_model import Session

TOOL_OPS = ("board_plan", "board_add", "board_done", "board_block", "board_note", "board_status")
TRACKED = ("step", "file_changed", "check", "pr_status")


def new_card_id() -> str:
    return "c_" + uuid.uuid4().hex[:12]


class BoardMixin:
    """The session board: routes, driver, the model's tools."""

    # ── plumbing ────────────────────────────────────────────────────────────
    def _board_on(self) -> bool:
        return bool(getattr(self.s, "board_enabled", False))

    def _board_required(self) -> None:
        if not self._board_on():
            raise bd.BoardError("board.disabled", "the session board is off (CODE_BOARD)")

    def _board_of(self, sess: Session) -> Dict[str, Any]:
        if not sess.board:
            sess.board = bd.new_board(sess.owner)
        return sess.board

    def _board_active(self, sess: Session) -> bool:
        return bool(sess.meta.get("board_driver"))

    async def _board_emit(self, sess: Session, changed: Optional[List[str]] = None, snapshot: bool = False) -> None:
        self.save(sess)
        await self.emit(sess, bd.delta(sess.board, changed, snapshot))

    def _board_track(self, sess: Session, ev: Dict[str, Any]) -> None:
        """Called by `_append`: tag the log events of the running card, and keep its last steps and files.
        Never raises: the event log must not depend on the board."""
        try:
            b = sess.board
            cid = b.get("running_card") if b else None
            if not cid or ev.get("type") not in TRACKED:
                return
            ev["card"] = cid
            if ev["type"] == "step":
                st = ev.get("step") or {}
                if st.get("kind") == "tool" and st.get("status") in ("ok", "error"):
                    bd.add_step(b, cid, f"{st.get('name') or 'tool'} {st.get('text') or ''}".strip())
            elif ev["type"] == "file_changed" and ev.get("path"):
                bd.add_file(b, cid, str(ev["path"]), str(ev.get("status") or "edit"))
        except Exception:  # noqa: BLE001
            log.exception("board tracking failed")

    def board_after_run(self, sess: Session) -> None:
        if sess.board and (sess.board["state"] == "running" or sess.board["running_card"]):
            bd.recover(sess.board)
            self.save(sess)
            self._append(sess, bd.delta(sess.board, snapshot=True))

    def board_recover(self, sess: Session) -> None:
        """Runner restart: a running board comes back paused, its `doing` card interrupted; nothing resumes."""
        if sess.board and bd.recover(sess.board):
            self.save(sess)
            self._append(sess, bd.delta(sess.board, snapshot=True))

    def _board_env(self, sess: Session) -> Dict[str, Any]:
        """What `delegate` checks against: the session's own model list (the egress claims), never a free model name."""
        return {"model": sess.model, "private": bool(sess.meta.get("private_read")), "kids": self._kids_on(),
                "models": {m["id"]: {"cloud": bool(m.get("cloud")), "provider": m.get("provider")} for m in sess.models}}

    # ── routes ──────────────────────────────────────────────────────────────
    def board_get(self, sid: str) -> Dict[str, Any]:
        self._board_required()
        sess = self.get(sid)
        b = self._board_of(sess)
        self._board_project(sess)
        return {**bd.delta(b, snapshot=True), "enabled": True, "model_plan": bool(self.s.board_model_plan),
                "created_by": b["created_by"], "ledger": bd.ledger(b),
                "models": [{"id": m["id"], "cloud": bool(m.get("cloud")), "current": m["id"] == sess.model}
                           for m in sess.models],
                "private": bool(sess.meta.get("private_read")), "delegations": dict(b.get("delegations") or {}),
                "children": self._kids_on()}

    def _board_project(self, sess: Session) -> None:
        """A session with an OpenSpec change shows its `tasks.md` tasks as cards (a read-only view in B1)."""
        tasks = (sess.plan or {}).get("tasks") or []
        if tasks and sess.plan.get("change"):
            cur = sess.plan.get("current")
            view = [{"id": t["id"], "text": t["text"], "done": bool(t.get("done")), "current": t["id"] == cur}
                    for t in tasks]
            bd.from_tasks(self._board_of(sess), view, time.time())

    async def board_ops(self, sid: str, rev: int, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
        self._board_required()
        sess = self.get(sid)
        if sess.status in ("finished", "discarded"):
            raise bd.BoardError("board.closed", "the session is closed")
        b = self._board_of(sess)
        kinds = {o.get("op") for o in ops if isinstance(o, dict)}
        running = sess.task_handle is not None and not sess.task_handle.done()
        if kinds & {"run", "resume"} and running and not self._board_active(sess):
            raise bd.BoardError("board.busy", "the agent is working on a message: wait for it or stop it")
        ids = [new_card_id() for o in ops if isinstance(o, dict) and o.get("op") == "add"]
        changed = bd.apply_ops(b, rev, ops, time.time(), ids, env=self._board_env(sess))
        await self._board_emit(sess, changed)
        if b["state"] == "paused" and b["pause_now"] and (b["running_card"] or self._kids_live(sess)):
            for kid in list(self._kids_live(sess)):
                await self._kid_cancel(sess, kid, "pause")      # every child goes back to todo, its engine stopped
            if b["running_card"]:
                await self.abort(sid)                   # «Pausa subito»: interrupt at the next step boundary
            else:
                b["pause_now"] = False                  # only children were running: nothing else to wait for
        elif b["stop"] and b["stop"] in self._kids_live(sess):
            await self._kid_cancel(sess, b["stop"], "stop")     # «Ferma la scheda» of a child: only that child
        elif b["stop"] and b["running_card"] == b["stop"]:
            await self.abort(sid)                       # «Ferma la scheda»: abort only this card's turn
        elif b["state"] == "running" and not self._board_active(sess):
            sess.abort_requested = False
            sess.task_handle = asyncio.get_running_loop().create_task(self._run(sess, "", "board", None))
        return {"rev": b["rev"], "changed": changed, "state": b["state"]}

    def board_preview(self, sid: str, card_id: str, to: str) -> Dict[str, Any]:
        """§779.6: what would leave the machine if this card went to `to` — the card's prompt and the results of its
        dependencies (each at most 600 chars) — and what the person must confirm first. Nothing is sent."""
        self._board_required()
        sess = self.get(sid)
        b = self._board_of(sess)
        card = bd.find(b, card_id)
        env = self._board_env(sess)
        entry = env["models"].get(to)
        if entry is None or to == sess.model:
            raise bd.BoardError("board.bad_op", "that model is not in this session's list")
        by = {c["id"]: c for c in b["cards"]}
        deps = [{"n": by[d]["n"], "title": by[d]["title"], "result": bd.clip(by[d]["result"], 600)}
                for d in card["deps"] if d in by]
        chars = len(card["prompt"]) + sum(len(d["result"]) + len(d["title"]) for d in deps)
        where = "api" if entry["cloud"] else "server"
        prov = bd.provider_of(to, entry)
        return {"card": card_id, "to": to, "where": where, "provider": prov, "prompt": card["prompt"], "deps": deps,
                "tokens_estimate": chars // 4 + 1, "private": env["private"],
                "needs_preview": where == "api" and not (b.get("delegations") or {}).get(prov),
                "needs_swap": where == "server",
                # F3: the exact text a clean child receives (the same function the child is sent), and whether this
                # private session may send it (only as a clean packet, previewed and confirmed every time)
                "packet": bd.clean_packet(b, card), "clean_available": self._kids_on(),
                "private_needs_clean": bool(env["private"] and where == "api"),
                "note": "the card runs in this session on that model for its turn (shared context); "
                        "the session's history goes with it"}

    # ── the driver ──────────────────────────────────────────────────────────
    async def _drive_board(self, sess: Session, wrap) -> str:
        b = self._board_of(sess)
        sess.meta["board_driver"] = True
        outcome = "ok"
        first = True
        try:
            while True:
                await self._kids_top_up(sess)                       # F3: children first (no-op with the flag off)
                cid = self._next_main_card(sess)
                if cid is None:
                    if await self._kids_wait(sess):                 # a child is still working: its end may free a card
                        continue
                    bd.settle(b)
                    await self._board_emit(sess, snapshot=True)
                    break
                card = bd.find(b, cid)
                if card["executor"].get("where") == "api" and sess.meta.get("private_read"):
                    # the session read private data after the card was delegated: its history never goes to the cloud
                    bd.block(b, cid, "failed", "this session read private data: not sent to a cloud model (board.private)")
                    await self._board_emit(sess, [cid])
                    break
                bd.start(b, cid, time.time())                       # written before it is acted on
                sess.meta["board_report"] = None
                await self._board_emit(sess, [cid])
                await self.emit(sess, {"type": "step", "step": {"id": f"card-{card['n']}", "kind": "task",
                                                                "name": str(card["n"]), "text": _clip(card["title"], 200),
                                                                "status": "running"}})
                lim = card["limits"]
                saved = {k: sess.budget_limits.get(k) for k in ("max_llm_calls", "wall_s")}
                sess.budget_limits["max_llm_calls"] = min(int(sess.budget_limits.get("max_llm_calls") or lim["max_steps"]),
                                                          int(lim["max_steps"]))
                sess.budget_limits["wall_s"] = min(float(sess.budget_limits.get("wall_s") or lim["wall_s"]),
                                                   float(lim["wall_s"]))
                text = modes.prompt("board_card", mode_label=modes.MODE_LABELS.get(sess.session_mode, ""),
                                    n=card["n"], total=len(b["cards"]), ledger=bd.ledger(b), title=card["title"],
                                    prompt=card["prompt"], guidance="")
                ex = card["executor"]
                model = ex["model"] if ex.get("kind") == "model" and ex.get("model") else sess.model
                try:
                    outcome = await self._phase(sess, model, wrap(text) if first else text, "execute")
                    first = False
                    elapsed = sess.elapsed()
                    if outcome == "ok" and sess.meta.get("board_report") is None:
                        outcome = await self._phase(sess, model, modes.prompt(
                            "board_nudge", n=card["n"], title=card["title"]), "execute")
                    card["elapsed_s"] = round(card["elapsed_s"] + elapsed, 1)
                finally:
                    # only the card's two caps go back: a full reset would also drop the run's risky-action
                    # summary and the Auto failure streak (SPEC §25.22), which belong to the whole run
                    for k, v in saved.items():
                        if v is None:
                            sess.budget_limits.pop(k, None)
                        else:
                            sess.budget_limits[k] = v
                by_board = outcome == "aborted" and bool(b["pause_now"] or b["stop"] == cid)
                cont = await self._board_card_end(sess, cid, outcome)
                if by_board:
                    outcome, sess.abort_requested = "ok", False      # the person paused or stopped the card, not the run
                await self._board_emit(sess, [cid])
                await self.emit(sess, {"type": "step", "step": {
                    "id": f"card-{card['n']}", "kind": "task", "name": str(card["n"]), "text": _clip(card["title"], 200),
                    "status": "ok" if bd.find(b, cid)["column"] in ("verify", "done") else "error"}})
                if not cont:
                    break
        finally:
            await self._kids_finish(sess, cancel=bool(sess.abort_requested or b.get("pause_now")))
            sess.meta.pop("board_driver", None)
            sess.meta.pop("board_report", None)
            if b["running_card"]:                                    # the run died under a card: nothing resumes
                bd.recover(b)
            await self._board_emit(sess, snapshot=True)
        return outcome

    async def _board_card_end(self, sess: Session, cid: str, outcome: str) -> bool:
        """What follows one card's turn. True = the driver may take the next card."""
        b = sess.board
        card = bd.find(b, cid)
        if outcome == "aborted":
            if b["pause_now"]:
                bd.back_to_todo(b, cid)                              # «Pausa subito»: back to todo, attempt not counted
                return False
            cont = bool(b["stop"] == cid and b["stop_continue"])
            bd.block(b, cid, "stopped", "stopped by the person", pause=not cont)
            b["stop"] = None
            return cont
        if outcome == "budget" and card["executor"].get("kind") == "model":
            bd.block(b, cid, "budget", "the budget of the key or the session ran out; never retried by itself")
            return False
        if outcome != "ok":
            why = sess.error or {"budget": "limit: LLM calls", "timeout": "limit: time", "stall": "no progress",
                                 "loop": "stopped by the loop guard"}.get(outcome, outcome)
            bd.block(b, cid, "failed", _clip(why, 300))
            return False
        rep = sess.meta.get("board_report")
        if not rep:
            bd.block(b, cid, "failed", "no report")                  # a second miss is a failure (rule 3)
            return False
        if rep["kind"] == "block":
            bd.block(b, cid, "failed", rep["text"])
            return False
        bd.report_done(b, cid, rep["text"])
        await self._board_emit(sess, [cid])
        ok: Optional[bool] = None
        detail = ""
        if card["verify"]["kind"] == "project_check":
            if sess.check:
                res = await self.run_check(sess)
                ok, detail = res.get("ok"), str(res.get("output") or "")
            else:
                ok, detail = None, "no project check is configured"
        bd.verify_result(b, cid, ok, detail if ok is not True else "check passed")
        if bd.find(b, cid)["column"] == "verify":                    # «review each card»: waits for «Approva»
            b["state"] = "paused"
            return False
        return b["state"] == "running" and not b["only"]

    # ── the model's tools (answered over the forge channel) ─────────────────
    async def _board_tool(self, sess: Session, req: Dict[str, Any]) -> Dict[str, Any]:
        def err(msg: str) -> Dict[str, Any]:
            return {"ok": False, "error": msg}
        if not self._board_on():
            return err("the session board is off")
        op = str(req.get("op") or "")
        b = self._board_of(sess)
        cid = b["running_card"]
        if op == "board_status":
            return {"ok": True, "output": bd.ledger(b) or "(the board is empty)"}
        if op in ("board_plan", "board_add"):
            if not self.s.board_model_plan:
                return err("the model-written plan is off: ask the person to add the cards")
            if op == "board_plan":
                cards = [c for c in (req.get("cards") or []) if isinstance(c, dict)][:30]
                if not 3 <= len(cards) <= 30:
                    return err("board_plan needs between 3 and 30 cards")
                if b["cards"]:
                    return err("the board already has cards: use board_add")
                ops = [{"op": "add", "title": c.get("title"), "prompt": c.get("prompt")} for c in cards]
            else:
                ops = [{"op": "add", "title": req.get("title"), "prompt": req.get("prompt"), "after": req.get("after")}]
            try:
                changed = bd.apply_ops(b, b["rev"], ops, time.time(), [new_card_id() for _ in ops],
                                       "agent_plan" if op == "board_plan" else "agent")
            except bd.BoardError as e:
                return err(e.message)
            await self._board_emit(sess, changed)
            # nothing runs: the board stays as it is until the person's ▶ (the confirmation of §779.3 rule 1)
            return {"ok": True, "output": f"{len(changed)} card(s) added; the board waits for the person to start it"}
        if not cid:
            return err("no card is running: the board only works through the person's start")
        if op == "board_done":
            summary = _clip(req.get("summary") or "", bd.MAX_RESULT)
            if not summary:
                return err("board_done needs a summary")
            sess.meta["board_report"] = {"kind": "done", "text": summary}
            return {"ok": True, "output": "Card reported done. Stop now: the runner verifies it and takes the next."}
        if op == "board_block":
            sess.meta["board_report"] = {"kind": "block", "text": _clip(req.get("reason") or "blocked", 300)}
            return {"ok": True, "output": "Card blocked. Stop now."}
        if op == "board_note":
            bd.add_step(b, cid, str(req.get("text") or ""))
            return {"ok": True, "output": "noted"}
        return err(f"unknown board tool {op!r}")
