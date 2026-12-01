# SPDX-License-Identifier: AGPL-3.0-only
"""Housekeeping: orphans, stale sessions, garbage collection, fork cleanup, the maintenance loop."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, List, Optional

from . import forks, maps, maps_auto, pyexec, sandbox, workspace
from .session_common import (
    log,
)
from .session_model import (
    Session,
)


class MaintenanceMixin:
    """Housekeeping: orphans, stale sessions, garbage collection, fork cleanup, the maintenance loop."""

    # ── maintenance (P3): orphans, stale worktrees ──────────────────────────
    def maps_sessions(self, repo: str) -> List[Dict[str, Any]]:
        """SPEC §181.15: this runner's ERI Code sessions on `repo` (a real
        path) that have a PR, for the «why» of the code map's recent work."""
        real = os.path.realpath(repo)
        out = []
        for sess in list(self.sessions.values()):
            if os.path.realpath(sess.ws.repo or sess.ws.path or "/nonexistent") != real:
                continue
            pr = sess.meta.get("pr") if isinstance(sess.meta.get("pr"), dict) else {}
            n = pr.get("number") or maps_auto.pr_number_of(sess.pr_url)
            if not (n or pr.get("merged")):
                continue
            text = sess.meta.get("pr_text") if isinstance(sess.meta.get("pr_text"), dict) else {}
            plan = [str(t.get("text") or "") for t in (sess.plan.get("tasks") or []) if isinstance(t, dict)]
            out.append({"id": sess.id, "title": sess.title, "task": sess.task, "plan": plan,
                        "pr_number": int(n) if n else None, "pr_title": text.get("title") or "",
                        "pr_body": text.get("body") or "", "merged": bool(pr.get("merged")),
                        "updated": sess.updated})
        return out

    def any_busy(self) -> bool:
        """An ERI Code prompt (or check) is running: maps jobs wait (SPEC §181)."""
        return any(self._busy(x) for x in list(self.sessions.values()))

    def _busy(self, sess: Session) -> bool:
        return (sess.task_handle is not None and not sess.task_handle.done()) or sess.checking

    async def reconcile_orphans(self) -> int:
        """Kill labelled sandboxes that no live run owns (a run that crashed,
        a runner restart, a check that outlived its request). Docker is asked
        through the proxy, which only lists/kills labelled containers."""
        rows = await sandbox.list_labelled(self.s)
        self.maint["last_reconcile"] = round(time.time())
        if rows is None:
            return 0
        killed = 0
        for c in rows:
            sid = c.get("session") or ""
            sess = self.sessions.get(sid)
            if sid == "selftest" and self.selftest_running:
                continue
            if sid.startswith(pyexec.LABEL_PREFIX) and pyexec.pool().owns(c.get("name") or ""):
                continue                    # SPEC §158: the python tool's workers
            if sid.startswith(maps.LABEL_PREFIX) and maps.queue().owns(c.get("name") or ""):
                continue                    # SPEC §181: the running maps job
            if sess is not None and self._busy(sess):
                continue
            log.warning("orphan sandbox %s (session %s): killing", c.get("name"), sid[:12] or "?")
            await sandbox.kill(c["id"], self.s)
            killed += 1
        self.maint["orphans_killed"] += killed
        return killed

    def _stale_row(self, sess: Session, now: float) -> Dict[str, Any]:
        ws = sess.ws
        parked = bool(ws.extra.get("parked"))
        dirty = False if parked else workspace.is_dirty(ws)
        unpushed = workspace.unpushed_count(ws)
        if dirty:
            action = "skip_dirty"
        elif unpushed and parked:
            action = "needs_approval"       # only the branch is left: deleting it loses commits
        elif unpushed:
            action = "park"                 # branch kept: nothing is lost
        else:
            action = "delete"               # nothing on the branch that a remote lacks
        return {"id": sess.id, "title": sess.title, "path": os.path.basename(ws.path),
                "repo": os.path.basename(ws.repo) if ws.repo else None, "branch": ws.branch,
                "age_days": round((now - sess.updated) / 86400, 1), "dirty": dirty,
                "unpushed": unpushed, "parked": parked, "action": action}

    def stale(self, days: Optional[float] = None) -> List[Dict[str, Any]]:
        """Idle worktree sessions untouched for `days`: with their worktree, or
        parked (only the branch is left). Read-only."""
        days = self.s.gc_days if days is None else days
        now = time.time()
        out = []
        for sess in sorted(self.sessions.values(), key=lambda x: x.updated):
            parked = bool(sess.ws.extra.get("parked"))
            if (sess.ws.mode != "worktree" or sess.status not in ("idle",) or self._busy(sess)
                    or (not parked and not os.path.isdir(sess.ws.path))
                    or now - sess.updated < days * 86400):
                continue
            try:
                out.append(self._stale_row(sess, now))
            except Exception as e:  # noqa: BLE001
                out.append({"id": sess.id, "title": sess.title, "action": "skip_error",
                            "error": type(e).__name__})
        return out

    async def gc(self, days: Optional[float] = None, delete_branches: Optional[List[str]] = None,
                 dry_run: bool = False) -> Dict[str, Any]:
        """Stale-worktree cleanup. Policy (never loses work without approval):
        - uncommitted changes -> never touched;
        - commits no remote has -> worktree removed, BRANCH KEPT (`parked`;
          the next message restores the worktree); a parked branch is deleted
          only when the session id is in `delete_branches` (brain-assist passes
          it only after a phone approval);
        - nothing unpushed -> worktree and branch removed, session discarded.
        Uncommitted changes are never touched, even when approved."""
        approved = set(delete_branches or [])
        res: Dict[str, Any] = {"parked": [], "deleted": [], "skipped": [], "dry_run": dry_run}
        for row in await asyncio.to_thread(self.stale, days):
            sid = row["id"]
            sess = self.sessions.get(sid)
            act = row.get("action")
            if sess is None or act in ("skip_dirty", "skip_error") or (
                    act == "needs_approval" and sid not in approved):
                res["skipped"].append({"id": sid, "reason": act})
                continue
            delete = act == "delete" or (act in ("park", "needs_approval") and sid in approved)
            if dry_run:
                res["deleted" if delete else "parked"].append(sid)
                continue
            try:
                if delete:
                    await asyncio.to_thread(workspace.remove_worktree, sess.ws, True)
                    sess.status = "discarded"
                    self.save(sess)
                    await self.emit(sess, {"type": "finished", "action": "discard", "branch": sess.ws.branch,
                                           "reason": "stale"})
                    res["deleted"].append(sid)
                else:
                    await asyncio.to_thread(workspace.park_worktree, sess.ws)
                    self.save(sess)
                    await self.emit(sess, {"type": "workspace", "state": "parked"})
                    res["parked"].append(sid)
            except Exception as e:  # noqa: BLE001
                log.exception("gc %s", sid)
                res["skipped"].append({"id": sid, "reason": f"error: {type(e).__name__}"})
        if not dry_run:
            self.maint["last_gc"] = round(time.time())
            self.maint["last_gc_result"] = {k: len(v) for k, v in res.items() if isinstance(v, list)}
        return res

    def fork_sessions(self) -> Dict[str, str]:
        """{real path: session id} of the folders an ERI Code session that is
        not finished works in (its worktree, and the repo it branched from
        when that repo is itself a fork): never cleaned (SPEC §86)."""
        out: Dict[str, str] = {}
        for sess in self.sessions.values():
            if sess.status in ("finished", "discarded"):
                continue
            for p in (sess.ws.path, sess.ws.repo):
                if p:
                    out[os.path.realpath(p)] = sess.id
        return out

    async def forks_autoclean(self) -> Dict[str, Any]:
        """The optional daily cleanup (CODE_FORKS_AUTOCLEAN=1): the same safe
        rules as «Pulisci i fork uniti», on every project, git-only proofs
        (no PR data here), then the trash older than its retention."""
        res = await asyncio.to_thread(forks.cleanup, None, None, None, None, False, self.s,
                                      self.fork_sessions(), "autoclean")
        self.maint["last_forks"] = round(time.time())
        self.maint["last_forks_result"] = {"removed": [r["path"] for r in res["removed"]][:200],
                                           "errors": len(res["errors"]), "skipped": len(res["skipped"])}
        log.info("forks autoclean: %d removed, %d errors", len(res["removed"]), len(res["errors"]))
        return res

    async def maintenance_loop(self) -> None:
        """Background: orphan reconciliation every CODE_RECONCILE_S, the safe
        part of the stale-worktree cleanup every CODE_GC_INTERVAL_S (when
        CODE_WORKTREE_GC_DAYS > 0), the merged forks once a day when
        CODE_FORKS_AUTOCLEAN=1 (SPEC §86)."""
        next_gc = time.monotonic() + 60
        next_forks = time.monotonic() + 600
        while True:
            await asyncio.sleep(max(5.0, self.s.reconcile_s))
            try:
                await self.reconcile_orphans()
            except Exception:  # noqa: BLE001
                log.exception("reconcile")
            if self.s.gc_days > 0 and time.monotonic() >= next_gc:
                next_gc = time.monotonic() + self.s.gc_interval_s
                try:
                    await self.gc()
                except Exception:  # noqa: BLE001
                    log.exception("worktree gc")
            if self.s.forks_autoclean and time.monotonic() >= next_forks:
                next_forks = time.monotonic() + max(3600.0, self.s.forks_autoclean_interval_s)
                try:
                    await self.forks_autoclean()
                except Exception:  # noqa: BLE001
                    log.exception("forks autoclean")
