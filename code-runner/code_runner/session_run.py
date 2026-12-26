# SPDX-License-Identifier: MPL-2.0
"""Submitting prompts and the run driver (engine start, context prompt, the run loop)."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from . import engine as engines
from . import freeze
from . import gateway, maps_auto, mcp_ctl, modes, sandbox, tokens, toolchains, workspace
from . import openspec as ospec
from .session_common import (
    CONTEXT_HEAD,
    CONTEXT_TAIL,
    EXECUTE_TEXT,
    OUTCOME_CODES,
    PLAN_PREFIX,
    _clip,
    advisor_of,
    log,
    no_answer_reason,
    no_answer_text,
)
from .engine_config import (
    _extra_files,
    _mcp_config,
    model_routes,
    registry_config,
)
from .session_kids import kid_engine_args
from .session_model import (
    Session,
)


class RunMixin:
    """Submitting prompts and the run driver (engine start, context prompt, the run loop)."""

    # ── messages ────────────────────────────────────────────────────────────
    async def submit(self, sid: str, text: str, delivery: str = "prompt", context: str = "",
                     context_info: Optional[Dict[str, Any]] = None,
                     attachments: Optional[List[str]] = None, driver: str = "",
                     driver_manager: Optional[bool] = None,
                     context_policy: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        sess = self.get(sid)
        if sess.status in ("finished", "discarded"):
            raise RuntimeError("session is closed")
        self.set_context_policy(sess, context_policy)
        if driver:
            self.set_driver(sess, driver, driver_manager)
        atts = self._attachment_info(sess, attachments or [])
        vision = self._model_sees(sess)
        note = self._attachment_note(atts, vision=vision)
        full = f"{text}\n{note}" if note else text
        # the images reach the model directly (SPEC), the same way whether this is
        # the first message of the task, a queued one, or a follow-up/steer sent
        # while the agent is already mid-task
        images = self._attachment_images(sess, atts) if vision else []
        if not sess.task:
            await self._first_message(sess, text, context, context_info)
        ev: Dict[str, Any] = {"type": "user_message", "text": text, "delivery": delivery}
        if atts:
            ev["attachments"] = atts
        await self.emit(sess, ev)
        running = sess.task_handle is not None and not sess.task_handle.done()
        if running and sess.eng is not None and sess.status == "running":
            if delivery == "steer":
                await sess.eng.steer(full, images=images)
            else:
                await sess.eng.follow_up(full, images=images)
            return {"queued": False, "delivered": delivery}
        if running:
            sess.queued_texts.append(full)
            sess.queued_images.append(images)
            return {"queued": True}
        sess.abort_requested = False
        kind = self._next_kind(sess)
        sess.task_handle = asyncio.get_running_loop().create_task(self._run(sess, full, kind, images))
        return {"queued": False, "started": True, **({"kind": kind} if kind != "prompt" else {})}

    async def _first_message(self, sess: Session, text: str, context: str,
                             context_info: Optional[Dict[str, Any]]) -> None:
        """SPEC §28.5: the first message of a session created without a task
        becomes its task (and title, if none), with the project context
        brain-assist computed for it — prepended to this first prompt as usual."""
        sess.task = text.strip()
        if not sess.title:
            sess.title = _clip(sess.task, 80)
        ctx = (context or "").strip()[:self.s.context_chars]
        if ctx and sess.runs == 0:
            os.makedirs(self._dir(sess.id), exist_ok=True)
            with open(os.path.join(self._dir(sess.id), "context.md"), "w", encoding="utf-8") as f:
                f.write(ctx)
            sess.context_info = {**(context_info or {}), "chars": len(ctx)}
            await self.emit(sess, {"type": "context", **sess.context_info})
        self.save(sess)

    async def abort(self, sid: str) -> Dict[str, Any]:
        sess = self.get(sid)
        sess.abort_requested = True
        sess.queued_texts.clear()
        sess.queued_images.clear()
        for rid, fut in list(sess.pending.items()):
            if not fut.done():
                fut.set_result({"approved": False, "reason": "session aborted"})
        for kid in list(self._kids_live(sess)):          # SPEC §779 (F3): the board's children stop with the session
            await self._kid_cancel(sess, kid, "abort")
        if sess.eng is not None:
            try:
                await sess.eng.abort()
            except Exception:  # noqa: BLE001
                pass
        elif sess.task_handle is not None and not sess.task_handle.done():
            sess.task_handle.cancel()
        return {"aborting": True}

    async def resolve_approval(self, sid: str, rid: str, approved: bool, reason: str = "",
                               remember: bool = False, by: str = "", retry_after_s: float = 0.0) -> bool:
        """`remember`: approve also the later requests of the same rule + path
        in this session (only when the request offered it, SPEC §97.5) — or,
        on a request of the exfiltration guard, internet for the rest of the
        session (SPEC §138.2). `by`: who decided (recorded with the grant)."""
        sess = self.get(sid)
        fut = sess.pending.get(rid)
        if fut is None or fut.done():
            return False
        fut.set_result({"approved": bool(approved), "reason": reason, "by": str(by or "")[:100],
                        "retry_after_s": max(0.0, float(retry_after_s or 0)),
                        "remember": bool(remember and (sess.pending_info.get(rid) or {}).get("remember"))})
        return True

    def _gateway_token(self, sid: str, ttl: float, kid: bool) -> str:
        """The run's token for the egress gateway ('' when the regime is off, for a board child, or without a key).
        `CODE_GATEWAY_TOKEN_TTL_S` shortens it (a token cannot be replaced in a running container: keep it at least
        as long as the longest run you allow); `CODE_GATEWAY_BIND_PEER` ties it to the first address that uses it."""
        if kid or not sandbox.gateway_on(self.s) or len(self.s.gateway_key) < 32:
            return ""
        short = self.s.gateway_token_ttl_s
        return gateway.mint_token(self.s.gateway_key, sid, min(ttl, short) if short > 0 else ttl,
                                  bind=self.s.gateway_bind_peer)

    @staticmethod
    def is_untrusted(sess: Session) -> bool:
        """An `untrusted` session (meta flag set by whoever creates it, e.g. a run that reproduces an issue written
        by a stranger): it gets NO `mcp` claim, no `brain` claim, no `scope` and no MCP config, so neither the Coding
        MCP nor the Brain MCP can be reached from its sandbox, whatever the global settings say."""
        return bool((sess.meta or {}).get("untrusted"))

    def _sandbox_brain(self, sess: Session, kid: bool) -> bool:
        """May this run's sandbox use the Brain MCP (personal data)? Never a board child; else the default (flag on) or
        a session of a host project, which is outside the sandbox by design."""
        if kid or not self.s.mcp_brain_url:
            return False
        return bool(self.s.brain_mcp_in_sandbox or self.host_always(sess))

    def _coding_scope(self, sess: Session, kid: bool) -> Optional[List[str]]:
        """Project slugs the Coding MCP may be asked about in this run (None = the claim is not written). A host
        project's session is outside the sandbox by design: `*`. Without a known project nothing is allowed."""
        if not self.s.coding_scope:
            return None
        if not kid and self.host_always(sess):
            return ["*"]
        name = self.project_of(sess)
        return [name] if name else []

    # ── the run loop ────────────────────────────────────────────────────────
    async def _docker_engine(self, sess: Session, run_no: int, model: str):
        cls = engines.engine_class(sess.engine)
        # SPEC §779 (F3): a board child gets a bare engine: no MCP, GitHub identity, registries, advisor, extra
        # files, skills, toolchains, maps or tool set of the session (`kid_engine_args`); the sandbox is the same
        kid = str(sess.meta.get("kid_kind") or "") if sess.meta.get("child_of") else ""
        agent_dir = os.path.join(self._dir(sess.id), "agent")
        os.makedirs(agent_dir, exist_ok=True)
        ttl = self.s.wall_s + self.s.approval_timeout_s * 4 + 300
        if sess.session_mode in modes.PLANNED:
            # a plan run feeds several prompts (one per task) to one container
            ttl += self.s.wall_s * min(self.s.plan_max_tasks, 30)
        registries = modes.perm_of(sess) in modes.AUTO_PERMS and self.s.auto_registry_egress and not kid
        full_access = bool(self.s.full_access) and not kid
        untrusted = self.is_untrusted(sess)
        remote_mcp = full_access and not untrusted and bool(self.s.mcp_brain_url or self.s.mcp_coding_url)
        # SPEC §193: the advisor's API model is one more model of THIS run (the egress lets it through, Pi
        # lists it); the session's own list — executor, planner — is untouched
        adv = None if kid else advisor_of(sess)
        run_models = engines.apply_policy(sess.models, sess.meta.get("context_policy"))
        if adv and adv["spec"]["id"] not in {m["id"] for m in run_models}:
            run_models.append(adv["spec"])
        # the Brain MCP holds personal data: a sandbox session gets it only if CODE_BRAIN_MCP_IN_SANDBOX (default) or
        # it is a session of a host project; otherwise neither the config nor the token carries it
        brain = self._sandbox_brain(sess, bool(kid) or untrusted)
        cscope = self._coding_scope(sess, bool(kid)) if remote_mcp else None
        guarded = remote_mcp and mcp_ctl.active(self.s)
        tok = tokens.mint(self.s.egress_key, sess.id, [m["id"] for m in run_models], ttl,
                          registries=registries, mcp=remote_mcp and not guarded, brain=brain and remote_mcp and not guarded,
                          scope=None if guarded else cscope, routes=model_routes(run_models))
        mcp_tok = tok
        sess.mcp_sid = ""
        if guarded:
            # egress MCP guard: the MCP token is its own, tied to this run, short-lived if configured, bound to one
            # network peer and revoked when the run ends; the LLM token carries no MCP right
            sess.mcp_sid = f"{sess.id}.m{uuid.uuid4().hex[:8]}"
            mcp_ttl = min(ttl, self.s.mcp_token_ttl_s) if self.s.mcp_token_ttl_s > 0 else ttl
            mcp_tok = tokens.mint(self.s.egress_key, sess.mcp_sid, [], mcp_ttl, mcp=True, bind=True,
                                  brain=brain, scope=cscope)
        # egress gateway regime: the session's token for the gateway (its own key; none for children, which get no
        # internet at all on that network)
        gw_tok = self._gateway_token(sess.id, ttl, bool(kid))
        sess.egress_tok = tok          # the activity follower reads THIS session only (§90)
        # full access (SPEC §83): git identity and the MCP servers of the
        # session, written into the per-session agent dir. NO credential goes
        # there: GitHub pushes run in the runner (`_runner_push`), the MCP
        # bearer is added by the egress proxy.
        github = mcp = None
        extra_files = {} if kid else _extra_files(self.s.pi_extra_dir)
        if full_access:
            github = {"user_name": self.s.github_user_name, "user_email": self.s.github_user_email}
            if not untrusted:
                mcp = _mcp_config(self.s, sandbox.egress_url_for(self.s), mcp_tok, brain=brain)
        files = dict(cls.config_files(run_models, sandbox.egress_url_for(self.s), tok, model,
                                       github=github, mcp=mcp, extra_files=extra_files, advisor=adv,
                                       # SPEC §203: the extension must outwait the runner's approval
                                       offer_timeout_s=self.s.approval_timeout_s + 20))
        for name in ("pip.conf", "npmrc", "advisor.json"):
            stale = os.path.join(agent_dir, name)
            if os.path.exists(stale):
                os.remove(stale)
        if registries:
            files.update(registry_config(sandbox.egress_url_for(self.s), tok))
        for name, content in files.items():
            p = os.path.join(agent_dir, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(content)
            os.chmod(p, 0o600)
        workspace.chown_tree(agent_dir, self.s)
        has_skills = os.path.isfile(os.path.join(agent_dir, engines.SKILLS_SUBDIR, "INDEX.md"))
        has_always = os.path.isfile(os.path.join(agent_dir, engines.SKILLS_SUBDIR, engines.SKILLS_ALWAYS))
        if kid:
            tc_view, tc_args = None, []
            command = cls.command(model, sess.id, reply_language=self.s.reply_language, **kid_engine_args(kid))
        else:
            tc_view, tc_args = await self._toolchains(sess)
            # SPEC §181.15: the project's code map, read-only at /eri/maps (a work
            # session: the person driving it has the code permission)
            tc_args = list(tc_args) + await asyncio.to_thread(maps_auto.session_mounts, sess.meta, self.s)
            command = cls.command(model, sess.id, reply_language=self.s.reply_language,
                                  host_tools=self.host_allowed(sess),
                                  host_request=(not self.host_allowed(sess)
                                                and not self.host_request_problem(sess)),
                                  skills_dir=(f"{sandbox.AGENT_DIR}/{engines.SKILLS_SUBDIR}"
                                              if has_skills else ""),
                                  full_access=self.s.full_access,
                                  skills_always=has_always,
                                  toolchains_note=toolchains.note(tc_view) if tc_view else "",
                                  advisor=bool(adv),
                                  # the extension tools of the session: the board's and, when on, the project-secret pair
                                  board=engines.board_tools(self.s.board_enabled, self.s.board_model_plan)
                                  + engines.secret_tools(self.s.project_secrets))
        argv = sandbox.engine_argv(self.s, sess.ws, sess.id, run_no, agent_dir, command,
                                   registries=registries, full_access=full_access,
                                   toolchains=tc_args, gateway_token=gw_tok)
        cname = sandbox.container_name(sess.id, run_no)
        pipe = sandbox.Pipe(argv, cname)
        await pipe.start()
        # host-side git calls during the turn freeze this container (see freeze.py)
        freeze.register(cname, [sess.ws.path, sess.ws.repo, sess.ws.admin_dir])
        return cls(pipe)

    async def _toolchain_misses(self, sess: Session, command: str, output: str) -> None:
        """SPEC §135.5: what a bash step had to download (or could not find):
        a `toolchain_miss` event + the operator's log, once per session."""
        try:
            found = toolchains.misses(command, output)
        except Exception:  # noqa: BLE001 - a heuristic must never break the run
            log.exception("toolchain misses")
            return
        seen = sess.meta.setdefault("toolchain_misses", [])
        new = [m for m in found if f"{m[0]}|{m[1]}" not in seen][:max(0, toolchains.MAX_MISSES - len(seen))]
        if not new:
            return
        seen.extend(f"{t}|{i}" for t, i in new)
        await asyncio.to_thread(toolchains.record_misses, self.s, sess.id, new)
        for tool, item in new:
            await self.emit(sess, {"type": "toolchain_miss", "tool": tool, "item": item})

    async def _toolchains(self, sess: Session):
        """SPEC §135: (view, docker flags) of the shared read-only toolchains,
        (None, []) when the operator has not set them up. A failure to prepare
        the per-session cache never blocks the session: it starts without."""
        tc = toolchains.view(self.s)
        if tc is None:
            return None, []
        cache = os.path.join(self._dir(sess.id), "cache")
        try:
            await asyncio.to_thread(toolchains.prepare_cache, self.s, tc, cache)
            return tc, toolchains.docker_args(self.s, tc, self.s.host_path(cache))
        except (OSError, ValueError) as e:
            log.warning("session %s: toolchains off for this run: %s", sess.id, e)
            return None, []

    async def _docker_openspec(self, sess: Session, args: List[str]) -> Dict[str, Any]:
        argv = sandbox.check_argv(self.s, sess.ws, sess.id, ospec.command(args), name="openspec")
        sess.checking = True
        try:
            return await sandbox.exec_cmd(argv, timeout=self.s.openspec_timeout_s)
        finally:
            sess.checking = False

    def _context_prompt(self, sess: Session, text: str) -> str:
        """The first prompt carries the project context block (brain-assist
        precomputed it: past sessions, code graph, lessons) and, when the
        project uses OpenSpec, the index of its specs (every mode). Never shown
        as a user message; read once, from the session dir."""
        try:
            with open(os.path.join(self._dir(sess.id), "context.md"), encoding="utf-8") as f:
                ctx = f.read().strip()
        except OSError:
            ctx = ""
        specs, n = ("", 0)
        try:
            specs, n = modes.specs_context(sess.ws.path)
        except OSError:
            pass
        if n:
            sess.context_info = {**sess.context_info, "specs": n}
        try:
            # SPEC §181.15: one line about the project's code map, when it has one
            cmap = maps_auto.context_line(sess.meta, sess.ws.repo or sess.ws.path, self.s)
        except Exception:  # noqa: BLE001 - the context never fails a run
            cmap = ""
        if cmap:
            sess.context_info = {**sess.context_info, "code_map": True}
        ctx = "\n\n".join(x for x in (ctx, specs.strip(), cmap) if x)
        return f"{CONTEXT_HEAD}{ctx}{CONTEXT_TAIL}{text}" if ctx else text

    async def _prepare_start(self, sess: Session) -> None:
        """Before an engine container starts (holding the slot): the sandbox
        network has the right egress posture for the regime (internal by
        default, NOT internal in full access, SPEC §83), the disk has room,
        the worktree is there."""
        if self.s.engine == "pi" and self.engine_factory == self._docker_engine:
            ok = await sandbox.network_ok(self.s)
            if ok is not True:
                if sandbox.gateway_on(self.s):
                    # fail closed: never fall back to the open network
                    sess.error_code = "sandbox.network"      # the apps' existing «sandbox network» message
                    raise RuntimeError(f"egress gateway regime: network {self.s.gateway_network!r} must exist and "
                                       "be internal, the gateway must be healthy and its key set: refusing to start")
                sess.error_code = "sandbox.network"
                want = "internal" if not self.s.full_access else "not internal"
                raise RuntimeError(f"sandbox network {self.s.sandbox_network!r} is not {want} "
                                   f"for this regime: refusing to start "
                                   f"(egress would be {'open' if not self.s.full_access else 'closed'})")
        try:
            await asyncio.to_thread(workspace.ensure_disk, self.s)
        except workspace.DiskLow:
            sess.error_code = "disk.low"
            raise
        if sess.ws.extra.get("parked"):
            await asyncio.to_thread(workspace.restore_worktree, sess.ws, self.s)
            self.save(sess)
            await self.emit(sess, {"type": "workspace", "state": "restored"})
        if not os.path.isdir(sess.ws.path):
            sess.error_code = "workspace.missing"
            raise RuntimeError("the session folder no longer exists")
        await asyncio.to_thread(workspace.exclude_uploads, sess.ws, self.s)    # SPEC §124.2, every run

    async def _run(self, sess: Session, text: str, kind: Optional[str] = None,
                   images: Optional[List[Dict[str, str]]] = None) -> None:
        outcome = "error"
        sess.loop.reset()
        sess.error = None
        sess.error_code = None
        # SPEC §146: `done.text` is THIS run's answer, never the previous one's
        sess.meta["run_text"] = ""
        sess.meta.pop("run_compaction_error", None)
        more = False
        kind = kind or self._next_kind(sess)
        try:
            async def waiting(pos: int) -> None:
                q = {"position": pos, "length": self.slot.length()}
                if sess.status == "queued" and sess.queue == q:
                    return                      # nothing changed: no duplicate event
                sess.queue = q
                await self.set_status(sess, "queued", **q)
                await self.set_activity(sess, "queued", **q, ahead=self._ahead(sess))

            await self.slot.acquire(sess.id, waiting)
            sess.queue = None
            try:
                await self._prepare_start(sess)
                sess.runs += 1
                first = sess.runs == 1
                wrap = (lambda t: self._context_prompt(sess, t)) if first else (lambda t: t)
                phases: List[tuple] = []
                if kind == "prompt":
                    text = self._perm_note(sess) + wrap(text)
                    # the submitted images belong to whichever phase actually carries
                    # the user's own text (the plan phase, when there is a planner —
                    # EXECUTE_TEXT is a fixed instruction, not the user's message)
                    phases = [(sess.model, text, "execute", images)]
                    if sess.planner_model and first:
                        phases = [(sess.planner_model, PLAN_PREFIX + text, "plan", images),
                                  (sess.model, EXECUTE_TEXT, "execute", None)]
                    first_model = phases[0][0]
                else:
                    first_model = await self._plan_prepare(sess, kind, text)
                sess.prompt_t0, sess.prompt_paused, sess.prompt_calls = time.monotonic(), 0.0, 0
                self._reset_prompt_limits(sess)
                await self.set_status(sess, "running")
                await self.set_activity(sess, "starting")
                try:
                    sess.eng = await self.engine_factory(sess, sess.runs, first_model)
                except Exception:
                    sess.error_code = sess.error_code or "sandbox.start"
                    raise
                self._follow_llm(sess)
                sess.current_model = first_model
                try:
                    if kind == "prompt":
                        for model, prompt, phase, phase_images in phases:
                            outcome = await self._phase(sess, model, prompt, phase, phase_images)
                            if outcome != "ok":
                                break
                            # queued follow-ups run in this container, unless another
                            # session waits for the slot: then they queue again (fairness)
                            while sess.queued_texts and outcome == "ok" and not self.slot.length():
                                qtext = sess.queued_texts.pop(0)
                                qimages = sess.queued_images.pop(0) if sess.queued_images else None
                                outcome = await self._phase(sess, sess.current_model or sess.model,
                                                            qtext, "execute", qimages)
                    else:
                        outcome = await self._drive_plan(sess, text, kind, wrap)
                finally:
                    self._unfollow_llm(sess)
                    eng, sess.eng = sess.eng, None
                    stop = getattr(getattr(eng, "pipe", None), "stop", None)
                    if stop is not None:
                        await stop(self.s)
                    if sess.mcp_sid:
                        await mcp_ctl.revoke(self.s, sess.mcp_sid)
                        sess.mcp_sid = ""
            finally:
                await self.slot.release(sess.id)
        except asyncio.CancelledError:
            outcome = "aborted"
        except Exception as e:  # noqa: BLE001 - the outcome must reach the client
            log.exception("session %s: run failed", sess.id)
            sess.error = f"{type(e).__name__}: {str(e)[:300]}"
            outcome = "error"
        # check if this abort was user-initiated (not a timeout/stall), and clear error if so
        by_user = outcome == "aborted" and sess.abort_requested
        if by_user:
            sess.error = None
            sess.error_code = None
        sess.last_outcome = outcome
        if kind == "board":
            self.board_after_run(sess)              # SPEC §779: a run that died never leaves the board «running»
        elapsed = sess.elapsed()
        sess.prompt_t0 = None
        sess.meta.pop("phase", None)
        if outcome != "ok":
            sess.error_code = sess.error_code or OUTCOME_CODES.get(outcome) or (
                "error" if outcome == "error" else None)
        files: List[Dict[str, Any]] = []
        try:
            if os.path.isdir(sess.ws.path):
                files = (await asyncio.to_thread(workspace.diff, sess.ws, 1))["files"]
        except Exception:  # noqa: BLE001
            log.exception("session %s: diff after run", sess.id)
        if sess.check and outcome == "ok" and kind == "prompt":
            await self.run_check(sess)         # plan/task: the check is part of the verify step
        # SPEC §203: the person said yes to the crash offer: this run ended, the next one starts by itself, now
        # with the advisor (a new engine process: tools, models and egress token are fixed per run)
        resume = str(sess.meta.pop("advisor_resume", "") or "")
        if not (outcome == "ok" and not sess.abort_requested and advisor_of(sess) is not None):
            resume = ""
        more = (bool(sess.queued_texts) or bool(resume)) and outcome == "ok" and not sess.abort_requested
        sess.status = "idle"
        self.save(sess)
        extra: Dict[str, Any] = {}
        if outcome != "ok":
            if sess.error:
                extra["error"] = sess.error
            if sess.error_code:
                extra["error_code"] = sess.error_code
        if more:
            extra["more"] = True
        if sess.session_mode in modes.PLANNED:
            extra["plan"] = sess.plan_public(False)
        if modes.perm_of(sess) in modes.AUTO_PERMS:
            extra["auto"] = {"caps": dict(sess.auto.get("caps") or {}), "used": dict(sess.auto.get("used") or {})}
        if sess.meta.get("risky_run"):
            # SPEC §25.22: the end-of-run summary of the risky actions that ran
            extra["risky"] = list(sess.meta["risky_run"])[-50:]
        if by_user:
            await self.emit(sess, {"type": "stopped", "by": "user"})
        answer = sess.meta.get("run_text") or ""
        if not answer:
            # SPEC §146: no new assistant text in this run: say why instead of
            # replaying the previous run's answer
            why = no_answer_reason(outcome, sess.error, sess.error_code, sess.meta.get("run_compaction_error"),
                                   by_user)
            extra["no_answer"] = why
            answer = no_answer_text(why)
        await self.emit(sess, {"type": "done", "status": outcome, "text": answer[:4000],
                               "files": files, "usage": dict(sess.usage),
                               "usage_by_model": {k: dict(v) for k, v in sess.usage_by_model.items()},
                               "elapsed_s": round(elapsed, 1), **({"stopped_by": "user", **extra} if by_user else extra)})
        await self.emit(sess, {"type": "status", "status": "idle"})
        await self.set_activity(sess, "idle")
        if more:
            # the follow-ups that yielded the slot: one new run, back in the queue
            nxt = "\n\n".join(([resume] if resume else []) + sess.queued_texts)
            nxt_images = [img for imgs in sess.queued_images for img in imgs]
            sess.queued_texts.clear()
            sess.queued_images.clear()
            sess.status = "queued"
            sess.task_handle = asyncio.get_running_loop().create_task(
                self._run(sess, nxt, images=nxt_images or None))
