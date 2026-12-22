# SPDX-License-Identifier: MPL-2.0
"""The event pump: consumes the engine's events of one prompt."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Dict, Optional

from . import modes, workspace
from .docs_sources import DocsLedger
from .session_common import (
    MODEL_ERROR_CODES,
    TERMINAL_CHARS,
    TEXT_CHARS,
    _clip,
    advisor_of,
    log,
    model_error,
    rel_work,
    event_args,
    summarize_args,
)
from .session_model import (
    Session,
)


class PumpMixin:
    """The event pump: consumes the engine's events of one prompt."""

    async def _pump(self, sess: Session) -> str:
        """Consume engine events until the prompt settles or a budget hits."""
        eng = sess.eng
        s = self.s
        t0 = last = time.monotonic()
        paused = 0.0
        text = ""
        starts: Dict[str, float] = {}
        last_term: Dict[str, float] = {}
        docs_ledger = DocsLedger()      # SPEC 781.7: the Sources footer comes from the tool log
        sess.meta["docs_turn"] = f"{time.time():.3f}"   # SPEC 781.3: one prompt run = one docs budget
        calls_this_prompt = 0
        outcome: Optional[str] = None
        abort_sent_at: Optional[float] = None
        sess.approval_refusals, sess.approval_denied, sess.approval_stop = 0, [], None
        while True:
            now = time.monotonic()
            if outcome is None and sess.abort_requested:
                outcome = "aborted"
            wall_lim = float(sess.budget_limits.get("wall_s") or s.wall_s)
            if outcome is None and now - t0 - paused > wall_lim:
                outcome = "timeout"
            if outcome is None:
                await self._time_warnings(sess, wall_lim - (now - t0 - paused), now - t0 - paused)
            # an automatic compaction is one long silent LLM call: not a stall
            if outcome is None and now - last > s.stall_s and sess.compaction_step is None:
                outcome = "stall"
            if outcome is None and modes.perm_of(sess) in modes.AUTO_PERMS:
                outcome = self._auto_cap(sess, wall=float((sess.auto.get("used") or {}).get("wall_s") or 0)
                                         + max(0.0, now - t0 - paused))
            if outcome is not None and abort_sent_at is None:
                abort_sent_at = now
                try:
                    await eng.abort()
                except Exception:  # noqa: BLE001
                    return outcome
            if abort_sent_at is not None and now - abort_sent_at > 10:
                return outcome or "aborted"
            try:
                line = await asyncio.wait_for(eng.pipe.readline(), 1.0)
            except asyncio.TimeoutError:
                continue
            if line is None:
                sess.error = ("engine exited: " + _clip(getattr(eng.pipe, "stderr_tail", ""), 300)).strip()
                if outcome is None:
                    sess.error_code = "engine.exit"
                return outcome or "error"
            last = time.monotonic()
            try:
                raw = json.loads(line)
            except ValueError:
                continue
            for ev in eng.normalize(raw):
                k = ev["kind"]
                if k == "text_delta":
                    text += ev["delta"]
                    await self.emit(sess, {"type": "text_delta", "delta": ev["delta"]})
                elif k == "tool_start":
                    if text.strip():
                        await self.emit(sess, {"type": "step", "step": {
                            "id": f"t{sess.seq}", "kind": "text", "text": _clip(text, TEXT_CHARS)}})
                    text = ""
                    starts[ev["id"]] = time.monotonic()
                    await self.emit(sess, {"type": "step", "step": {
                        "id": ev["id"], "kind": "tool", "name": ev["name"],
                        "args": summarize_args(ev["name"], event_args(ev["name"], ev["args"])), "status": "running"}})
                    await self.set_activity(sess, "tool", tool=ev["name"],
                                            args=_clip(summarize_args(ev["name"], event_args(ev["name"], ev["args"])), 160))
                    sess.meta.setdefault("args", {})[ev["id"]] = event_args(ev["name"], ev["args"])
                elif k == "tool_update":
                    if ev["name"] == "bash" and time.monotonic() - last_term.get(ev["id"], 0) > 1.0:
                        last_term[ev["id"]] = time.monotonic()
                        await self.emit(sess, {"type": "terminal", "tool_call_id": ev["id"],
                                               "text": ev["text"][-TERMINAL_CHARS:]})
                elif k == "tool_end":
                    au = ev.get("advisor_usage")
                    if au:
                        # SPEC §193: not the executor's own calls (budgets, context): only the advisor model's usage
                        am = au.get("model") or (advisor_of(sess) or {}).get("model") or ""
                        if am:
                            per_a = sess.usage_by_model.setdefault(am, {"llm_calls": 0, "input": 0, "output": 0,
                                                                        "cache_read": 0})
                            per_a["llm_calls"] += 1
                            per_a["input"] += int(au.get("input") or 0)
                            per_a["output"] += int(au.get("output") or 0)
                    if ev["ok"]:
                        docs_ledger.add(str(ev.get("name") or ""), ev.get("text") or "")
                    args = sess.meta.get("args", {}).pop(ev["id"], {})
                    ms = round((time.monotonic() - starts.pop(ev["id"], time.monotonic())) * 1000)
                    # interrupted: tool failed during an abort (by user or timeout/stall)
                    interrupted = (not ev["ok"]) and (abort_sent_at is not None or sess.abort_requested)
                    step = {"id": ev["id"], "kind": "tool", "name": ev["name"],
                            "args": summarize_args(ev["name"], event_args(ev["name"], args)),
                            "status": "ok" if ev["ok"] else "error", "ms": ms}
                    if not ev["ok"]:
                        if interrupted:
                            step["interrupted"] = True
                            step["error"] = "interrupted"
                        else:
                            step["error"] = _clip(ev["text"], 120)
                    await self.emit(sess, {"type": "step", "step": step})
                    if not starts:
                        await self.set_activity(sess, "requesting")    # the next model call
                    if modes.perm_of(sess) in modes.AUTO_PERMS and sess.auto.get("used") is not None:
                        used = sess.auto["used"]
                        # interrupted tools don't increment the failures counter
                        if not interrupted:
                            used["failures"] = 0 if ev["ok"] else int(used.get("failures") or 0) + 1
                        if outcome is None:
                            outcome = self._auto_cap(sess)
                    if ev["name"] == "bash":
                        await self.emit(sess, {"type": "terminal", "tool_call_id": ev["id"],
                                               "text": ev["text"][-TERMINAL_CHARS:], "final": True})
                        await self._toolchain_misses(sess, str(args.get("command") or ""), ev["text"])
                    if ev["name"] in ("edit", "write") and ev["ok"]:
                        rel = rel_work(args.get("path") or args.get("file_path") or "")
                        try:
                            fc = await asyncio.to_thread(workspace.numstat_path, sess.ws, rel)
                            await self.emit(sess, {"type": "file_changed", **fc})
                        except Exception:  # noqa: BLE001
                            log.exception("numstat %s", rel)
                elif k == "llm_end":
                    calls_this_prompt += 1
                    sess.prompt_calls = calls_this_prompt
                    sess.usage["llm_calls"] += 1
                    per = sess.usage_by_model.setdefault(sess.current_model or sess.model, {
                        "llm_calls": 0, "input": 0, "output": 0, "cache_read": 0})
                    per["llm_calls"] += 1
                    for key in ("input", "output", "cache_read"):
                        n = int(ev["usage"].get(key) or 0)
                        sess.usage[key] += n
                        per[key] += n
                    if ev.get("error"):
                        # the provider/model answered with an error; only report it if not caused by abort
                        if abort_sent_at is None and not sess.abort_requested:
                            sess.error, sess.error_code = model_error(ev["error"])
                    await self.emit(sess, {"type": "usage", **sess.usage,
                                           "prompt_llm_calls": calls_this_prompt,
                                           "prompt_elapsed_s": round(sess.elapsed(), 1),
                                           "budget": dict(sess.budget_limits)})
                    if not ev.get("error") and int(ev.get("context_tokens") or 0) > 0:
                        await self._set_context(sess, int(ev["context_tokens"]))
                    calls_lim = int(sess.budget_limits.get("max_llm_calls") or s.max_llm_calls)
                    if calls_this_prompt >= calls_lim and outcome is None:
                        outcome = "budget"
                    if modes.perm_of(sess) in modes.AUTO_PERMS and sess.auto.get("used") is not None:
                        sess.auto["used"]["llm_calls"] = int(sess.auto["used"].get("llm_calls") or 0) + 1
                        if outcome is None:
                            outcome = self._auto_cap(sess)
                    if outcome is None:
                        await self._call_warnings(sess, calls_lim - calls_this_prompt)
                elif k == "graph_request":
                    # code graph / coding journal (SPEC §28.4): read-only, no approval
                    await eng.answer(ev["id"], await self._graph(sess, ev))
                    last = time.monotonic()
                elif k == "policy_query":
                    t_wait = time.monotonic()
                    verdict = await self._decide(sess, ev)
                    paused += time.monotonic() - t_wait
                    sess.prompt_paused = paused
                    last = time.monotonic()
                    await eng.answer(ev["id"], verdict)
                    if verdict.get("terminate") and outcome is None:
                        outcome = "loop"
                    if sess.approval_stop and outcome is None:
                        outcome = sess.approval_stop
                elif k == "advisor_offer":
                    # SPEC §203: the local model keeps failing; the person decides on the phone
                    t_wait = time.monotonic()
                    answer = await self._advisor_offer(sess, ev)
                    paused += time.monotonic() - t_wait
                    sess.prompt_paused = paused
                    last = time.monotonic()
                    await eng.answer(ev["id"], {"answer": answer})
                    if sess.approval_stop and outcome is None:
                        outcome = sess.approval_stop
                elif k == "forge_request":
                    # pr_status / merge_pr (SPEC §97): a merge waits for the phone
                    t_wait = time.monotonic()
                    verdict = await self._forge(sess, ev)
                    paused += time.monotonic() - t_wait
                    sess.prompt_paused = paused
                    last = time.monotonic()
                    await eng.answer(ev["id"], verdict)
                    if sess.approval_stop and outcome is None:
                        outcome = sess.approval_stop
                elif k == "secret_request":
                    # request_project_secret / run_with_secret (design §13.2): the PERSON types the value in the
                    # card; the engine only ever gets an outcome
                    t_wait = time.monotonic()
                    verdict = await self._secret(sess, ev)
                    paused += time.monotonic() - t_wait
                    sess.prompt_paused = paused
                    last = time.monotonic()
                    await eng.answer(ev["id"], verdict)
                    if sess.approval_stop and outcome is None:
                        outcome = sess.approval_stop
                elif k == "host_request":
                    t_wait = time.monotonic()
                    verdict = await self._host(sess, ev)
                    paused += time.monotonic() - t_wait
                    sess.prompt_paused = paused
                    last = time.monotonic()
                    await eng.answer(ev["id"], verdict)
                    if sess.approval_stop and outcome is None:
                        outcome = sess.approval_stop
                elif k == "unknown_dialog":
                    await eng.cancel_dialog(ev["id"])
                elif k == "status":
                    await self.emit(sess, {"type": "engine_status", "text": ev["text"]})
                elif k == "retry":
                    # Pi retries a failed model call by itself (SPEC §90)
                    await self.emit(sess, {"type": "engine_status", "text": "auto_retry_start"})
                    await self.set_activity(sess, "retrying", attempt=ev.get("attempt"), max=ev.get("max"),
                                            delay_ms=ev.get("delay_ms"), error=_clip(ev.get("error") or "", 160))
                elif k in ("compaction_start", "compaction_end"):
                    await self._on_compaction(sess, ev)
                    last = time.monotonic()
                elif k == "run_end":
                    foot = docs_ledger.footer() if text.strip() else ""
                    if foot and foot not in text:
                        text += "\n\n" + foot
                        await self.emit(sess, {"type": "text_delta", "delta": "\n\n" + foot})
                    if text.strip():
                        # SPEC §146: only a NEW answer replaces the last one
                        sess.last_text = sess.meta["run_text"] = text.strip()
                    if outcome is None and sess.error_code in MODEL_ERROR_CODES and not text.strip():
                        return "error"
                    if sess.error_code in MODEL_ERROR_CODES and text.strip():
                        sess.error = sess.error_code = None     # a retry succeeded
                    return outcome or ("aborted" if sess.abort_requested else "ok")
                elif k == "response" and not ev["ok"] and ev.get("command") == "prompt":
                    sess.error = _clip(ev.get("error"), 300)
                    return "error"
