# SPDX-License-Identifier: MPL-2.0
"""Direct exec, checks, forge access and finishing/deleting a session."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import uuid
from typing import Any, Dict, Optional

from . import forges, hostops, sandbox, workspace
from .session_common import (
    ModeError,
    _clip,
    summarize_args,
)
from .session_model import (
    Session,
)

log = logging.getLogger("code-runner.finish")


class FinishMixin:
    """Direct exec, checks, forge access and finishing/deleting a session."""

    @staticmethod
    def _mode_approval(mode: str, policy: bool = False) -> str:
        """The approval id of an action the mode approves by itself; code-hostd
        re-checks it against that mode's ask list (`hostd.handle`)."""
        from . import approval_policy
        # an administrator's Full-auto (explicit opt-in) is the one case the floor does not bind, on the server's own categories:
        # code-hostd is told with a distinct signed prefix, every other `fullauto:` id is floored there
        adm = approval_policy.current().admin
        if policy:
            # the person's own policy let it through: signed apart for an administrator (hostd refuses a member's `policy:` id on the
            # server's own categories and on what cannot be classified)
            pre = "policy-admin" if adm else "policy"
        else:
            pre = ("semiauto-admin" if adm else "semiauto") if mode != "full_auto" else ("fullauto-admin" if adm else "fullauto")
        return f"{pre}:{uuid.uuid4().hex[:16]}"

    # ── `!<command>`: the owner's own keystroke skips the phone wait (SPEC §27.10) ──
    async def direct_exec(self, sid: str, command: str, by: str) -> Dict[str, Any]:
        """`!<command>`, typed by the OWNER themselves in their own composer
        (CLI or app/web): the keystroke itself is the authorization, so this
        skips the ONE thing `_host`'s `op == "exec"` branch normally waits
        for — `_ask_owner`'s phone-approval future. Nothing else changes:
        - same capability gate as every other host action (`host_allowed`):
          a session with the server tools off refuses this exactly as it
          refuses `host_exec` (no new capability is created by `!`);
        - same hard refusals (`hostops.forbidden_reason`: ERI Code's own
          services, `/boot`, protected containers — these are not approval,
          they are sandboxing, and `!` is not a way around them);
        - same execution path (`_host_call`, so the same `code-hostd` broker,
          the same real host namespaces) and the same audit shape
          (`_auto_approved`'s `approval_resolved`/`step` events), with a
          `note` that names this specific trigger so an audit reader can
          always tell a `!` run apart from a read-only auto-approval or a
          real phone tap.

        Never reachable from the agent's own tool-call loop: there is no
        tool-call argument, policy verdict or mode setting that routes here
        — only this method, called only by the two API layers below, which
        is exactly why those two must independently re-prove `by` is this
        session's owner before calling it (SPEC §27.10's own trust
        boundary; this method re-checks the session-level facts it CAN see
        — owner match, no work space, host tools on — but it has no
        Principal of its own, so it cannot by itself tell an owner from a
        work-space member: that is the caller's job, done twice, once in
        brain-assist with the real Principal and once here against the
        session's own `owner` field, never trusting the first check alone)."""
        sess = self.get(sid)
        if (getattr(sess, "meta", None) or {}).get("space_id"):
            # Belt and suspenders: brain-assist's `require_owner` already
            # refuses every work-space Principal before this is ever called,
            # but a session is cheap to check again and the owner was
            # explicit (2026-11-12): never in a shared/work-space session,
            # full stop, not even for whoever is currently driving it.
            raise ModeError("code.direct_exec_space",
                            "the ! bypass is never available in a work space", 403)
        if str(by or "").strip().lower() != str(sess.owner or "").strip().lower():
            raise ModeError("code.direct_exec_owner",
                            "the ! bypass is only for this session's own owner", 403)
        if not self.host_allowed(sess):
            why = self.host_request_problem(sess)
            raise ModeError("code.direct_exec_host_off",
                            f"server tools are off in this session{f': {why}' if why else ''}; turn "
                            "them on first (enable_host_tools) — ! does not grant a new capability", 403)
        command = str(command or "")
        why = hostops.forbidden_reason(command)
        if why:
            raise ModeError("code.direct_exec_forbidden", why, 403)
        meta = {"session": str(getattr(sess, "id", "") or ""), "project": self.project_of(sess)}
        # A bare request id, like a real phone approval (`_ask_owner`'s `rid`) and
        # unlike the `auto:`/`semiauto:`/`fullauto:` prefixes: those exist so
        # code-hostd can re-check a classification the RUNNER made on its own
        # behalf (SPEC §27.7); here a human already authorized this exact
        # command by typing it, the same thing a phone tap certifies, so the
        # broker should trust it exactly as it trusts a phone approval — no
        # more, no less — and not re-run a classifier that has nothing to add.
        rid = uuid.uuid4().hex
        summary = summarize_args("host_exec", {"command": command})
        out = await self._host_call("execute", {"op": "exec", "command": command}, {**meta, "approval": rid}, signed=True)
        await self._auto_approved(sess, "host_exec", summary,
                                  "owner direct (!): the approval wait was skipped by the owner's "
                                  "own keystroke, not by a read-only classification",
                                  note="owner_direct")
        return out

    # ── review / end ────────────────────────────────────────────────────────
    async def run_check(self, sess: Session) -> Dict[str, Any]:
        if not sess.check:
            return {"ok": None}
        _, tc_args = await self._toolchains(sess)
        argv = sandbox.check_argv(self.s, sess.ws, sess.id, sess.check, toolchains=tc_args)
        sess.checking = True
        try:
            r = await sandbox.exec_cmd(argv, timeout=self.s.check_timeout_s)
        finally:
            sess.checking = False
        out = {"ok": r["rc"] == 0, "rc": r["rc"], "output": (r["out"] + r["err"])[-3000:]}
        ev: Dict[str, Any] = {"type": "check", **out, "command": str(sess.check)[:200]}
        try:
            # additive, for the agent ledger: which files the check ran against and their content fingerprints
            ev["files"] = await asyncio.to_thread(workspace.changed_blob_ids, sess.ws, 3)
        except Exception:  # noqa: BLE001 - a fingerprint never fails a check
            log.debug("session %s: no file fingerprints for the check event", sess.id, exc_info=True)
        await self.emit(sess, ev)
        return out

    async def _session_forge(self, sess: Session) -> "forges.Forge":
        """The forge of the session's PR: GitHub (`_github_forge`) when origin
        is on GitHub, else the Forgejo connection brain-assist matches to the
        repository's remotes — the owner's own for a personal session, the
        space's for a work session (SPEC §55, §97.4) — asked now, held for this
        one call. LookupError: no supported forge for this repository."""
        if await asyncio.to_thread(workspace.github_repo, sess.ws) is not None:
            return await self._github_forge(sess)
        remotes = await asyncio.to_thread(workspace.remotes, sess.ws.repo or "")
        d = await forges.forge_token(self.s.assist_url, self.s.token, sess.id, remotes) if remotes else None
        if not d:
            raise LookupError("the repository's origin is not on GitHub and matches no Forgejo connection "
                              "of this session")
        return forges.from_dict(d)

    async def _github_forge(self, sess: Session) -> "forges.Forge":
        """GitHub when brain-assist sends no connection: the install's GitHub
        App first — a token for this one repository, asked right now and held
        for this one call (SPEC §88) — or a saved GitHub connection from the
        session owner/space, or the runner's own token (`CODE_GITHUB_TOKEN_FILE`,
        older setups)."""
        if not (self.s.github_token or (self.s.assist_url and self.s.token)):
            raise ValueError("no forge connection given and no GitHub App or token configured on the runner")
        gh = await asyncio.to_thread(workspace.github_repo, sess.ws)
        if gh is None:
            raise ValueError("the repository's origin is not a GitHub repository")
        token = await forges.github_app_token(self.s.assist_url, self.s.token, sess.id, gh[0], gh[1]) \
            or self.s.github_token
        if not token:
            raise ValueError(f"no GitHub credentials for {gh[0]}/{gh[1]}: add a GitHub connection in "
                             "Settings → GitHub e Forgejo (or install the GitHub App)")
        return forges.Forge(provider="github", api_url=self.s.github_api, git_url="https://github.com",
                            token=token, username="x-access-token", owner=gh[0], repo=gh[1])

    async def finish(self, sid: str, action: str, message: str = "",
                     keep_worktree: bool = False, pr_title: str = "", pr_body: str = "",
                     forge: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """keep | discard | pr (worktree: push the branch + draft PR) |
        publish (new: create the remote repo, push `main`, set `origin`).
        `forge` (pr/publish) carries a token for THIS call only (see forges.py)."""
        sess = self.get(sid)
        if sess.task_handle is not None and not sess.task_handle.done():
            raise RuntimeError("session is running: abort it first")
        if sess.status in ("finished", "discarded"):
            raise RuntimeError("session already closed")
        ws = sess.ws
        out: Dict[str, Any] = {"action": action, "branch": ws.branch}
        if forge:
            self._note_author(sess, forge.get("author"))
        if ws.extra.get("parked") and action != "discard":
            await asyncio.to_thread(workspace.restore_worktree, ws, self.s)
        try:
            # what the session changed, for the end-of-session summary (P3)
            out["files"] = (await asyncio.to_thread(workspace.diff, ws, 1))["files"][:50] \
                if os.path.isdir(ws.path) else []
        except Exception:  # noqa: BLE001
            out["files"] = []
        msg = message or f"ERI Code: {_clip(sess.task, 72)}"
        wip: Dict[str, Any] = {}
        if action == "discard":
            if ws.extra.get("parked"):
                await asyncio.to_thread(workspace.remove_worktree, ws, True)
            else:
                await asyncio.to_thread(workspace.discard, ws)
            sess.status = "discarded"
        elif action == "keep":
            out["commit"] = await asyncio.to_thread(workspace.commit_all, ws, msg, self.s,
                                                  self._author(sess), wip)
            if ws.mode == "worktree" and not keep_worktree and not self._left_out(out, wip):
                await asyncio.to_thread(workspace.remove_worktree, ws, False)
            sess.status = "finished"
        elif action == "pr":
            if ws.mode != "worktree":
                raise ValueError("draft PRs are available for worktree sessions only")
            f = forges.from_dict(forge) if forge else await self._github_forge(sess)
            if not (f.owner and f.repo):
                raise ValueError("the target repository (owner/repo) is missing")
            out["commit"] = await asyncio.to_thread(workspace.commit_all, ws, msg, self.s,
                                                  self._author(sess), wip)
            title, body = pr_title or msg, pr_body or sess.last_text
            await asyncio.to_thread(workspace.privacy_check_text, ws, title, body)
            await asyncio.to_thread(workspace.push_branch, ws, f)
            try:
                out["pr_url"] = await forges.open_pr(f, ws.branch or "", ws.extra.get("base_branch") or "main",
                                                     title, body)
            except forges.ForgeError as e:
                raise RuntimeError(str(e)) from None
            out["provider"], out["repo"] = f.provider, f"{f.owner}/{f.repo}"
            sess.pr_url = out["pr_url"]
            if not keep_worktree and not self._left_out(out, wip):
                await asyncio.to_thread(workspace.remove_worktree, ws, False)
            sess.status = "finished"
        elif action == "publish":
            if ws.mode != "new":
                raise ValueError("publishing to a new repository is for new projects only")
            f = forges.from_dict(forge)
            if f is None or not f.repo:
                raise ValueError("publish needs a forge connection and a repository name")
            out["commit"] = await asyncio.to_thread(workspace.commit_all, ws, msg, self.s,
                                                  self._author(sess), wip)
            if self._left_out(out, wip):
                out.pop("worktree_kept", None)       # a new project's folder always stays
            try:
                made = await forges.create_repo(f, sess.title)
            except forges.ForgeError as e:
                raise RuntimeError(str(e)) from None
            await asyncio.to_thread(workspace.push, ws, f, "HEAD:refs/heads/main")
            await asyncio.to_thread(workspace.set_origin, ws, f.repo_public_url())
            ws.extra["remotes"] = [{"name": "origin", "url": f.repo_public_url()}]
            out.update(provider=f.provider, repo=made["full_name"], repo_url=made["html_url"],
                       private=made["private"])
            sess.pr_url = made["html_url"] or None
            sess.status = "finished"
        else:
            raise ValueError("action must be keep, discard, pr or publish")
        sess.commit = out.get("commit")
        self.save(sess)
        await self.emit(sess, {"type": "finished", **out})
        return out

    async def delete(self, sid: str) -> None:
        sess = self.get(sid)
        if sess.task_handle is not None and not sess.task_handle.done():
            raise RuntimeError("session is running")
        if sess.status not in ("finished", "discarded"):
            if sess.ws.mode == "direct":
                # deleting the record must never revert (or orphan) in-place edits
                raise RuntimeError("finish a direct session (keep or discard) before deleting it")
            await asyncio.to_thread(workspace.discard, sess.ws)
        shutil.rmtree(self._dir(sid), ignore_errors=True)
        self.sessions.pop(sid, None)
