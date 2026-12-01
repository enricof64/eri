# SPDX-License-Identifier: AGPL-3.0-only
"""Runner-side commit and push (author resolution, WIP notes)."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from . import autorules
from . import forges, workspace
from .session_common import (
    _clip,
    log,
)
from .session_model import (
    Session,
)


class CommitMixin:
    """Runner-side commit and push (author resolution, WIP notes)."""

    async def _runner_commit(self, sess: Session, req: "autorules.CommitRequest",
                             summary: str) -> Dict[str, Any]:
        """The agent's `git add` / `git commit` in a worktree session, performed
        HERE (SPEC §83.3): local, on the session branch only, with the agent's
        message, so no approval in any mode but Plan. A lone `git add` only
        records what the next commit stages. The agent's command does not run
        (the answer is a block whose reason reports the outcome)."""
        if req.kind == "add":
            pend = sess.meta.get("pending_add") or {"stage": "", "paths": []}
            if req.stage == "all" or pend["stage"] == "all":
                pend = {"stage": "all", "paths": []}
            elif req.stage == "update" and pend["stage"] in ("", "update"):
                pend = {"stage": "update", "paths": []}
            else:
                pend = {"stage": "paths", "paths": list(dict.fromkeys(pend["paths"] + list(req.paths)))}
            sess.meta["pending_add"] = pend
            self.save(sess)
            return {"allow": False, "reason": (
                "Noted by the runner: the sandbox cannot write this worktree's git index, so these files "
                "are staged when you run `git commit -m \"<subject>\"` (the runner performs the commit). "
                "Nothing else to do for `git add`.")}
        stage, paths = req.stage, list(req.paths)
        if stage == "default":
            pend = sess.meta.get("pending_add") or {}
            stage, paths = (pend.get("stage") or "all"), list(pend.get("paths") or [])
        crep: Dict[str, Any] = {}
        try:
            author = await self._resolve_author(sess)
            sha, n = await asyncio.to_thread(workspace.commit_staged, sess.ws, req.message, stage, paths, self.s,
                                             (), author, crep)
        except Exception as e:  # noqa: BLE001 - reported to the agent
            return {"allow": False, "reason": f"The runner could not commit: {str(e)[:600]}. Nothing was "
                                              "committed; fix the cause (or the message) and commit again."}
        sess.meta.pop("pending_add", None)
        self.save(sess)
        if not sha:
            return {"allow": False, "reason": "Nothing to commit: no changes to stage. Do not retry."}
        await self._auto_approved(sess, "bash", summary, "git commit (performed by the runner)")
        return {"allow": False, "reason": (
            f"Done by the runner: committed {sha[:7]} \"{_clip(req.subject, 100)}\" ({n} file"
            f"{'' if n == 1 else 's'}) on branch {sess.ws.branch}. Do not run this commit again."
            + (f" {workspace.skip_summary(crep['skipped'])}: toolchains, build outputs, binaries and big files "
               "stay out of git (on disk); publish one by its exact path if it belongs to the repository."
               if crep.get("skipped") else ""))}

    def _note_author(self, sess: Session, a: Any) -> None:
        """Keep the commit author brain-assist sent for this session (SPEC §124.4)."""
        got = forges.clean_author(a)
        if got and list(got) != (sess.meta.get("author") or []):
            sess.meta["author"] = list(got)
            self.save(sess)

    def _author(self, sess: Session) -> Optional[tuple]:
        """The author of the session's commits (SPEC §124.4): the identity of
        the person's forge connection (sent by brain-assist with a token), else
        CODE_COMMIT_AUTHOR, else CODE_GITHUB_USER_NAME/EMAIL, else None (the
        runner's CODE_GIT_NAME/EMAIL). Never an AI attribution."""
        meta = getattr(sess, "meta", None) or {}
        if forges.AUTHORS.get(sess.id):
            self._note_author(sess, dict(zip(("name", "email"), forges.AUTHORS[sess.id])))
            meta = sess.meta
        a = meta.get("author")
        if isinstance(a, (list, tuple)) and len(a) == 2 and a[0] and a[1]:
            return (str(a[0]), str(a[1]))
        return (forges.clean_author(self.s.commit_author)
                or forges.clean_author({"name": self.s.github_user_name, "email": self.s.github_user_email}))

    async def _resolve_author(self, sess: Session) -> Optional[tuple]:
        """`_author`, asking brain-assist once per session for the person's
        identity when none is known yet (the same call as a push's token:
        nothing is pushed, the token is dropped at once)."""
        if not (sess.meta.get("author") or forges.AUTHORS.get(sess.id) or sess.meta.get("author_asked")) \
                and sess.ws.mode == "worktree" and self.s.assist_url and self.s.token:
            sess.meta["author_asked"] = True
            try:
                await self._session_forge(sess)
            except Exception as e:  # noqa: BLE001 - best effort: the fallback identity is used
                log.info("session %s: no forge identity for the commit author (%s)", sess.id, type(e).__name__)
        return self._author(sess)

    async def _push_session(self, sess: Session, f: "forges.Forge", branch: str = "",
                            force: bool = False) -> tuple:
        """Push HEAD to `branch` (default: the session branch; SPEC §25.22 —
        `workspace.push_to`, a force push saves the remote branch first). A
        worktree still holding uncommitted changes is committed first as
        `WIP: <session title>` (a fallback: the agent should have committed
        with its own message), without toolchains, build outputs, binaries
        and big files; a WIP above the totals is not made and what is already
        committed is pushed (SPEC §136). (the WIP sha or None, push_to's
        result + `wip`: the commit_all report)."""
        sha = None
        rep: Dict[str, Any] = {}
        if sess.ws.mode == "worktree":
            title = " ".join(str(getattr(sess, "title", "") or "").split())[:66]
            msg = "WIP: " + (title or "ERI Code session")
            await asyncio.to_thread(workspace.privacy_check_text, sess.ws, msg, "")
            sha = await asyncio.to_thread(workspace.commit_all, sess.ws, msg, self.s,
                                          self._author(sess), rep)
        out = await asyncio.to_thread(workspace.push_to, sess.ws, f, branch or sess.ws.branch or "", force)
        out["wip"] = rep
        return sha, out

    @staticmethod
    def _left_out(out: Dict[str, Any], wip: Dict[str, Any]) -> bool:
        """The end-of-session commit left files out (junk, too big, or the
        whole WIP refused, SPEC §136): say so in the answer. True = keep the
        worktree folder, the files left out would be lost with it."""
        if wip.get("refused"):
            out["commit_refused"] = wip["refused"]
        if wip.get("skipped"):
            out["skipped"] = {"count": len(wip["skipped"]), "summary": workspace.skip_summary(wip["skipped"])}
        left = bool(wip.get("refused") or wip.get("skipped"))
        if left:
            out["worktree_kept"] = True
        return left

    @staticmethod
    def _wip_note(sha: Optional[str], rep: Optional[Dict[str, Any]] = None) -> str:
        rep = rep or {}
        note = (f"the changes you had not committed were committed as {sha[:7]} \"WIP: …\" (next time "
                "commit them yourself first with git_publish or `git commit -m \"<clear subject>\"`), " if sha else "")
        if rep.get("refused"):
            note += (f"no WIP commit was made ({rep['refused']}); only what was already committed was "
                     "pushed, ")
        if rep.get("skipped"):
            note += (workspace.skip_summary(rep["skipped"]) + " — they stay on disk, out of git; ")
        return note + ("then " if note else "")

    async def _runner_push(self, sess: Session, target: Optional[tuple] = None) -> Dict[str, Any]:
        """A `git push` of a full-access session, performed HERE with the
        runner's credential (SPEC §83.3): the sandbox never holds it. HEAD goes
        to the branch the command named (`asklist.push_target`; by default the
        session branch), only to the repository's own origin. A force push
        first saves the remote branch (`workspace.push_to`: a local backup ref
        and a backup tag). The agent's command does not run (the answer is a
        block whose reason reports the outcome)."""
        branch, force = target if target else (sess.ws.branch or "", False)
        f = None
        try:
            f = await self._github_forge(sess)
            sha, out = await self._push_session(sess, f, branch, force)
        except Exception as e:  # noqa: BLE001 - reported to the agent, redacted
            msg = forges.redact(str(e), self.s.github_token, f.token if f else "")[:300]
            return {"allow": False, "reason": f"The runner could not push: {msg}. Do not retry; "
                                              "stop and explain."}
        if out.get("backup"):
            (sess.meta.setdefault("risky_run", []) or [{}])[-1].setdefault("safety", {}).update(
                {k: out[k] for k in ("backup", "backup_sha", "backup_tag") if k in out})
        saved = (f" The previous remote branch is saved as {out.get('backup_tag') or out['backup']}."
                 if out.get("backup") else "")
        return {"allow": False, "reason": (
            f"Done by the runner, not in the sandbox: {self._wip_note(sha, out.get('wip'))}pushed HEAD to {f.owner}/{f.repo} "
            f"branch {branch}{' (force)' if force else ''} (the sandbox holds no forge credential).{saved} "
            "Do not run git push again unless you make new changes.")}
