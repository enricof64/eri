# SPDX-License-Identifier: AGPL-3.0-only
"""Session lifecycle: creation, modes, model/advisor switching, plan review."""

from __future__ import annotations

import asyncio
import os
import time
import types
import uuid
from typing import Any, Dict, List, Optional

from . import engine as engines
from . import forges, modes, workspace
from . import graph as graph_mod
from . import openspec as ospec
from .paths import resolve as paths_resolve
from .skillfiles import (
    write_skills,
)
from .session_common import (
    ACTIVE,
    ADVISOR_OFFER_TOOL,
    FullAccessDenied,
    ModeError,
    _clip,
    advisor_of,
    log,
)
from .session_model import (
    Session,
)


class LifecycleMixin:
    """Session lifecycle: creation, modes, model/advisor switching, plan review."""

    # ── creation ────────────────────────────────────────────────────────────
    async def create(self, owner: str, mode: str, task: str, model: str,
                     models: List[Dict[str, Any]], path: Optional[str] = None,
                     slug: Optional[str] = None, base: Optional[str] = None,
                     planner_model: Optional[str] = None, check: Optional[str] = None,
                     sid: Optional[str] = None, title: str = "", start: bool = True,
                     meta: Optional[Dict[str, Any]] = None, context: str = "",
                     context_info: Optional[Dict[str, Any]] = None, session_mode: str = "classic",
                     openspec_init: bool = False, clone: Optional[Dict[str, Any]] = None,
                     fetch: bool = False, fetch_forge: Optional[Dict[str, Any]] = None,
                     graph_repo: str = "", default_branch: str = "",
                     skills: Optional[List[Dict[str, Any]]] = None,
                     permission_mode: str = "", actor: Optional[str] = None,
                     code_mode: str = "", plan_tasks: bool = False,
                     full_auto_approval: str = "") -> Session:
        who = (actor or "").strip() or owner
        if self.s.full_access and who != self.s.full_access_owner:
            # the scoped credentials are personal: never hand them to another
            # profile's session (SPEC §83.3)
            raise FullAccessDenied(
                f"full access is only available to profile {self.s.full_access_owner!r} "
                f"(CODE_FULL_ACCESS_OWNER); refusing to hand its credentials to {who!r}")
        if mode not in workspace.MODES:
            raise ValueError(f"mode must be one of {', '.join(workspace.MODES)}")
        task = (task or "").strip()
        if not task:
            # SPEC §28.5: an empty session — workspace ready, the first message starts it
            start = False
        code_mode, session_mode = self._initial_mode(mode, path, openspec_init, session_mode, permission_mode,
                                                     code_mode, plan_tasks)
        if code_mode == "full_auto":
            # checked before any workspace exists (nothing to clean up)
            spec = clone or {}
            name = (path if mode != "new" else slug) or str(spec.get("name") or "") or str(
                ((spec.get("forge") or {}) if isinstance(spec.get("forge"), dict) else {}).get("repo") or "")
            probe = types.SimpleNamespace(ws=types.SimpleNamespace(
                mode="worktree" if mode == "clone" else mode, repo=None,
                path=(name or "").rstrip("/").split("/")[-1] or "?"), meta=meta or {})
            why = self.full_auto_problem(probe)
            if why:
                raise ModeError("mode.full_auto", why, 409)
            if not (full_auto_approval or "").strip():
                raise ModeError("mode.full_auto_approval", "Full-auto needs the owner's phone approval", 403)
        ids = {m["id"] for m in models}
        if model not in ids or (planner_model and planner_model not in ids):
            raise ValueError("model not in the session's model list")
        engines.engine_class(self.s.engine)
        sid = sid or uuid.uuid4().hex
        if sid in self.sessions:
            raise ValueError("session id already exists")
        await asyncio.to_thread(workspace.ensure_disk, self.s)
        prep: Dict[str, Any] = {}
        if mode == "clone":
            # SPEC §28.2: clone into the root (token only in that git process),
            # then an ordinary worktree session on the fresh clone
            spec = clone or {}
            cf = forges.from_dict(spec.get("forge"))
            if cf is None or not cf.owner or not cf.repo:
                raise ValueError("clone needs `clone.forge` with owner and repo")
            name = str(spec.get("name") or cf.repo)
            await asyncio.to_thread(workspace.clone_repo, name, cf, self.s)
            prep["clone"] = {"repo": f"{cf.owner}/{cf.repo}", "provider": cf.provider, "path": name}
            path, mode = name, "worktree"
            if session_mode in modes.PLANNED:
                self._check_planned(mode, path, openspec_init)
        elif mode == "worktree" and fetch:
            repo_dir = paths_resolve(path or "", self.s)
            ff = forges.from_dict(fetch_forge)
            prep["fetch"] = await asyncio.to_thread(workspace.fetch_remote, repo_dir, ff, self.s)
            if prep["fetch"].get("ok") and not base:
                from .paths import head_branch
                branch = default_branch or head_branch(repo_dir) or "main"
                base = await asyncio.to_thread(workspace.remote_branch, repo_dir, branch) or base
        if mode == "worktree":
            ws = await asyncio.to_thread(workspace.create_worktree, sid, path or "",
                                   task or title or "session", base, self.s)
            if base and base.startswith("origin/"):
                ws.extra["base_branch"] = base[len("origin/"):]
            else:
                from .paths import head_branch
                ws.extra["base_branch"] = (base if base and "/" not in base and base != "HEAD"
                                           else head_branch(ws.repo or "")) or "main"
            ws.extra["remotes"] = await asyncio.to_thread(workspace.remotes, ws.repo or "")
        elif mode == "new":
            ws = await asyncio.to_thread(workspace.create_new, sid, slug or "", self.s)
        else:
            ws = await asyncio.to_thread(workspace.create_direct, sid, path or "", self.s)
        if prep.get("clone"):
            ws.extra["cloned"] = prep["clone"]
        if prep.get("fetch"):
            ws.extra["fetch"] = prep["fetch"]
        # SPEC §124.2: the chat attachments (`.uploads/`) never enter the session's git
        await asyncio.to_thread(workspace.exclude_uploads, ws, self.s)
        meta = dict(meta or {})
        meta["graph_repo"] = graph_mod.repo_slug(graph_repo) if graph_repo else graph_mod.repo_slug(
            os.path.basename(ws.repo or ws.path))
        sess = Session(id=sid, owner=owner, task=task, ws=ws, model=model, models=models,
                       planner_model=planner_model, engine=self.s.engine, check=check,
                       title=title or _clip(task, 80), meta=meta,
                       status="queued" if start else "idle", session_mode=session_mode,
                       code_mode=code_mode, actor=(actor or "").strip())
        if code_mode == "full_auto":
            sess.meta["full_auto"] = {"approval": full_auto_approval.strip()[:64], "at": round(time.time())}
        self._init_mode(sess, openspec_init)
        self._register(sess)
        os.makedirs(os.path.join(self._dir(sid), "agent"), exist_ok=True)
        n_skills = write_skills(os.path.join(self._dir(sid), "agent"), skills or [])
        if n_skills:
            sess.meta["skills"] = n_skills
        ctx = (context or "").strip()[:self.s.context_chars]
        if ctx:
            with open(os.path.join(self._dir(sid), "context.md"), "w", encoding="utf-8") as f:
                f.write(ctx)
            sess.context_info = {**(context_info or {}), "chars": len(ctx)}
        self.save(sess)
        await self.emit(sess, {"type": "created", "mode": mode, "branch": ws.branch,
                               "path": os.path.basename(ws.path), "session_mode": session_mode,
                               "code_mode": code_mode})
        if ctx:
            await self.emit(sess, {"type": "context", **sess.context_info})
        if prep.get("clone"):
            await self.emit(sess, {"type": "clone", **prep["clone"]})
        if prep.get("fetch"):
            await self.emit(sess, {"type": "fetch", **prep["fetch"], "base": base or ws.base})
        if start:
            await self.submit(sid, task, "prompt")
        return sess

    # ── session modes (SPEC §25.16) ─────────────────────────────────────────
    def _check_planned(self, mode: str, path: Optional[str], openspec_init: bool) -> None:
        """plan/task need a git workspace and OpenSpec in the project (or the
        owner's consent to `openspec init` it)."""
        if mode not in ("worktree", "new"):
            raise ModeError("mode.workspace", "Plan and Task modes need a git workspace (worktree or new)")
        if openspec_init:
            return
        if mode == "new" or not ospec.has_root(paths_resolve(path or "", self.s)):
            raise ModeError("openspec.consent", "the project does not use OpenSpec yet: set openspec_init "
                                                "to let the runner create openspec/ in it")

    def _initial_mode(self, mode: str, path: Optional[str], openspec_init: bool, session_mode: str,
                      permission_mode: str, code_mode: str, plan_tasks: bool) -> tuple:
        """(code mode, workflow) of a new session: `code_mode` (+ `plan_tasks`),
        or the pre-#42 pair mapped by `modes.migrate`. Plan is the OpenSpec
        pipeline on a git workspace that has OpenSpec (or with the owner's
        consent to create it); elsewhere it is the read-only flavour. The old
        `session_mode: plan|task` still requires the pipeline (422 as before)."""
        if code_mode:
            if code_mode not in modes.CODE_MODES:
                raise ModeError("mode.invalid", f"code_mode must be one of {', '.join(modes.CODE_MODES)}")
            wf = "classic"
            if code_mode == "plan" and (openspec_init or (mode == "worktree" and ospec.has_root(
                    paths_resolve(path or "", self.s)))) and mode in ("worktree", "new", "clone"):
                wf = "task" if plan_tasks else "plan"      # else the read-only flavour
        else:
            if session_mode and session_mode not in modes.LEGACY_SESSION_MODES:
                raise ModeError("mode.invalid",
                                f"session_mode must be one of {', '.join(modes.LEGACY_SESSION_MODES)}")
            if permission_mode and permission_mode not in modes.LEGACY_PERMISSION_MODES:
                raise ModeError("permission.invalid",
                                f"permission_mode must be one of {', '.join(modes.LEGACY_PERMISSION_MODES)}")
            if session_mode in modes.PLANNED and mode == "direct":
                raise ModeError("mode.workspace", "Plan and Task modes need a git workspace (worktree or new)")
            code_mode, wf = modes.migrate(session_mode, permission_mode)
        if wf in modes.PLANNED and mode != "clone":
            self._check_planned(mode, path, openspec_init)
        return code_mode, wf

    def _init_mode(self, sess: Session, openspec_init: bool = False) -> None:
        if sess.session_mode in modes.PLANNED and not sess.plan:
            sess.plan = {"state": None, "init": bool(openspec_init) and not ospec.has_root(sess.ws.path),
                         "light": sess.session_mode == "task", "revision": 0, "tasks": [], "history": []}
        if modes.perm_of(sess) in modes.AUTO_PERMS and not sess.auto:
            # Semi-auto / Full-auto: caps 0 = none (the defaults); the counters
            # always run (the consecutive failures pause the session)
            sess.auto = {"caps": {"wall_s": self.s.auto_max_wall_s, "llm_calls": self.s.auto_max_llm_calls,
                                  "failures": self.s.auto_max_failures,
                                  "registries": self.s.auto_registry_egress},
                         "used": {"wall_s": 0.0, "llm_calls": 0, "failures": 0, "auto_approved": 0}}

    # ── the four modes (SPEC §25.22) ────────────────────────────────────────
    def full_auto_problem(self, sess: Any) -> str:
        """Why Full-auto is not available to this session ('' = it is)."""
        if not self.s.permission_bypass:
            return "Full-auto is disabled on this server (CODE_PERMISSION_BYPASS)"
        if getattr(getattr(sess, "ws", None), "mode", "") == "direct":
            return "Full-auto is never available on a direct folder (edited in place, no branch)"
        # SPEC §134 (2026-10-30): projects live in a space now (ADR 0008), so the
        # old «never in a work space» rule hid Full-auto from every project.
        # The phone approval per session still gates it, in every space.
        return ""

    def permission_options(self, sess: Any) -> List[str]:
        """The modes this session offers (`code_modes`)."""
        opts = ["classic", "plan", "semi_auto"]
        if not self.full_auto_problem(sess):
            opts.append("full_auto")
        return opts

    async def set_mode(self, sid: str, new: str, openspec_init: bool = False, plan_tasks: Optional[bool] = None,
                       confirmed: bool = False, approval_id: str = "", dry_run: bool = False,
                       by: str = "") -> Dict[str, Any]:
        """Switch the mode, at any time the session is not closed (also while
        the agent works: the policy applies from the next tool call). Entering
        or leaving the OpenSpec pipeline of Plan needs an idle session; Plan
        without a git workspace / OpenSpec is the read-only flavour.
        Semi-auto from Classic/Plan needs `confirmed` (the client's step);
        Full-auto needs `approval_id` (the owner's phone approval, asked by
        brain-assist after a `dry_run`). Leaving Full-auto is always free."""
        sess = self.get(sid)
        if new not in modes.CODE_MODES:
            raise ModeError("mode.invalid", f"code_mode must be one of {', '.join(modes.CODE_MODES)}")
        if sess.status in ("finished", "discarded"):
            raise RuntimeError("session is closed")
        old, old_wf = modes.code_mode_of(sess), sess.session_mode
        wf = "classic"
        if new == "plan":
            pipeline = sess.ws.mode in ("worktree", "new") and (openspec_init or ospec.has_root(sess.ws.path))
            if old == "plan" and old_wf in modes.PLANNED and plan_tasks is None:
                wf = old_wf
            elif pipeline:
                wf = "task" if plan_tasks else "plan"
        if new == "full_auto":
            why = self.full_auto_problem(sess)
            if why:
                raise ModeError("mode.full_auto", why, 409)
        changed = new != old or wf != old_wf
        if changed and wf != old_wf and self._busy(sess):
            raise ModeError("mode.busy", "wait for the run to end before entering or leaving the plan pipeline", 409)
        if dry_run:
            return {"code_mode": new, "from": old, "dry_run": True, "changed": changed}
        if not changed:
            return {"code_mode": new, "from": old, "changed": False, "code_modes": list(sess.perm_options)}
        if new == "full_auto" and old != "full_auto" and not (approval_id or "").strip():
            raise ModeError("mode.full_auto_approval", "switching to Full-auto needs the owner's phone approval", 403)
        if new == "semi_auto" and old not in modes.AUTO_MODES and not confirmed:
            raise ModeError("mode.confirm", "switching to Semi-auto must be confirmed (confirmed: true)")
        sess.code_mode = new
        if wf != old_wf:
            sess.session_mode = wf
            sess.plan = {}
        if not (old in modes.AUTO_MODES and new in modes.AUTO_MODES):
            sess.auto = {}
        if new == "full_auto" and old != "full_auto":
            sess.meta["full_auto"] = {"approval": approval_id.strip()[:64], "by": (by or "")[:64],
                                      "at": round(time.time())}
            log.info("session %s: Full-auto on (approval %s, by %s)", sess.id, approval_id[:64], by or "?")
        self._init_mode(sess, openspec_init)
        self._refresh_host(sess)
        self.save(sess)
        await self.emit(sess, {"type": "mode", "from": old, "to": new, "code_mode": new,
                               "session_mode": sess.session_mode})
        await self.emit(sess, {"type": "step", "step": {
            "id": f"mode-{uuid.uuid4().hex[:8]}", "kind": "permission_mode", "mode": new, "from": old,
            "text": modes.CODE_MODE_LABELS[new], "status": "ok"}})
        if wf in modes.PLANNED and wf != old_wf:
            await self._emit_plan(sess)
        return {"code_mode": new, "from": old, "changed": True, "session_mode": sess.session_mode,
                "code_modes": list(sess.perm_options)}

    async def set_model(self, sid: str, model: str, models: List[Dict[str, Any]],
                        planner_model: Optional[str] = None, keep_planner: bool = True,
                        note: Optional[Dict[str, Any]] = None,
                        context_policy: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Change the session's model between prompts (SPEC §125). The engine
        starts once per run with `--model`, so the NEXT run uses it (Pi keeps the
        conversation: the command-line model wins over the one the session file
        restores). Refused while a run, a compaction or a check is in flight.
        `models` = the entries of the new executor (and planner); the planner is
        kept unless `keep_planner` is false. `note` = {text, mode} of the
        timeline step the clients show («Modello: …»)."""
        sess = self.get(sid)
        if sess.status in ("finished", "discarded"):
            raise ModeError("session.closed", "the session is closed", 409)
        if sess.status in ACTIVE or self._busy(sess):
            raise ModeError("session.busy", "the session is working: change the model when it is idle", 409)
        self.set_context_policy(sess, context_policy)
        ids = {m["id"] for m in models}
        planner = sess.planner_model if keep_planner and planner_model is None else planner_model
        keep = [m for m in sess.models if keep_planner and m["id"] == planner and m["id"] not in ids]
        if model not in ids or (planner and planner not in ids | {m["id"] for m in keep}):
            raise ValueError("model not in the session's model list")
        old = sess.model
        sess.model, sess.planner_model = model, planner
        sess.models = list(models) + keep
        sess.current_model = None          # the next engine starts on the new one
        self.save(sess)
        await self.emit(sess, {"type": "model", "from": old, "model": model, "planner_model": planner})
        n = note or {}
        await self.emit(sess, {"type": "step", "step": {
            "id": f"model-{uuid.uuid4().hex[:8]}", "kind": "model", "name": model,
            "text": _clip(str(n.get("text") or model), 120),
            **({"mode": str(n["mode"])[:16]} if n.get("mode") else {}), "status": "ok"}})
        return {"model": model, "planner_model": planner, "from": old, "changed": old != model}

    async def set_advisor(self, sid: str, advisor: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Turn the advisor (SPEC §193) on or off for the NEXT runs of the session: the engine starts once per
        run, so a run in flight is untouched. `advisor` = {spec: the model's entry, max_uses}; None = off."""
        sess = self.get(sid)
        if sess.status in ("finished", "discarded"):
            raise ModeError("session.closed", "the session is closed", 409)
        if advisor:
            spec = dict(advisor["spec"])
            sess.meta["advisor"] = {"enabled": True, "model": spec["id"], "spec": spec,
                                    "max_uses": int(advisor.get("max_uses") or engines.ADVISOR_MAX_USES)}
            # SPEC §203: picking a model in the advisor menu while the crash offer waits IS the «yes» (the person
            # chose the model themselves); the agent hears it and the next run starts with the advisor
            for rid, info in list(sess.pending_info.items()):
                fut = sess.pending.get(rid)
                if info.get("tool") == ADVISOR_OFFER_TOOL and fut is not None and not fut.done():
                    fut.set_result({"approved": True, "reason": "advisor turned on from the menu"})
        else:
            sess.meta.pop("advisor", None)
        self.save(sess)
        cur = advisor_of(sess)
        return {"enabled": cur is not None, "model": cur["model"] if cur else None}

    async def set_legacy_mode(self, sid: str, session_mode: str = "", permission_mode: str = "",
                              openspec_init: bool = False, confirmed: bool = False) -> Dict[str, Any]:
        """The pre-#42 endpoints (`/mode {session_mode}`, `/permission
        {permission_mode}`), mapped onto the four modes. Bypass maps to
        Full-auto, which needs the phone: refused here."""
        if permission_mode:
            if permission_mode not in modes.LEGACY_PERMISSION_MODES:
                raise ModeError("permission.invalid",
                                f"permission_mode must be one of {', '.join(modes.LEGACY_PERMISSION_MODES)}")
            new, tasks = modes.PERMISSION_TO_CODE[permission_mode], None
        else:
            if session_mode not in modes.LEGACY_SESSION_MODES:
                raise ModeError("mode.invalid",
                                f"session_mode must be one of {', '.join(modes.LEGACY_SESSION_MODES)}")
            new, wf = modes.migrate(session_mode, "")
            tasks = (wf == "task") if new == "plan" else None
            if new == "plan":
                sess = self.get(sid)
                if sess.ws.mode not in ("worktree", "new"):
                    raise ModeError("mode.workspace", "Plan and Task modes need a git workspace (worktree or new)")
                if not openspec_init and not ospec.has_root(sess.ws.path):
                    raise ModeError("openspec.consent", "the project does not use OpenSpec yet: set openspec_init "
                                                        "to let the runner create openspec/ in it")
        out = await self.set_mode(sid, new, openspec_init, tasks, confirmed=confirmed)
        return {**out, "permission_mode": modes.CODE_TO_PERMISSION[out["code_mode"]],
                "permission_modes": [modes.CODE_TO_PERMISSION[m] for m in out.get("code_modes") or []]}

    def _perm_note(self, sess: Session) -> str:
        """The mode note in front of a prompt: always in Plan, and once after
        any switch (so the agent knows what changed)."""
        perm = modes.perm_of(sess)
        told = sess.meta.get("perm_told")
        if perm != "plan" and (told == perm or (told is None and perm == "ask")):
            return ""
        sess.meta["perm_told"] = perm
        return modes.PERM_NOTES[perm] + "\n\n"

    async def _emit_plan(self, sess: Session) -> None:
        self.save(sess)
        await self.emit(sess, {"type": "plan", "plan": sess.plan_public()})

    def _next_kind(self, sess: Session) -> str:
        """What a message does in this session: a plain prompt, or the next
        step of the plan pipeline."""
        if sess.session_mode not in modes.PLANNED:
            return "prompt"
        st = sess.plan.get("state")
        if st in (None, "archived", "rejected", "exploring"):
            return "explore"
        if st in ("proposed", "revising"):
            return "revise"
        if st == "verifying":
            return "verify"
        if st == "failed":
            return "fix"
        return "apply"                  # approved, applying, blocked

    async def review(self, sid: str, action: str, feedback: str = "") -> Dict[str, Any]:
        """The owner's review of a proposed plan: approve (→ apply), revise
        (feedback → the agent revises, still read-only) or reject."""
        sess = self.get(sid)
        if sess.session_mode != "plan":
            raise ModeError("plan.none", "this session is not in Plan mode", 409)
        if self._busy(sess):
            raise ModeError("plan.busy", "the plan is being worked on", 409)
        if sess.plan.get("state") != "proposed":
            raise ModeError("plan.state", f"the plan is {sess.plan.get('state') or 'not ready'}, not proposed", 409)
        if action == "revise":
            if not (feedback or "").strip():
                raise ModeError("plan.feedback", "tell the agent what to change")
            return await self.submit(sid, feedback.strip(), "prompt")
        if action == "reject":
            modes.transition(sess.plan, "rejected")
            sess.plan["current"] = None
            await self.emit(sess, {"type": "plan_review", "action": "reject", "feedback": _clip(feedback, 500)})
            await self._emit_plan(sess)
            return {"plan": sess.plan_public(False)}
        if action != "approve":
            raise ModeError("plan.action", "action must be approve, revise or reject")
        modes.transition(sess.plan, "approved")
        sess.plan["error"] = None
        await self.emit(sess, {"type": "plan_review", "action": "approve", "feedback": _clip(feedback, 500)})
        await self._emit_plan(sess)
        sess.abort_requested = False
        sess.status = "queued"
        sess.task_handle = asyncio.get_running_loop().create_task(self._run(sess, feedback.strip(), "apply"))
        return {"plan": sess.plan_public(False), "started": True}

    def plan_docs(self, sid: str) -> Dict[str, Any]:
        sess = self.get(sid)
        if sess.session_mode not in modes.PLANNED and not sess.plan.get("change"):
            raise ModeError("plan.none", "this session has no plan", 404)
        out = ospec.docs(sess.ws.path, sess.plan) if sess.plan.get("change") and os.path.isdir(sess.ws.path) \
            else {"change": None, "proposal": None, "design": None, "tasks": None, "specs": [], "tasks_list": []}
        out.pop("tasks_list", None)
        return {"plan": sess.plan_public(), "docs": out, "session_mode": sess.session_mode}
