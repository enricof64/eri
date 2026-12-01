# SPDX-License-Identifier: AGPL-3.0-only
"""Plan/task phases of a run: OpenSpec planning, tasks, checkpoints, verification."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Callable, Dict, List, Optional

from . import modes, workspace
from . import openspec as ospec
from .session_common import (
    ModeError,
    _clip,
    log,
)
from .session_model import (
    Session,
)


class PlanMixin:
    """Plan/task phases of a run: OpenSpec planning, tasks, checkpoints, verification."""

    async def _phase(self, sess: Session, model: str, text: str, phase: str,
                     images: Optional[List[Dict[str, str]]] = None) -> str:
        """One prompt to the running engine: `phase` = execute (the mode's
        normal policy), plan (planning: read-only + the plan files) or verify
        (read-only)."""
        if sess.current_model and sess.current_model != model:
            await sess.eng.set_model(model)
        sess.current_model = model
        sess.meta["phase"] = phase
        sess.prompt_t0, sess.prompt_paused, sess.prompt_calls = time.monotonic(), 0.0, 0
        await sess.eng.prompt(text, images=images)
        await self.set_activity(sess, "requesting")
        try:
            return await self._pump(sess)
        finally:
            if modes.perm_of(sess) in modes.AUTO_PERMS and sess.auto.get("used") is not None:
                sess.auto["used"]["wall_s"] = round(float(sess.auto["used"].get("wall_s") or 0) + sess.elapsed(), 1)

    # ── plan / task pipeline (SPEC §25.16) ──────────────────────────────────
    async def _openspec(self, sess: Session, args: List[str]) -> Dict[str, Any]:
        r = await self.openspec_exec(sess, args)
        r["output"] = ospec.clean_output((r.get("out") or "") + "\n" + (r.get("err") or ""))[-3000:]
        if r.get("rc") not in (0, None):
            log.warning("session %s: openspec %s rc=%s: %s", sess.id, args[0], r.get("rc"), r["output"][-300:])
        return r

    async def _plan_prepare(self, sess: Session, kind: str, text: str) -> str:
        """Before the engine starts: a new plan cycle creates its change (and,
        with the owner's consent, `openspec/` itself). The first model."""
        plan = sess.plan
        planner = sess.planner_model or sess.model
        if kind != "explore":
            return planner if kind == "revise" else sess.model
        if plan.get("state") in (None, "archived", "rejected"):
            if not ospec.has_root(sess.ws.path):
                if not plan.get("init"):
                    raise ModeError("openspec.consent", "the project does not use OpenSpec and no consent to init it")
                r = await self._openspec(sess, ospec.INIT)
                if r["rc"] != 0 or not ospec.has_root(sess.ws.path):
                    sess.error_code = "openspec.init"
                    raise RuntimeError("openspec init failed: " + _clip(r["output"], 300))
                plan["init"] = False
                plan["initialized"] = True
            name = modes.change_id(sess.title if plan.get("state") is None else _clip(text, 60),
                                   ospec.changes_taken(sess.ws.path))
            r = await self._openspec(sess, ["new", "change", name])
            if r["rc"] != 0 or not os.path.isdir(os.path.join(sess.ws.path, "openspec", "changes", name)):
                sess.error_code = "openspec.change"
                raise RuntimeError("openspec new change failed: " + _clip(r["output"], 300))
            keep = {k: plan.get(k) for k in ("light", "initialized")}
            plan.clear()
            plan.update({**keep, "state": None, "change": name, "revision": 0, "tasks": [], "history": [],
                         "init": False, "task": None})
            modes.transition(plan, "exploring")
        plan["error"] = None
        return planner

    async def _drive_plan(self, sess: Session, text: str, kind: str, wrap: Callable[[str], str]) -> str:
        if kind == "board":                                     # SPEC §779: the session board's driver
            return await self._drive_board(sess, wrap)
        plan = sess.plan
        planner = sess.planner_model or sess.model
        mode_label = modes.MODE_LABELS.get(sess.session_mode, "")
        if kind == "explore":
            fresh = not plan.get("task")
            if fresh:
                plan["task"] = text
            await self._emit_plan(sess)
            specs_hint = (" The project's OpenSpec specs are listed above: read the ones the request touches."
                          if ospec.has_root(sess.ws.path) and os.path.isdir(os.path.join(sess.ws.path, "openspec",
                                                                                         "specs")) else "")
            task = plan["task"] if fresh else f"{plan['task']}\n\nOwner's note: {text}"
            p = modes.prompt("propose_light" if plan.get("light") else "propose", change=plan["change"],
                             task=task, specs_hint=specs_hint)
            outcome = await self._phase(sess, planner, wrap(p), "plan")
            if outcome != "ok":
                return outcome
            outcome = await self._collect_docs(sess, planner, nudge=True)
            if outcome != "ok" or plan.get("error"):
                await self._emit_plan(sess)
                return outcome
            if sess.session_mode == "plan":
                modes.transition(plan, "proposed")
                await self._emit_plan(sess)
                return "ok"
            modes.transition(plan, "applying")          # Task mode: no approval stop
            await self._emit_plan(sess)
            return await self._apply_and_verify(sess, "")
        if kind == "revise":
            if plan.get("state") == "proposed" or plan.get("state") == "revising":
                modes.transition(plan, "revising")
            plan["revision"] = int(plan.get("revision") or 0) + 1
            fb = plan.setdefault("feedback", [])
            fb.append(_clip(text, 2000))
            del fb[:-10]
            await self._emit_plan(sess)
            outcome = await self._phase(sess, planner, modes.prompt("revise", change=plan["change"],
                                                                     revision=plan["revision"], feedback=text), "plan")
            if outcome != "ok":
                return outcome
            outcome = await self._collect_docs(sess, planner, nudge=False)
            if outcome == "ok" and not plan.get("error"):
                modes.transition(plan, "proposed")
            await self._emit_plan(sess)
            return outcome
        if kind == "apply":
            if plan.get("state") in ("approved", "blocked"):
                modes.transition(plan, "applying")
            plan["error"] = None
            await self._emit_plan(sess)
            return await self._apply_and_verify(sess, text)
        if kind == "fix":
            problems = (plan.get("error") or {}).get("message") or "see the verification report"
            modes.transition(plan, "applying")
            plan["error"] = None
            await self._emit_plan(sess)
            guidance = f"\nOwner's note: {text}" if text and text.strip() else ""
            outcome = await self._phase(sess, sess.model, modes.prompt(
                "fix", mode_label=mode_label, change=plan["change"], problems=problems, guidance=guidance), "execute")
            if outcome != "ok":
                return await self._plan_blocked(sess, None, outcome, sess.error or outcome)
            if sess.session_mode == "task":
                await self._checkpoint(sess, f"ERI Code: fix {plan['change']} before archiving")
            return await self._verify(sess)
        if kind == "verify":
            return await self._verify(sess)
        raise ValueError(f"unknown run kind {kind!r}")

    def _read_tasks(self, sess: Session) -> List[Dict[str, Any]]:
        try:
            with open(ospec.tasks_path(sess.ws.path, sess.plan), encoding="utf-8") as f:
                return modes.parse_tasks(f.read())
        except OSError:
            return []

    def _store_tasks(self, sess: Session, tasks: List[Dict[str, Any]]) -> None:
        sess.plan["tasks"] = [{k: t[k] for k in ("id", "text", "done", "section")} for t in tasks]

    async def _collect_docs(self, sess: Session, model: str, nudge: bool) -> str:
        """After a planning prompt: the plan files must exist (proposal + at
        least one task; Plan mode also a design). One nudge prompt if not."""
        plan = sess.plan
        outcome = "ok"
        for attempt in (0, 1):
            d = await asyncio.to_thread(ospec.docs, sess.ws.path, plan)
            missing = [n for n in ("proposal", "tasks") if not (d.get(n) or "").strip()]
            if not d["tasks_list"] and "tasks" not in missing:
                missing.append("tasks (no `- [ ]` checkbox)")
            if not plan.get("light") and not (d.get("design") or "").strip() and attempt == 0:
                missing.append("design")
            if not missing or attempt == 1 or not nudge:
                break
            outcome = await self._phase(sess, model, modes.prompt("nudge_docs", change=plan["change"],
                                                                   missing=", ".join(missing)), "plan")
            if outcome != "ok":
                return outcome
        self._store_tasks(sess, d["tasks_list"])
        hard = [m for m in missing if m != "design"]
        if hard:
            plan["error"] = {"code": "plan.docs_missing", "message": "missing plan files: " + ", ".join(hard)}
            return outcome
        plan["error"] = None
        v = await self._openspec(sess, ["validate", plan["change"], "--strict", "--json", "--no-interactive"])
        plan["validation"] = {"ok": v["rc"] == 0, "output": _clip(v["output"], 1500)}
        return outcome

    async def _plan_blocked(self, sess: Session, task: Optional[Dict[str, Any]], outcome: str, reason: str) -> str:
        plan = sess.plan
        if outcome == "aborted":
            await self._emit_plan(sess)                 # stopped by the owner: resumable as is
            return outcome
        modes.transition(plan, "blocked")
        plan["error"] = {"code": "plan.task_failed" if outcome != "ok" else "plan.task_blocked",
                         "task": task.get("id") if task else None, "message": _clip(reason, 400),
                         "outcome": outcome}
        await self._emit_plan(sess)
        return outcome

    async def _checkpoint(self, sess: Session, message: str, task: Optional[str] = None) -> None:
        """Task mode: commit the work so far on the session branch."""
        rep: Dict[str, Any] = {}
        try:
            sha = await asyncio.to_thread(workspace.commit_all, sess.ws, message, self.s,
                                          self._author(sess), rep)
        except Exception as e:  # noqa: BLE001 - a failed checkpoint never stops the plan
            log.warning("session %s: checkpoint failed: %s", sess.id, e)
            await self.emit(sess, {"type": "checkpoint", "task": task, "commit": None,
                                   "error": _clip(str(e), 200)})
            return
        if rep.get("refused"):
            await self.emit(sess, {"type": "checkpoint", "task": task, "commit": None,
                                   "error": _clip(rep["refused"], 200)})
        if sha:
            sess.commit = sha
            await self.emit(sess, {"type": "checkpoint", "task": task, "commit": sha,
                                   **({"skipped": len(rep["skipped"])} if rep.get("skipped") else {})})

    async def _apply_and_verify(self, sess: Session, guidance: str) -> str:
        """Feed the unchecked tasks one by one (same container), tick them off,
        checkpoint (Task mode), stop at the first failure; then verify."""
        plan = sess.plan
        mode_label = modes.MODE_LABELS.get(sess.session_mode, "")
        for _ in range(max(1, self.s.plan_max_tasks)):
            tasks = await asyncio.to_thread(self._read_tasks, sess)
            self._store_tasks(sess, tasks)
            if not tasks:
                return await self._plan_blocked(sess, None, "ok", "tasks.md has no tasks")
            idx = next((i for i, t in enumerate(tasks) if not t["done"]), None)
            if idx is None:
                plan["current"] = None
                return await self._verify(sess)
            task = tasks[idx]
            plan["current"] = task["id"]
            await self._emit_plan(sess)
            sid_ = f"task-{task['id']}"
            await self.emit(sess, {"type": "step", "step": {"id": sid_, "kind": "task", "name": task["id"],
                                                            "text": _clip(task["text"], 200), "status": "running"}})
            t0 = time.monotonic()
            note = f"\nOwner's note: {guidance.strip()}" if guidance and guidance.strip() else ""
            guidance = ""
            sess.last_text = ""
            outcome = await self._phase(sess, sess.model, modes.prompt(
                "apply_task", mode_label=mode_label, change=plan["change"], n=idx + 1, total=len(tasks),
                task_id=task["id"], task=task["text"], guidance=note), "execute")
            reason = modes.blocked_reason(sess.last_text) if outcome == "ok" else (sess.error or outcome)
            step = {"id": sid_, "kind": "task", "name": task["id"], "text": _clip(task["text"], 200),
                    "ms": round((time.monotonic() - t0) * 1000)}
            if outcome != "ok" or reason:
                await self.emit(sess, {"type": "step", "step": {**step, "status": "error",
                                                                "error": _clip(reason or outcome, 120)}})
                return await self._plan_blocked(sess, task, outcome, reason or outcome)
            after = await asyncio.to_thread(self._read_tasks, sess)
            same = next((t for t in after if t["id"] == task["id"]), None) or \
                next((t for t in after if t["text"] == task["text"]), None)
            if same is not None and not same["done"]:
                await asyncio.to_thread(ospec.tick, sess.ws.path, plan, same["line"])
                after = await asyncio.to_thread(self._read_tasks, sess)
            self._store_tasks(sess, after)
            await self.emit(sess, {"type": "step", "step": {**step, "status": "ok"}})
            if sess.session_mode == "task":
                await self._checkpoint(sess, f"ERI Code task {task['id']}: {_clip(task['text'], 60)}", task["id"])
            await self._emit_plan(sess)
        return await self._plan_blocked(sess, None, "ok", f"more than {self.s.plan_max_tasks} tasks in one run")

    async def _verify(self, sess: Session) -> str:
        """Check command + `openspec validate` (+ Plan mode: an agent review),
        then archive the change; a failure leaves the plan `failed`."""
        plan = sess.plan
        modes.transition(plan, "verifying")
        plan["current"] = None
        await self._emit_plan(sess)
        res: Dict[str, Any] = {}
        if sess.check:
            c = await self.run_check(sess)
            res["check"] = {"ok": c.get("ok"), "rc": c.get("rc"), "output": _clip(c.get("output"), 1500)}
        v = await self._openspec(sess, ["validate", plan["change"], "--strict", "--json", "--no-interactive"])
        res["validate"] = {"ok": v["rc"] == 0, "output": _clip(v["output"], 1500)}
        ok = all(x.get("ok") is not False for x in res.values())
        if ok and sess.session_mode == "plan" and self.s.plan_agent_verify:
            sess.last_text = ""
            outcome = await self._phase(sess, sess.planner_model or sess.model, modes.prompt(
                "verify", mode_label=modes.MODE_LABELS["plan"], change=plan["change"]), "verify")
            if outcome != "ok":
                plan["verify"] = res
                if outcome == "aborted":
                    await self._emit_plan(sess)
                    return outcome
                modes.transition(plan, "failed")
                plan["error"] = {"code": "plan.verify_failed", "message": f"agent review: {outcome}"}
                await self._emit_plan(sess)
                return outcome
            verdict = modes.verify_verdict(sess.last_text)
            res["review"] = {"ok": verdict, "text": _clip(sess.last_text, 3000)}
            ok = verdict is not False
        plan["verify"] = res
        if not ok:
            bad = [k for k, x in res.items() if x.get("ok") is False]
            detail = "; ".join(f"{k}: {_clip(res[k].get('output') or res[k].get('text'), 600)}" for k in bad)
            modes.transition(plan, "failed")
            plan["error"] = {"code": "plan.verify_failed", "message": _clip(detail, 1800), "failed": bad}
            await self._emit_plan(sess)
            return "ok"
        a = await self._openspec(sess, ["archive", plan["change"], "-y", "--json"])
        info = ospec.parse_json_tail(a.get("out") or "") or {}
        arch = (info.get("archive") or {}) if isinstance(info, dict) else {}
        if not arch.get("archivedAs"):
            # the CLI's stdout may be lost through the Docker API: the folder decides
            done_as = await asyncio.to_thread(ospec.archived_as, sess.ws.path, plan["change"])
            if done_as:
                arch = {"archivedAs": done_as, "specsUpdated": None}
        if not arch.get("archivedAs"):
            modes.transition(plan, "failed")
            plan["error"] = {"code": "plan.archive_failed", "message": _clip(a["output"], 600), "failed": ["archive"]}
            await self._emit_plan(sess)
            return "ok"
        plan["archived_as"] = arch["archivedAs"]
        plan["specs_updated"] = bool(arch.get("specsUpdated"))
        modes.transition(plan, "archived")
        if sess.session_mode == "task":
            await self._checkpoint(sess, f"ERI Code: archive OpenSpec change {plan['change']}", "archive")
        await self._emit_plan(sess)
        return "ok"
