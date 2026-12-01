# SPDX-License-Identifier: AGPL-3.0-only
"""Context window accounting and compaction."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Dict, Optional

from . import engine as engines
from .session_common import (
    ACTIVE,
    DEFAULT_CONTEXT_WINDOW,
    ModeError,
    PI_RESERVE_TOKENS,
    _clip,
    compact_error_code,
    log,
)
from .session_model import (
    Session,
)


class ContextMixin:
    """Context window accounting and compaction."""

    # ── context window + compaction (the clients' ring) ─────────────────────
    @staticmethod
    def set_context_policy(sess: Session, policy: Optional[Dict[str, Any]]) -> None:
        """SPEC §372: the owner's context settings; none given = the last ones (or the engine's defaults)."""
        pol = engines.clean_policy(policy)
        if pol and pol != sess.meta.get("context_policy"):
            sess.meta["context_policy"] = pol

    @staticmethod
    def _model_entry(sess: Session, model: Optional[str] = None) -> Dict[str, Any]:
        mid = model or sess.current_model or sess.model
        models = engines.apply_policy(sess.models, sess.meta.get("context_policy"))
        return next((m for m in models if m.get("id") == mid), {})

    @staticmethod
    def context_window(sess: Session, model: Optional[str] = None) -> int:
        """The context window the engine was given for `model` (models.json)."""
        from .sessions import Manager  # lazy: sessions imports this module
        m = Manager._model_entry(sess, model)
        return engines.model_window({**m, "context_window": m.get("context_window") or DEFAULT_CONTEXT_WINDOW})

    @staticmethod
    def context_threshold(sess: Session, window: int) -> int:
        """Where the engine compacts by itself: window - reserveTokens (SPEC §372: the owner's share)."""
        from .sessions import Manager  # lazy: sessions imports this module
        return max(0, window - engines.condense_reserve(window, Manager._model_entry(sess).get("condense_at"),
                                                        PI_RESERVE_TOKENS))

    async def _set_context(self, sess: Session, used: int, estimated: bool = False,
                           **extra: Any) -> None:
        window = self.context_window(sess)
        threshold = self.context_threshold(sess, window)
        cu = dict(sess.context_usage)
        cu.update({"used": int(used), "window": window,
                   "percent": round(min(100.0, used * 100.0 / window), 1) if window else None,
                   "threshold": threshold,
                   "threshold_percent": round(threshold * 100.0 / window, 1) if window else None,
                   "estimated": estimated,
                   "compactions": int(cu.get("compactions") or 0)})
        cu.update(extra)
        if cu == sess.context_usage:
            return
        sess.context_usage = cu
        await self.emit(sess, {"type": "context_usage", **cu})

    async def _on_compaction(self, sess: Session, ev: Dict[str, Any]) -> None:
        """The engine condenses its context (automatic near the limit, or the
        owner's «compact now»): a `compaction` step = the transcript divider."""
        reason = str(ev.get("reason") or "threshold")
        if ev["kind"] == "compaction_start":
            await self.set_activity(sess, "compacting", reason=reason)
            sess.compaction_step = f"compaction-{sess.seq + 1}"
            await self.emit(sess, {"type": "engine_status", "text": "compaction_start"})
            await self.emit(sess, {"type": "step", "step": {"id": sess.compaction_step, "kind": "compaction",
                                                            "reason": reason, "status": "running"}})
            return
        sid_ = sess.compaction_step or f"compaction-{sess.seq + 1}"
        sess.compaction_step = None
        if sess.activity.get("phase") == "compacting" and sess.meta.get("phase") != "compact":
            await self.set_activity(sess, "requesting")      # an automatic one: the turn goes on
        step: Dict[str, Any] = {"id": sid_, "kind": "compaction", "reason": reason,
                                "status": "ok" if ev.get("ok") else "error"}
        if ev.get("ok"):
            before, after = ev.get("before"), ev.get("after")
            step.update(before=before, after=after)
            await self.emit(sess, {"type": "step", "step": step})
            n = int(sess.context_usage.get("compactions") or 0) + 1
            await self._set_context(sess, int(after or 0), estimated=True, compactions=n,
                                    last_compaction={"reason": reason, "before": before, "after": after,
                                                     "ts": round(time.time(), 3)})
            return
        err = str(ev.get("error") or ("aborted" if ev.get("aborted") else "compaction failed"))
        sess.meta["run_compaction_error"] = _clip(err, 300)
        step["error"] = _clip(err, 200)
        step["error_code"] = compact_error_code(err, bool(ev.get("aborted")))
        await self.emit(sess, {"type": "step", "step": step})

    async def compact(self, sid: str) -> Dict[str, Any]:
        """«Compatta ora»: condense the engine's context between runs (Pi's
        `compact` aborts a running turn, so a busy session refuses)."""
        sess = self.get(sid)
        if sess.status in ("finished", "discarded"):
            raise ModeError("session.closed", "the session is closed", 409)
        if sess.status in ACTIVE or (sess.task_handle is not None and not sess.task_handle.done()):
            raise ModeError("session.busy", "the session is working: compact it when it is idle", 409)
        if not sess.runs:
            raise ModeError("compact.empty", "nothing to compact yet", 409)
        sess.abort_requested = False
        sess.task_handle = asyncio.get_running_loop().create_task(self._compact_run(sess))
        return {"started": True}

    async def _compact_run(self, sess: Session) -> None:
        prev_error = (sess.error, sess.error_code)
        try:
            async def waiting(pos: int) -> None:
                q = {"position": pos, "length": self.slot.length()}
                if sess.status == "queued" and sess.queue == q:
                    return
                sess.queue = q
                await self.set_status(sess, "queued", **q)
                await self.set_activity(sess, "queued", **q, ahead=self._ahead(sess))

            await self.slot.acquire(sess.id, waiting)
            sess.queue = None
            try:
                await self._prepare_start(sess)
                sess.meta["phase"] = "compact"
                await self.set_status(sess, "running")
                sess.runs += 1                 # a fresh container name; the engine session resumes
                model = sess.current_model or sess.model
                await self.set_activity(sess, "starting")
                try:
                    sess.eng = await self.engine_factory(sess, sess.runs, model)
                except Exception:
                    sess.error_code = sess.error_code or "sandbox.start"
                    raise
                sess.current_model = model
                self._follow_llm(sess)
                try:
                    await sess.eng.compact()
                    await self.set_activity(sess, "compacting", reason="manual")
                    await self._pump_compact(sess)
                finally:
                    self._unfollow_llm(sess)
                    eng, sess.eng = sess.eng, None
                    stop = getattr(getattr(eng, "pipe", None), "stop", None)
                    if stop is not None:
                        await stop(self.s)
            finally:
                await self.slot.release(sess.id)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001 - the outcome must reach the client
            log.exception("session %s: compaction failed", sess.id)
            await self.emit(sess, {"type": "step", "step": {
                "id": sess.compaction_step or f"compaction-{sess.seq + 1}", "kind": "compaction",
                "reason": "manual", "status": "error", "error": _clip(f"{type(e).__name__}: {e}", 200),
                "error_code": sess.error_code or "compact.failed"}})
        sess.compaction_step = None
        sess.error, sess.error_code = prev_error   # a compaction does not change the last run's outcome
        sess.meta.pop("phase", None)
        sess.status = "idle"
        self.save(sess)
        await self.emit(sess, {"type": "status", "status": "idle"})
        await self.set_activity(sess, "idle")
        if sess.queued_texts and not sess.abort_requested:
            nxt = "\n\n".join(sess.queued_texts)
            nxt_images = [img for imgs in sess.queued_images for img in imgs]
            sess.queued_texts.clear()
            sess.queued_images.clear()
            sess.status = "queued"
            sess.task_handle = asyncio.get_running_loop().create_task(
                self._run(sess, nxt, images=nxt_images or None))

    async def _pump_compact(self, sess: Session) -> None:
        """Engine events of a manual compaction, until Pi answers `compact`."""
        eng = sess.eng
        t0 = time.monotonic()
        while not sess.abort_requested:
            if time.monotonic() - t0 > self.s.wall_s:
                sess.error_code = "compact.timeout"
                raise RuntimeError("the compaction took too long")
            try:
                line = await asyncio.wait_for(eng.pipe.readline(), 1.0)
            except asyncio.TimeoutError:
                continue
            if line is None:
                sess.error_code = "engine.exit"
                raise RuntimeError(("engine exited: " + _clip(getattr(eng.pipe, "stderr_tail", ""), 200)).strip())
            try:
                raw = json.loads(line)
            except ValueError:
                continue
            for ev in eng.normalize(raw):
                k = ev["kind"]
                if k in ("compaction_start", "compaction_end"):
                    await self._on_compaction(sess, ev)
                elif k in ("unknown_dialog", "advisor_offer"):
                    await eng.cancel_dialog(ev["id"])
                elif k == "response" and ev.get("command") == "compact":
                    if not ev["ok"] and sess.compaction_step is not None:
                        # an error before Pi reported the end: close the divider
                        await self._on_compaction(sess, {"kind": "compaction_end", "reason": "manual",
                                                         "ok": False, "error": ev.get("error")})
                    return
