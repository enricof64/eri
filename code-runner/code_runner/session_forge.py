# SPDX-License-Identifier: MPL-2.0
"""Pull requests, merge, forge tool calls, git publish/reset, artifacts and shared files."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from . import approval_policy, asklist, merging
from . import forges, forks, maps_auto, modes, shared, workspace
from .paths import PathError
from .session_common import (
    _clip,
    log,
)
from .session_model import (
    MergeRefused,
    Session,
    SessionBusy,
)
from .session_text import (
    ARTIFACT_ID_RX,
    artifact_text,
    artifacts_text,
    pr_text,
)


class ForgeMixin:
    """Pull requests, merge, forge tool calls, git publish/reset, artifacts and shared files."""

    # ── the session's pull request (SPEC §97.4) ─────────────────────────────
    @staticmethod
    def _pr_number(url: Optional[str]) -> Optional[int]:
        m = re.search(r"/pulls?/(\d+)(?:$|[/?#])", url or "")      # GitHub /pull/N, Forgejo /pulls/N
        return int(m.group(1)) if m else None

    async def _pr_status(self, sess: Session, number: Optional[int] = None) -> Dict[str, Any]:
        """The PR of the session branch, its CI and mergeability (GitHub or Forgejo)."""
        if sess.ws.mode != "worktree" or not sess.ws.branch:
            return {"available": False, "reason": "not_worktree",
                    "message": "pull requests exist for worktree sessions only"}
        try:
            f = await self._session_forge(sess)
        except LookupError as e:
            return {"available": False, "reason": "not_supported", "message": str(e)[:300]}
        except (ValueError, forges.ForgeError) as e:
            return {"available": False, "reason": "no_credentials", "message": str(e)[:300]}
        try:
            st = await forges.pr_status(f, sess.ws.branch, number or self._pr_number(sess.pr_url))
        except forges.ForgeError as e:
            return {"available": False, "reason": "error", "message": forges.redact(str(e), f.token)[:300]}
        if st.get("available") and "ci_none" in (st.get("blockers") or []) and os.path.isdir(sess.ws.path) \
                and not await asyncio.to_thread(workspace.has_ci_config, sess.ws):
            # SPEC §124.3: a repository with no CI at all is not «waiting for CI».
            # Required checks of a protected branch still block (mergeable_state).
            st["blockers"] = [b for b in st["blockers"] if b != "ci_none"]
            st["ci"] = {**(st.get("ci") or {}), "configured": False}
            st["merge_ready"] = not st["blockers"]
        comp = forges.compact_status(st)
        if comp is not None:
            old = dict(sess.meta.get("pr") or {})
            old.pop("checked_at", None)
            if {k: v for k, v in comp.items() if k != "checked_at"} != old:
                await self.emit(sess, {"type": "pr_status", "pr": comp})
            sess.meta["pr"] = comp
            if not sess.pr_url and comp.get("url"):
                sess.pr_url = comp["url"]
            self.save(sess)
        return st

    async def pr_status(self, sid: str) -> Dict[str, Any]:
        return await self._pr_status(self.get(sid))

    async def merge(self, sid: str, method: str = "", expected_sha: str = "", by: str = "",
                    approval_id: str = "") -> Dict[str, Any]:
        """The owner approved «Mergia» on the phone (brain-assist): merge the
        session's PR, then close the session and clean up (worktree, remote
        branch, local folder). The session must not be running."""
        sess = self.get(sid)
        if sess.task_handle is not None and not sess.task_handle.done():
            raise SessionBusy("session is running: stop it before merging from the app")
        if sess.status == "discarded":
            raise RuntimeError("session discarded")
        return await self._merge(sess, method, expected_sha, by, approval_id, closing=True)

    async def _merge(self, sess: Session, method: str, expected_sha: str, by: str, approval_id: str,
                     closing: bool) -> Dict[str, Any]:
        st = await self._pr_status(sess)
        if not st.get("available"):
            raise MergeRefused(422, "merge.unavailable", st.get("message") or st.get("reason") or "no pull request")
        pr = st["pr"]
        if not st.get("merge_ready"):
            raise MergeRefused(409, "merge.not_ready", "not ready to merge: " + ", ".join(st.get("blockers") or []))
        if expected_sha and pr.get("head_sha") != expected_sha:
            raise MergeRefused(409, "merge.not_ready", "the branch changed after the approval: ask again")
        try:
            f = await self._session_forge(sess)
        except (LookupError, ValueError, forges.ForgeError) as e:
            raise MergeRefused(422, "merge.unavailable", str(e)[:300]) from None
        try:
            if pr.get("draft"):
                # the owner's «Mergia» means «ready»: GitHub merges no draft, Forgejo no `WIP:` PR
                if f.provider == "github":
                    await forges.mark_ready(f, pr.get("node_id") or "")
                else:
                    await forges.unmark_wip(f, int(pr["number"]), pr.get("title") or "")
                for _ in range(6):
                    st = await forges.pr_status(f, sess.ws.branch or "", pr["number"])
                    if (st.get("pr") or {}).get("mergeable_state") not in (None, "unknown", "draft"):
                        break
                    await asyncio.sleep(2)
                if (st.get("pr") or {}).get("mergeable_state") != "clean" or not st.get("merge_ready"):
                    raise MergeRefused(409, "merge.not_ready", "after leaving draft the PR is "
                                       f"{(st.get('pr') or {}).get('mergeable_state') or 'unknown'}, not clean")
                pr = st["pr"]
            how = await forges.merge_method(f, method or self.s.merge_method)
            res = await forges.merge_pr(f, int(pr["number"]), how, pr["head_sha"])
        except forges.ForgeError as e:
            raise MergeRefused(409, "merge.failed", forges.redact(str(e), f.token)[:300]) from None
        out: Dict[str, Any] = {"merged": True, "sha": res.get("sha"), "method": how, "number": pr["number"],
                               "url": pr.get("url"), "by": by}
        log.info("session %s: PR #%s merged (%s, %s) by %s, approval %s", sess.id, pr["number"], how,
                 res.get("sha"), by or "?", approval_id or "?")
        self._merge_log({"session": sess.id, "pr": pr["number"], "repo": f"{f.owner}/{f.repo}", "method": how,
                         "sha": res.get("sha"), "head": pr.get("head_sha"), "by": by, "approval": approval_id})
        branch = sess.ws.branch or ""
        out["branch_deleted"] = (await forges.delete_branch(f, branch)
                                 if branch and branch != pr.get("base") else None)
        sess.pr_url = pr.get("url") or sess.pr_url
        sess.meta["pr"] = {**(forges.compact_status(st) or {}), "state": "closed", "merged": True,
                           "merge_ready": False}
        if closing:
            if sess.status not in ("finished", "discarded"):
                sess.status = "finished"
            self.save(sess)
            out["worktree"] = await self._remove_merged_worktree(sess, pr, by)
        else:
            out["worktree"] = {"removed": False, "reason": "the session is still open: closing it removes it"}
        out["local"] = await asyncio.to_thread(merging.realign, sess.ws, f, pr.get("base") or "main")
        self.save(sess)
        maps_auto.nudge()           # SPEC §181.15: work landed, the code map's poll looks now
        await self.emit(sess, {"type": "merged", **out})
        return out

    async def _remove_merged_worktree(self, sess: Session, pr: Dict[str, Any], by: str) -> Dict[str, Any]:
        """The session's worktree after the merge, with the safe cleanup of
        §86 (clean, merged — the PR head is its tip — no `--force`)."""
        ws = sess.ws
        if ws.mode != "worktree" or not os.path.isdir(ws.path):
            return {"removed": False, "reason": "no worktree left"}
        root = os.path.realpath(self.s.root)
        real = os.path.realpath(ws.path)
        if not real.startswith(root + "/"):
            return {"removed": False, "reason": "outside the projects root"}
        repo = os.path.realpath(ws.repo or "")
        project = os.path.relpath(repo, root) if repo.startswith(root + "/") else None
        prs = {"*": {ws.branch: {"number": pr.get("number"), "url": pr.get("url"), "state": "closed",
                                 "merged": True, "head_sha": pr.get("head_sha"), "title": pr.get("title")}}}
        try:
            res = await asyncio.to_thread(forks.cleanup, project, None, [os.path.relpath(real, root)], prs, False,
                                          self.s, self.fork_sessions(), by or "merge")
        except Exception as e:  # noqa: BLE001 - reported, never raised after a merge
            return {"removed": False, "reason": type(e).__name__}
        if res.get("removed"):
            return {"removed": True}
        why = [", ".join(x.get("reasons") or []) for x in res.get("skipped") or []] or ["cleanup failed"]
        return {"removed": False, "reason": "; ".join(why)[:200]}

    def _merge_log(self, entry: Dict[str, Any]) -> None:
        """Who merged what, and when: one JSON line per merge (no secrets)."""
        try:
            os.makedirs(self.s.state_dir, exist_ok=True)
            with open(os.path.join(self.s.state_dir, "merges.log"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": round(time.time()), **entry}, ensure_ascii=False) + "\n")
        except OSError:
            log.exception("merge log not written")

    async def _forge(self, sess: Session, ev: Dict[str, Any]) -> Dict[str, Any]:
        """Under the person's own approval policy (`meta.approval_policy`), like `_decide` and `_host`."""
        ptok = approval_policy.use(approval_policy.from_meta(getattr(sess, "meta", None)))
        try:
            return await self._forge_inner(sess, ev)
        finally:
            approval_policy.restore(ptok)

    async def _forge_inner(self, sess: Session, ev: Dict[str, Any]) -> Dict[str, Any]:
        """The sandbox's pr_status / merge_pr tools. merge_pr follows the mode's
        ask list (SPEC §25.22): Classic asks every merge, Semi-auto a merge into
        the default branch, Full-auto none; the PR must be merge-ready (CI
        green, mergeable) in every mode, and every merge is in merges.log."""
        req = ev.get("req") or {}
        op = str(req.get("op") or "")
        try:
            number = int(req["number"]) if req.get("number") not in (None, "") else None
        except (TypeError, ValueError):
            return {"ok": False, "error": "number must be a pull request number"}
        if op == "status":
            st = await self._pr_status(sess, number)
            out = pr_text(st)
            if st.get("available") and (st.get("pr") or {}).get("number"):
                out += await self._pr_files_text(sess, int(st["pr"]["number"]))
            return {"ok": True, "output": out}
        if op == "verify":
            return await self._pr_verify(sess, req)
        if op == "share":
            # SPEC §137: read-only, inside the workspace: no approval in any mode
            return await self._share_file(sess, req)
        if op in ("artifacts", "artifact"):
            # SPEC §147: the project's artifacts, read-only: no approval in any mode
            return await self._artifacts(sess, req)
        if op.startswith("board_"):
            # SPEC §779: the session board's tools; they change nothing outside the session's own board
            return await self._board_tool(sess, req)
        if op not in ("merge", "open", "publish", "reset"):
            return {"ok": False, "error": f"unknown op {op!r}"}
        if modes.perm_of(sess) == "plan":
            name = {"open": "open_pr", "merge": "merge_pr", "publish": "git_publish",
                    "reset": "git_reset_session"}[op]
            return {"ok": False, "error": modes.PLAN_PERM_REASON + f" {name} is refused. Do not retry it."}
        if op == "open":
            return await self._open_pr(sess, req)
        if op == "reset":
            return await self._git_reset_session(sess, req)
        if op == "publish":
            return await self._git_publish(sess, req)
        method = str(req.get("method") or "")
        if method and method not in ("squash", "merge", "rebase"):
            return {"ok": False, "error": "method must be squash, merge or rebase"}
        st = await self._pr_status(sess, number)
        if not st.get("available"):
            return {"ok": False, "error": pr_text(st)}
        if not st.get("merge_ready"):
            return {"ok": False, "error": "not ready to merge (" + ", ".join(st.get("blockers") or []) + "). "
                                          + pr_text(st)}
        pr, ci = st["pr"], st["ci"]
        card = (f"PR #{pr['number']}: {pr.get('title') or ''}\n{pr.get('head')} → {pr.get('base')}\n"
                f"checks {ci.get('passed')}/{ci.get('total')} green · {pr.get('changed_files')} files changed\n"
                f"method: {method or self.s.merge_method}")
        mode = modes.code_mode_of(sess)
        base = str(pr.get("base") or "")
        cat = (asklist.MERGE_DEFAULT if base in ("main", "master", str(sess.ws.extra.get("base_branch") or "main"))
               else asklist.MERGE_OTHER)
        if asklist.verdict(mode, cat) == "auto":
            # SPEC §25.22: the mode merges by itself (CI green and mergeable, checked above)
            rid = f"{'fullauto' if mode == 'full_auto' else 'semiauto'}:{uuid.uuid4().hex[:16]}"
            await self._auto_approved(sess, "merge_pr", card, "merge a pull request")
            self._risky(sess, cat, "merge_pr", card.splitlines()[0], "auto")
        else:
            approved, rid, why_no = await self._ask_owner(sess, "merge_pr", "merge a pull request", card)
            if not approved:
                return {"ok": False, "error": self.refused_text(
                    why_no, "Not approved by the owner (merge a pull request). Do not retry; "
                            "tell the owner the PR is ready to merge.")}
            self._risky(sess, cat, "merge_pr", card.splitlines()[0], "approved")
        try:
            out = await self._merge(sess, method, pr.get("head_sha") or "", self.host_person(sess) or sess.owner,
                                    rid, closing=False)
        except MergeRefused as e:
            return {"ok": False, "error": e.message}
        local = out.get("local") or {}
        return {"ok": True, "output": (
            f"Merged PR #{out['number']} ({out['method']}), commit {out.get('sha')}. Remote branch deleted: "
            f"{out.get('branch_deleted')}. Local folder: {local.get('state')}"
            + (f" ({local['reason']})" if local.get("reason") else "")
            + ". Deployment is not part of the merge.")}

    async def _pr_files_text(self, sess: Session, number: int) -> str:
        """The files a PR changes, for pr_status (SPEC §124.3). Best effort."""
        try:
            f = await self._session_forge(sess)
            files = await forges.pr_files(f, number)
        except Exception:  # noqa: BLE001 - the status itself was already answered
            return ""
        if not files:
            return ""
        lines = [f"files changed ({len(files)}{'+' if len(files) >= 100 else ''}):"]
        lines += [f"- {x['status'] or '?'} {x['path']}" for x in files[:40]]
        if len(files) > 40:
            lines.append(f"- … {len(files) - 40} more")
        return "\n" + "\n".join(lines)

    @staticmethod
    def _rel_paths(raw: Any, what: str) -> tuple:
        """The agent's paths, relative to /work: (paths, error)."""
        if raw in (None, ""):
            return [], ""
        if not isinstance(raw, list) or len(raw) > 200:
            return [], f"{what} must be a list of at most 200 paths"
        out = []
        for x in raw:
            p = str(x or "").strip()
            if p.startswith("/work/"):
                p = p[len("/work/"):]
            p = os.path.normpath(p) if p else ""
            if not p or p == "." or os.path.isabs(p) or p.split("/")[0] == ".." or p.startswith("-") \
                    or p.split("/")[0] == ".git":
                return [], f"invalid path in {what}: {x!r} (paths are relative to /work, inside it)"
            out.append(p)
        return list(dict.fromkeys(out)), ""

    async def _git_publish(self, sess: Session, req: Dict[str, Any]) -> Dict[str, Any]:
        """The git_publish tool (SPEC §124.1): commit the work in /work on the
        session branch (the runner commits: the sandbox cannot write the git
        objects), then push EXACTLY that HEAD to the session branch with the
        runner's credential, then check the forge has it. Never another branch:
        not main, not the base. `force` (a rewritten session branch) saves the
        remote branch first and is a history rewrite of the mode's ask list.
        Never pushes `.uploads/`."""
        ws = sess.ws
        if ws.mode != "worktree" or not ws.branch:
            return {"ok": False, "error": "git_publish works in sessions on a git repository (a worktree session)"}
        base = str(ws.extra.get("base_branch") or "main")
        if ws.branch in (base, "main", "master") or not ws.branch.startswith(workspace.BRANCH_PREFIX):
            return {"ok": False, "error": f"refused: {ws.branch} is not a session branch"}
        message = str(req.get("message") or "").strip()[:4000]
        paths, err = self._rel_paths(req.get("paths"), "paths")
        remove, err2 = self._rel_paths(req.get("remove"), "remove")
        if err or err2:
            return {"ok": False, "error": err or err2}
        ups = [p for p in paths + remove if workspace.is_upload_path(p)]
        if ups:
            return {"ok": False, "error": (
                f"refused: {', '.join(ups[:5])} is under {workspace.UPLOAD_DIR}/, the files the user attached "
                "in the chat. They are never committed nor pushed (they are excluded from git in every "
                "session). Leave them out; if the user wants such a file in the repository, copy it to a "
                "proper path first and publish that path.")}
        push = req.get("push") is not False
        force = req.get("force") is True
        if force and not push:
            return {"ok": False, "error": "force only applies to a push"}
        sha, n, files = None, 0, []
        crep: Dict[str, Any] = {}
        if message or paths or remove:
            if not message:
                return {"ok": False, "error": "a commit message is required: a clear conventional subject "
                                              "(e.g. `fix(api): ...`), optionally a body after a blank line"}
            try:
                author = await self._resolve_author(sess)
                sha, n = await asyncio.to_thread(workspace.commit_staged, ws, message,
                                                 "paths" if paths else ("none" if remove else "all"),
                                                 paths, self.s, remove, author, crep)
            except Exception as e:  # noqa: BLE001 - reported to the agent
                return {"ok": False, "error": f"The runner could not commit: {str(e)[:600]}. Nothing was "
                                              "committed; fix the cause (or the message) and publish again."}
            sess.meta.pop("pending_add", None)
            self.save(sess)
            if sha:
                files = await asyncio.to_thread(workspace.committed_files, ws, sha)
                await self._auto_approved(sess, "git_publish", f"commit {sha[:7]} {_clip(message, 100)}",
                                          "git commit (performed by the runner)")
        lines = []
        if sha:
            lines.append(f"Committed {sha[:7]} on {ws.branch} ({n} file{'' if n == 1 else 's'}): "
                         + ", ".join(f"{x['status']} {x['path']}" for x in files[:20])
                         + (" …" if len(files) > 20 else ""))
            back = await asyncio.to_thread(workspace.would_come_back, ws, remove) if remove else []
            if back:
                lines.append(f"Note: {', '.join(back[:5])} is still on disk and not ignored: a later commit of "
                             "all changes would add it back. Delete it or add it to .gitignore, then publish.")
        elif message or paths or remove:
            lines.append("Nothing new to commit (no changes in the given paths).")
        if crep.get("skipped"):
            lines.append(workspace.skip_summary(crep["skipped"]) + ": toolchains, build outputs, binaries and big "
                         "files never go in by themselves (they stay on disk). If one really belongs to the "
                         "repository, publish it by its exact path.")
        if not push:
            return {"ok": True, "output": "\n".join(lines + ["Not pushed (push: false)."])}
        try:
            bad = await asyncio.to_thread(workspace.uploads_in_history, ws)
        except Exception:  # noqa: BLE001
            bad = []
        if bad:
            return {"ok": False, "error": "\n".join(lines + [
                f"Push refused: the session's commits contain {', '.join(bad[:5])} under "
                f"{workspace.UPLOAD_DIR}/ (the user's chat attachments, never pushed). Do not try to work "
                "around it: tell the owner; rebuilding the session branch without them needs their approval."])}
        try:
            f = await self._session_forge(sess)
        except (LookupError, ValueError, forges.ForgeError) as e:
            return {"ok": False, "error": "\n".join(lines + [f"Not pushed: no forge for this repository: "
                                                             f"{str(e)[:300]}. Do not retry; tell the owner."])}
        local = (await asyncio.to_thread(workspace.git, ws, "rev-parse", "HEAD", as_owner_of=workspace._owner_dir(ws),
                                         readonly=True)).stdout.strip()
        mode = modes.code_mode_of(sess)
        cat = asklist.push_category((ws.branch, force), base)
        card = (f"{'force ' if force else ''}push {f.owner}/{f.repo}: {local[:7]} → {ws.branch}"
                + (f"\n{_clip(message, 200)}" if message else ""))
        verdict = asklist.verdict(mode, cat)
        if verdict == "block":
            return {"ok": False, "error": "\n".join(lines + [f"Push refused in {modes.CODE_MODE_LABELS[mode]} "
                                                             "(a rewrite of the session branch). Propose it to "
                                                             "the owner instead; do not retry it."])}
        ci_files = await asyncio.to_thread(workspace.ci_files_in_push, ws)
        if ci_files:
            # CI/workflow files can start jobs with the repository's secrets: never without a tap, in any mode
            card += "\nTouches CI / automation files: " + ", ".join(ci_files[:12]) + (" …" if len(ci_files) > 12 else "")
            if verdict == "auto":
                verdict = "ask"
        if verdict == "auto":
            used = sess.auto.setdefault("used", {})
            used["auto_approved"] = int(used.get("auto_approved") or 0) + 1
            await self._auto_approved(sess, "git_publish", card, "push of the session branch")
            self._risky(sess, cat, "git_publish", card.splitlines()[0], "auto")
        else:
            why = "force-push the session branch" if force else "push the session branch"
            approved, _rid, why_no = await self._ask_owner(sess, "git_publish", why, card)
            if not approved:
                return {"ok": False, "error": "\n".join(lines + [self.refused_text(
                    why_no, f"Not pushed: not approved by the owner ({why}). Do not retry; tell the owner the "
                            "commit is ready on the session branch.")])}
            self._risky(sess, cat, "git_publish", card.splitlines()[0], "approved")
        try:
            out = await asyncio.to_thread(workspace.push_to, ws, f, ws.branch, force)
            tip = await asyncio.to_thread(workspace.remote_tip, ws, f, ws.branch)
        except Exception as e:  # noqa: BLE001 - reported to the agent, redacted
            msg = forges.redact(str(e), self.s.github_token, f.token)[:400]
            return {"ok": False, "error": "\n".join(lines + [f"The runner could not push: {msg}. Do not work "
                                                             "around it (no host_exec, no hand-made git objects, "
                                                             "no branch deletion); stop and explain."])}
        if out.get("backup"):
            (sess.meta.setdefault("risky_run", []) or [{}])[-1].setdefault("safety", {}).update(
                {k: out[k] for k in ("backup", "backup_sha", "backup_tag") if k in out})
        self.save(sess)
        if tip != local:
            return {"ok": False, "error": "\n".join(lines + [
                f"Pushed, but the forge's {ws.branch} is at {str(tip or 'nothing')[:7]}, not {local[:7]}: "
                "something else changed it. Check with pr_status; do not force it."])}
        lines.append(f"Pushed {local[:7]} to {f.owner}/{f.repo} branch {ws.branch}{' (force)' if force else ''}: "
                     "verified, the forge's branch tip is exactly this commit."
                     + (f" The previous remote branch is saved as {out.get('backup_tag') or out['backup']}."
                        if out.get("backup") else ""))
        lines.append("Next: open_pr(title, body) (or it updates the PR already open), follow pr_status, "
                     "merge_pr when ready, then pr_verify to check the base branch really changed.")
        return {"ok": True, "output": "\n".join(lines)}

    async def _git_reset_session(self, sess: Session, req: Dict[str, Any]) -> Dict[str, Any]:
        """The git_reset_session tool (SPEC §136): the runner — which owns the
        worktree's git dir, the sandbox only reads it — resets the SESSION
        branch to the forge's tip of that branch, or to `to` (a commit equal
        to or an ancestor of that tip), dropping the local commits after it
        (e.g. a broken WIP commit that cannot be pushed). Never main, master
        or the base. Tracked files follow the target; untracked files stay
        unless `clean`. Nothing destructive (already equal, or a pure
        fast-forward with a clean tree) runs without asking; anything that
        discards commits, uncommitted changes or files asks the owner's phone
        in EVERY mode, Full-auto included: the agent never hands the owner a
        shell command. The old HEAD is kept under refs/eri/backups/reset/…"""
        ws = sess.ws
        if ws.mode != "worktree" or not ws.branch:
            return {"ok": False, "error": "git_reset_session works in sessions on a git repository (a worktree "
                                          "session)"}
        to = str(req.get("to") or "").strip()
        clean = req.get("clean") is True
        base = str(ws.extra.get("base_branch") or "main")
        f = None
        try:
            f = await self._session_forge(sess)
            plan = await asyncio.to_thread(workspace.reset_plan, ws, f, to, clean, base)
        except (LookupError, ValueError, forges.ForgeError, workspace.GitError) as e:
            tok = getattr(f, "token", "") if f else ""
            return {"ok": False, "error": f"{forges.redact(str(e), self.s.github_token, tok)[:400]}. Nothing was "
                                          "changed. Do not work around it; tell the owner."}
        tgt = plan["target"][:7]
        where = "the forge's tip of the session branch" if plan["remote"] and plan["target"] == plan["remote"] \
            else ("a commit on the forge's history of the session branch" if plan["remote"]
                  else "the session base (the branch was never pushed)")
        card = [f"reset {plan['branch']}: {plan['head'][:7]} → {tgt} ({where})"]
        local = [c for c in plan["ahead"] if not c["on_forge"]]
        if plan["ahead"]:
            card.append(f"drops {len(plan['ahead'])} commit(s) from the local branch"
                        + (f", {len(local)} of them not on the forge:" if local else " (all still on the forge):"))
            card += [f"  {c['sha'][:7]} {c['subject']}" for c in plan["ahead"][:8]]
            if len(plan["ahead"]) > 8:
                card.append(f"  … {len(plan['ahead']) - 8} more")
        if plan["dirty"]:
            card.append(f"discards the uncommitted changes of {len(plan['dirty'])} tracked file(s) (a snapshot "
                        "is kept): " + ", ".join(plan["dirty"][:5]) + (" …" if len(plan["dirty"]) > 5 else ""))
        if plan["untracked"]:
            card.append(f"removes {len(plan['untracked'])} untracked file(s): " + ", ".join(plan["untracked"][:5])
                        + (" …" if len(plan["untracked"]) > 5 else ""))
        text = "\n".join(card)
        if plan["destructive"]:
            approved, _rid, why_no = await self._ask_owner(sess, "git_reset_session",
                                                           "reset the session branch (discards local work)", text)
            if not approved:
                return {"ok": False, "error": self.refused_text(
                    why_no, "Not approved by the owner (reset of the session branch). Nothing was "
                            "changed. Do not retry; tell the owner.")}
            self._risky(sess, asklist.GIT_REWRITE, "git_reset_session", card[0], "approved")
        else:
            await self._auto_approved(sess, "git_reset_session", text,
                                      "reset of the session branch (nothing discarded)")
        try:
            done = await asyncio.to_thread(workspace.reset_apply, ws, plan, self.s)
        except Exception as e:  # noqa: BLE001 - reported to the agent
            return {"ok": False, "error": f"The runner could not reset: {str(e)[:400]}. Do not work around it; "
                                          "tell the owner."}
        if plan["destructive"] and (done.get("backup") or done.get("snapshot")):
            (sess.meta.setdefault("risky_run", []) or [{}])[-1].setdefault("safety", {}).update(
                {"backup": done.get("backup") or done.get("snapshot")})
        self.save(sess)
        lines = [f"Reset {plan['branch']} to {tgt} ({where})."]
        if plan["ahead"]:
            lines.append(f"Dropped {len(plan['ahead'])} local commit(s): "
                         + ", ".join(f"{c['sha'][:7]} {_clip(c['subject'], 60)}" for c in plan["ahead"][:10])
                         + (" …" if len(plan["ahead"]) > 10 else "")
                         + f". The old HEAD is kept as {done.get('backup')}.")
        elif plan["fast_forward"]:
            lines.append("Fast-forward: no commit was dropped.")
        else:
            lines.append("The local branch already was at that commit: no commit was dropped.")
        if done.get("snapshot"):
            lines.append(f"Uncommitted changes of {len(plan['dirty'])} tracked file(s) were discarded; snapshot "
                         f"{done['snapshot']}.")
        if plan["clean"]:
            lines.append(f"Removed {done.get('removed', 0)} untracked file(s)/folder(s).")
        else:
            lines.append("Untracked files were kept (files only the dropped commits tracked are now untracked).")
        lines.append("Next: check `git status`, commit what belongs to the repository with git_publish.")
        return {"ok": True, "output": "\n".join(lines)}

    # ── the project's artifacts (SPEC §147) ─────────────────────────────────
    async def _artifacts(self, sess: Session, req: Dict[str, Any]) -> Dict[str, Any]:
        """project_artifacts / read_artifact: asked to brain-assist as the
        session (it answers as the session's person, with the chat's rules)."""
        listing = str(req.get("op") or "") == "artifacts"
        q: Dict[str, Any] = {"op": "list" if listing else "read"}
        if not listing:
            aid = str(req.get("id") or "").strip()
            if not ARTIFACT_ID_RX.match(aid):
                return {"ok": False, "error": "id must be an artifact id such as art_0123abcd (see project_artifacts)"}
            q["id"] = aid
            for k in ("version", "offset", "limit"):
                v = req.get(k)
                if v in (None, ""):
                    continue
                try:
                    q[k] = int(v)
                except (TypeError, ValueError):
                    return {"ok": False, "error": f"{k} must be a number"}
        ok, data = await forges.assist_artifacts(self.s.assist_url, self.s.token, sess.id, q)
        if not ok:
            return {"ok": False, "error": str(data)}
        return {"ok": True, "output": artifacts_text(data) if listing else artifact_text(data)}

    # ── files handed to the user (SPEC §137) ────────────────────────────────
    async def _share_file(self, sess: Session, req: Dict[str, Any]) -> Dict[str, Any]:
        """The share_file tool: copy one file of /work into the session's
        shared area and put a «File condiviso» card in the timeline."""
        try:
            e = await asyncio.to_thread(
                shared.share, sess.ws.path, self._dir(sess.id), str(req.get("path") or ""),
                str(req.get("note") or ""), int(self.s.share_max_mb * 1024 ** 2),
                int(self.s.share_total_mb * 1024 ** 2))
        except PathError as ex:
            return {"ok": False, "error": str(ex)}
        except OSError as ex:
            log.warning("session %s: share_file failed: %s", sess.id, ex)
            return {"ok": False, "error": f"the file could not be copied ({ex.strerror or type(ex).__name__})"}
        size = shared.size_text(e["size"])
        step = {"id": f"share-{e['id']}", "kind": "shared_file", "name": e["name"], "file_id": e["id"],
                "session": sess.id,
                "size": e["size"], "mime": e["mime"], "text": f"{e['name']} · {size}", "status": "ok"}
        if e.get("note"):
            step["note"] = e["note"]
        await self.emit(sess, {"type": "step", "step": step})
        log.info("session %s: shared %s (%s, sha256 %s)", sess.id, e["path"], size, e["sha256"][:12])
        return {"ok": True, "output": (
            f"Shared {e['name']} ({size}, sha256 {e['sha256'][:16]}…) from /work/{e['path']}. "
            "The user now sees a «File condiviso» card with a Scarica button in the chat: tell them it is there; "
            "do not ask them to copy the file or run a command. The copy is frozen: rebuild and share again "
            "to give them a newer version.")}

    def shared_files(self, sid: str) -> List[Dict[str, Any]]:
        """The session's shared files (SPEC §137), oldest first."""
        self.get(sid)
        return [shared.public(e) for e in shared.entries(self._dir(sid))]

    def shared_file(self, sid: str, fid: str):
        """(stored path, public metadata) of one shared file."""
        self.get(sid)
        p, e = shared.get(self._dir(sid), fid)
        return p, shared.public(e)

    def browse_root(self, sid: str) -> Tuple[str, bool]:
        """(the session's workspace, hide `.uploads`?) for the read-only file
        browser (SPEC §147). A direct session works in the project folder
        itself, where `.uploads/` may hold other sessions' files: hidden there."""
        sess = self.get(sid)
        return sess.ws.path, sess.ws.mode == "direct"

    async def _pr_verify(self, sess: Session, req: Dict[str, Any]) -> Dict[str, Any]:
        """The pr_verify tool (SPEC §124.5): fetch a branch of the forge (by
        default the base, after a merge) and check the intended result is
        really there — paths removed are absent, paths changed have the
        session's content. Read-only, no approval. Reports, for every removed
        path still in the branch's history, that a new commit does not erase
        history."""
        ws = sess.ws
        if ws.mode != "worktree" or not ws.branch:
            return {"ok": False, "error": "pr_verify works in sessions on a git repository (a worktree session)"}
        removed, err = self._rel_paths(req.get("removed"), "removed")
        changed, err2 = self._rel_paths(req.get("changed"), "changed")
        if err or err2:
            return {"ok": False, "error": err or err2}
        branch = str(req.get("branch") or ws.extra.get("base_branch") or "main").strip()
        if not removed and not changed:
            for x in await asyncio.to_thread(workspace.session_changes, ws):
                (removed if x["status"] == "D" else changed).append(x["path"])
            if not removed and not changed:
                return {"ok": False, "error": "nothing to verify: the session committed no change; pass "
                                              "`removed` and/or `changed` paths"}
        try:
            f = await self._session_forge(sess)
            tip = await asyncio.to_thread(workspace.fetch_verify_ref, ws, f, branch)
        except Exception as e:  # noqa: BLE001 - reported to the agent, redacted
            tok = getattr(locals().get("f"), "token", "")
            return {"ok": False, "error": f"could not read {branch} from the forge: "
                                          f"{forges.redact(str(e), self.s.github_token, tok)[:300]}"}
        ok, lines, hist = True, [f"{f.owner}/{f.repo} {branch} at {tip[:12]} (fetched now from the forge):"], []
        for p in removed[:100]:
            there = await asyncio.to_thread(workspace.blob_at, ws, tip, p)
            ok = ok and there is None
            lines.append(f"- {'OK' if there is None else 'FAIL'} removed {p}"
                         + ("" if there is None else " — still present"))
            if there is None and await asyncio.to_thread(workspace.history_count, ws, tip, p):
                hist.append(p)
        for p in changed[:100]:
            want = await asyncio.to_thread(workspace.blob_at, ws, "HEAD", p)
            got = await asyncio.to_thread(workspace.blob_at, ws, tip, p)
            good = got is not None and got == want
            ok = ok and good
            lines.append(f"- {'OK' if good else 'FAIL'} changed {p}" + ("" if good else (
                " — missing" if got is None else " — content differs from the session's commit")))
        if hist:
            lines.append(f"History: {', '.join(hist[:5])} {'is' if len(hist) == 1 else 'are'} still in the "
                         f"history of {branch} (old commits keep {'it' if len(hist) == 1 else 'them'}). Tell the "
                         "user; erasing history means rewriting it and force-pushing the branch, which is the "
                         "owner's decision: never do it without their explicit approval.")
        lines.append("VERIFIED: the branch has the intended result." if ok else
                     "NOT VERIFIED: the branch does not have the intended result. Do not report the task as done; "
                     "fix it on the session branch (git_publish, open_pr) or explain.")
        return {"ok": True, "output": "\n".join(lines)}

    async def _open_pr(self, sess: Session, req: Dict[str, Any]) -> Dict[str, Any]:
        """The open_pr tool: push the session branch, then open its PR — or
        update the title/body of the one already open — with the AGENT's title
        and description (privacy-checked). Approval like the runner's push: the
        phone in Ask; none in Auto for the session branch (not after a private
        read: the title/body could carry it) nor in Bypass."""
        ws = sess.ws
        if ws.mode != "worktree" or not ws.branch:
            return {"ok": False, "error": "pull requests exist for worktree sessions only"}
        title = " ".join(str(req.get("title") or "").split())[:200]
        body = str(req.get("body") or "").strip()[:6000]
        draft = req.get("draft") is not False
        if not title:
            return {"ok": False, "error": "a title is required: a clear, conventional subject"}
        try:
            await asyncio.to_thread(workspace.privacy_check_text, ws, title, body)
        except workspace.GitError as e:
            return {"ok": False, "error": f"{str(e)[:400]} Rewrite the title/body without it."}
        try:
            f = await self._session_forge(sess)
        except (LookupError, ValueError, forges.ForgeError) as e:
            return {"ok": False, "error": f"no forge for this repository: {str(e)[:300]}"}
        base = str(ws.extra.get("base_branch") or "main")
        mode = modes.code_mode_of(sess)
        card = (f"{'draft ' if draft else ''}PR on {f.owner}/{f.repo}: {ws.branch} → {base}\n{title}\n\n"
                + _clip(body, 600))
        why = "push the session branch and open its pull request"
        # SPEC §25.22: the session branch + its PR = `push_branch` of the ask list
        # (the privacy guard checks every pushed commit and the PR text)
        cat = asklist.push_category((ws.branch or "", False), base)
        verdict = asklist.verdict(mode, cat)
        ci_files = await asyncio.to_thread(workspace.ci_files_in_push, ws)
        if ci_files:
            card += "\nTouches CI / automation files: " + ", ".join(ci_files[:12]) + (" …" if len(ci_files) > 12 else "")
            if verdict == "auto":
                verdict = "ask"
        if verdict == "auto":
            used = sess.auto.setdefault("used", {})
            used["auto_approved"] = int(used.get("auto_approved") or 0) + 1
            await self._auto_approved(sess, "open_pr", card, "pull request of the session branch")
            self._risky(sess, cat, "open_pr", card.splitlines()[0], "auto")
        else:
            approved, _rid, why_no = await self._ask_owner(sess, "open_pr", why, card)
            if not approved:
                return {"ok": False, "error": self.refused_text(
                    why_no, f"Not approved by the owner ({why}). Do not retry; tell the owner "
                            "the work is ready for review.")}
        try:
            sha, pushed = await self._push_session(sess, f)
            pr = await forges.find_pr(f, ws.branch)
            if pr and pr.get("state") == "open" and not pr.get("merged"):
                url = await forges.update_pr(f, int(pr["number"]), title, body, draft=draft)
                if not draft and pr.get("draft") and f.provider == "github":
                    await forges.mark_ready(f, pr.get("node_id") or "")
                verb = f"updated pull request #{pr['number']}"
            else:
                url = await forges.open_pr(f, ws.branch, base, title, body, draft=draft)
                verb = "opened the pull request"
        except Exception as e:  # noqa: BLE001 - reported to the agent, redacted
            return {"ok": False, "error": "The runner could not open the PR: "
                                          f"{forges.redact(str(e), self.s.github_token, f.token)[:300]}. "
                                          "Do not retry; stop and explain."}
        if url:
            sess.pr_url = url
        # SPEC §181.15: the «why» of the code map's recent work (privacy-checked above)
        sess.meta["pr_text"] = {"title": title, "body": _clip(body, 1500)}
        self.save(sess)
        return {"ok": True, "output": (f"Done by the runner: {self._wip_note(sha, pushed.get('wip'))}pushed {ws.branch} and {verb}: "
                                       f"{url or '(no URL returned)'}. Follow its CI with pr_status.")}
