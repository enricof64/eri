# SPDX-License-Identifier: MPL-2.0
"""Permission decisions for tool calls: policy, network access, categories and execution."""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from . import allowlist, approval_policy, asklist, autorules, classic_params, netguard
from . import engine as engines
from . import mcp_ctl, modes, readonly, taint, workspace
from .policy import ASK_TOOLS, DESTRUCTIVE_SCOPE, GIT_PUSH_ALONE_RX, WORKSPACE_SCOPE, Decision
from .session_common import (
    ModeError,
    _clip,
    log,
    full_command,
    summarize_args,
)
from .session_model import (
    Session,
)


class DecideMixin:
    """Permission decisions for tool calls: policy, network access, categories and execution."""

    async def _decide(self, sess: Session, q: Dict[str, Any]) -> Dict[str, Any]:
        """One permission decision, under the PERSON's params of this session (SPEC §856): `classic_params` is shared by the
        category rules, the known hosts and the guard's exceptions for the length of the call (and nothing else sees it)."""
        tok = classic_params.use(classic_params.from_meta(getattr(sess, "meta", None)))
        ptok = approval_policy.use(approval_policy.from_meta(getattr(sess, "meta", None)))
        try:
            out = await self._decide_inner(sess, q)
            if out.get("allow"):
                self._note_taint(sess, str(q.get("tool") or ""), q.get("args") or {})
            return out
        finally:
            approval_policy.restore(ptok)
            classic_params.restore(tok)

    async def _decide_inner(self, sess: Session, q: Dict[str, Any]) -> Dict[str, Any]:
        tool, args = q.get("tool") or "", q.get("args") or {}
        phase = sess.meta.get("phase")
        planned = sess.session_mode in modes.PLANNED
        perm = modes.perm_of(sess)
        if phase == "plan" and not planned and tool in ("write", "edit"):
            return {"allow": False, "reason": "Planning phase: do not modify files yet."}
        if tool in engines.SECRET_TOOLS:
            # their own request/answer (`eri.secret`) does the asking (the person's card, the phone approval of the command)
            return {"allow": True} if self.s.project_secrets else {"allow": False, "reason": "project secrets are off."}
        if self.host_allowed(sess) and self.policy.reaches_web(tool, args):
            # a session with the server's tools on must not browse: text from the web or from a third-party MCP server could carry an
            # injection into a session that can act as root. Full-auto asks nothing, so there it is refused; in the other modes
            # EVERY such call is a phone tap (never automatic, never remembered for the session).
            if modes.code_mode_of(sess) == "full_auto":
                return {"allow": False, "reason": "Web and third-party MCP tools are off while Full-auto has the server's tools on "
                                                  "(an injected page could steer a session that asks nothing). Do not retry it; "
                                                  "tell the owner, who can switch to Classic or Semi-auto or turn the server tools off."}
            summary = summarize_args(tool, args) or tool
            approved, _rid, why = await self._ask_owner(sess, tool, "web/third-party content while the server's tools are on",
                                                        summary, category=asklist.EXFIL_UNKNOWN)
            if not approved:
                return {"allow": False, "reason": self.refused_text(why, "Not approved by the owner. Do not retry it.")}
        d = self.policy.decide(tool, args, private_read=self._guard_on(sess, tool, args))
        # `git add` / `git commit` of a worktree session: performed by the runner
        # (the sandbox cannot write the main repository's git dir). The command
        # never runs, so the deny patterns, which guard what runs, do not apply
        # to it: a message may well say «docker» or «ssh».
        commit_req, commit_err = (autorules.git_commit_request(str(args.get("command") or ""))
                                  if tool == "bash" and sess.ws.mode == "worktree" else (None, ""))
        committing = commit_req is not None or bool(commit_err)
        if committing and (perm == "plan" or (planned and (
                phase in ("plan", "verify") or sess.plan.get("state") in modes.READONLY_STATES))):
            return {"allow": False, "reason": modes.PLAN_PERM_REASON + " Do not commit now; do not retry it."}
        if d.action == "deny" and not committing:
            return {"allow": False, "reason": f"Blocked by policy ({d.reason}). Do not retry it."}
        if planned and (phase in ("plan", "verify") or sess.plan.get("state") in modes.READONLY_STATES):
            # Plan/Task before execution: READ-ONLY (+ the plan files while planning)
            ok, why = modes.plan_decide(tool, args, sess.plan.get("change") if phase == "plan" else "")
            if not ok:
                return {"allow": False, "reason": why + " Do not retry it."}
        if perm == "plan" and not tool.startswith("host_") and tool != engines.HOST_ENABLE_TOOL:
            # permission Plan (SPEC §25.17): read-only; an OpenSpec planning phase
            # may still write its own change folder. host_* are gated in _host.
            change = sess.plan.get("change") if planned and phase == "plan" else ""
            ok, _why = modes.plan_decide(tool, args, change or "")
            if not ok:
                return {"allow": False, "reason": modes.PLAN_PERM_REASON + " Do not retry it."}
        try:
            tree = await asyncio.to_thread(workspace.fingerprint, sess.ws)
        except Exception:  # noqa: BLE001
            tree = "?"
        lg = sess.loop.check(tool, args, tree)
        if lg["action"] != "allow":
            await self.emit(sess, {"type": "step", "step": {
                "id": f"loop-{tool}", "kind": "loop_detected", "tool": tool, "count": lg["count"]}})
            return {"allow": False, "reason": lg["reason"], "terminate": lg["action"] == "stop"}
        if commit_err:
            return {"allow": False, "reason": f"Not committed: {commit_err}."}
        if commit_req is not None:
            return await self._runner_commit(sess, commit_req, summarize_args(tool, args))
        if d.action == "allow":
            self._note_private(sess, tool, args)
            await self._mcp_grant(sess, tool, args)
            return {"allow": True}
        summary = summarize_args(tool, args)
        if d.runner == "git_push" and not GIT_PUSH_ALONE_RX.match(str(args.get("command") or "")):
            return {"allow": False, "reason": "Run `git push` as a command of its own (no chaining, no "
                                              "substitutions): the runner performs the push after the "
                                              "owner's approval."}
        if (not d.no_auto and tool == "bash"
                and readonly.classify(str(args.get("command") or "")).readonly):
            # an `ask` rule matched a word (`git remote -v`, `grep -rn curl .`) but the
            # command provably only reads: no tap, logged as «auto (sola lettura)»
            await self._auto_approved(sess, tool, summary, "read-only", read_only=True)
            return {"allow": True}
        if (not d.no_auto and tool == "read" and d.reason == "read outside the workspace"
                and autorules.sandbox_read_ok(str(args.get("path") or args.get("file_path") or ""))):
            # SPEC §25.22: a read of the sandbox's own files never asks
            await self._auto_approved(sess, tool, summary, "read-only", read_only=True)
            return {"allow": True}
        cmd = str(args.get("command") or "") if tool == "bash" else ""
        if (not d.no_auto and tool == "bash" and d.reason == "git remote operation" and perm != "plan"
                and autorules.git_fetch_only(cmd)):
            # SPEC §97.2: fetch/pull of a named remote — a read of the remote, no tap
            await self._auto_approved(sess, tool, summary, "git fetch/pull")
            return {"allow": True}
        # SPEC §25.22: one capability set, a per-mode ask list
        mode = modes.code_mode_of(sess)
        cat, target = self._category(sess, tool, args, d, cmd)
        v = taint.verdict(asklist.verdict(mode, cat), mode, cat, sess.meta)
        if v == "block":
            return {"allow": False, "reason": f"Refused in {modes.CODE_MODE_LABELS[mode]} ({d.reason}). "
                                              "Propose it to the owner instead; do not retry it."}
        if v == "auto":
            out = await self._execute(sess, tool, args, d, summary, cat, target, cmd, how="auto")
            if out is not None:
                return out
        # ask: phone approval through brain-assist — unless the owner approved
        # the same rule for this session (SPEC §97.5)
        key = None if (d.no_auto or d.runner) else self._rule_key(tool, d.reason, "")
        if key is not None and self._rule_hit(sess, key) is not None:
            await self._auto_approved(sess, tool, summary, d.reason, note="approved for this session")
            return await self._execute(sess, tool, args, d, summary, cat, target, cmd, how="rule")
        # the CARD shows the whole command, not the 160-character summary (the tail of a command is where a payload sits);
        # a push card also shows what would be sent and the scanners' verdicts
        card = full_command(tool, args)
        if d.runner == "git_push":
            try:
                card = f"{card}\n---\n{await asyncio.to_thread(workspace.push_preview, sess.ws)}"
            except Exception:  # noqa: BLE001
                log.exception("session %s: push preview failed", sess.id)
        guard = d.no_auto and netguard.guarded(d.reason)
        if guard:
            # SPEC §138.2: the card offers «Consenti per la sessione» (internet
            # for the rest of the session) besides «Consenti solo questo»; the
            # session rule of the request's own kind comes with it
            base = d.reason[:-len(": " + netguard.GUARD_WHY)] if d.reason.endswith(netguard.GUARD_WHY) else ""
            key = self._rule_key(tool, base, "") if tool == "bash" and base else None
            approved, _rid, why = await self._ask_owner(sess, tool, d.reason, card, remember_key=key,
                                                        net_offer=True, category=cat)
        else:
            approved, _rid, why = await self._ask_owner(sess, tool, d.reason, card, remember_key=key, category=cat)
        if approved:
            return await self._execute(sess, tool, args, d, summary, cat, target, cmd, how="approved")
        return {"allow": False, "reason": self.refused_text(why, netguard.refusal(d.reason, why, guard))}

    # ── internet after a private read (SPEC §83.2, §138) ───────────────────
    @staticmethod
    def net_ok(sess: Any) -> Optional[Dict[str, Any]]:
        """The owner's «Consenti internet per questa sessione», while it holds."""
        g = (getattr(sess, "meta", None) or {}).get("net_ok")
        return g if isinstance(g, dict) else None

    def _guard_on(self, sess: Session, tool: str, args: Dict[str, Any]) -> bool:
        """Does the exfiltration guard apply to this call? Not before a private
        read, not once the owner allowed internet for the session, and not for
        a plain download from a public artifact host (SPEC §138.1)."""
        if not sess.meta.get("private_read") or self.net_ok(sess) is not None:
            return False
        if not netguard.public_download(tool, args, self.s.exfil_download_hosts):
            return True
        if tool == "bash" and netguard.uses_git(str(args.get("command") or "")):
            # the session's global git config must still be the runner's own
            try:
                with open(os.path.join(self._dir(sess.id), "agent", "gitconfig"), encoding="utf-8") as f:
                    text: Optional[str] = f.read()
            except FileNotFoundError:
                text = None
            except OSError:
                return True
            if not netguard.gitconfig_clean(text):
                return True
        log.info("session %s: public download after a private read, normal decision: %s", sess.id,
                 _clip(summarize_args(tool, args), 160))
        return False

    @staticmethod
    def net_access_public(sess: Any) -> Optional[Dict[str, Any]]:
        """`net_access` for the clients (full access only): `open` (no private
        read yet), `guarded` (every outbound request asks), `on` (allowed for
        the session, with who/when)."""
        from .sessions import Manager  # lazy: sessions imports this module
        if not getattr(sess, "full_access", False):
            return None
        g = Manager.net_ok(sess)
        if g is not None:
            return {"state": "on", "by": g.get("by") or None, "at": g.get("at")}
        return {"state": "guarded" if (getattr(sess, "meta", None) or {}).get("private_read") else "open"}

    async def grant_net(self, sess: Session, by: str, request_id: str) -> Dict[str, Any]:
        """Lift the exfiltration guard for the rest of the session, AFTER the
        owner approved it on the phone (`request_id`): never on the model's word."""
        if not request_id:
            raise ModeError("net.approval", "internet for the session needs a phone approval", 403)
        g = {"by": (by or "").strip().lower()[:100], "at": round(time.time()), "approval": request_id[:64]}
        sess.meta["net_ok"] = g
        self.save(sess)
        log.info("session %s: internet allowed for the session (by %s, approval %s)", sess.id, g["by"] or "?",
                 g["approval"])
        await self.emit(sess, {"type": "net_access", **(self.net_access_public(sess) or {"state": "on"})})
        await self.emit(sess, {"type": "step", "step": {
            "id": f"net-{uuid.uuid4().hex[:8]}", "kind": "net_access", "state": "on", "name": g["by"],
            "text": "Internet allowed for this session", "status": "ok"}})
        return self.net_access_public(sess) or {"state": "on"}

    async def revoke_net(self, sess: Session, by: str) -> Dict[str, Any]:
        """«Revoca internet»: the guard is back at once (no approval: it only
        takes power away). A request already approved still runs."""
        had = sess.meta.pop("net_ok", None)
        self.save(sess)
        if had is not None:
            log.info("session %s: internet for the session revoked (by %s)", sess.id, (by or "?")[:100])
            await self.emit(sess, {"type": "net_access", **(self.net_access_public(sess) or {"state": "off"})})
            await self.emit(sess, {"type": "step", "step": {
                "id": f"net-{uuid.uuid4().hex[:8]}", "kind": "net_access", "state": "off",
                "name": (by or "").strip().lower()[:100], "text": "Internet revoked", "status": "ok"}})
        return self.net_access_public(sess) or {"state": "off"}

    async def net_access(self, sid: str, enable: bool, by: str) -> Dict[str, Any]:
        """`POST /sessions/{id}/net-access`: «Revoca internet» from the app or
        the web. Turning it on goes only through the approval card."""
        sess = self.get(sid)
        if enable:
            raise ModeError("net.approval", "internet for the session is allowed from the approval card "
                                            "(«Consenti per la sessione»)", 403)
        return {"net_access": await self.revoke_net(sess, by)}

    def _known_hosts(self, sess: Session) -> List[str]:
        """The owner's destinations: CODE_KNOWN_HOSTS + the hosts of the
        repository's remotes (the forges and registries are in `asklist`)."""
        rem = json.dumps(sess.ws.extra.get("remotes") or [], ensure_ascii=False)
        # + the hosts this person added to the plain-GET list (validated public names, SPEC §856)
        return list(self.s.known_hosts) + asklist.hosts_in(rem) + list(classic_params.from_meta(getattr(sess, "meta", None)).known_hosts_extra)

    def _category(self, sess: Session, tool: str, args: Dict[str, Any], d: Decision,
                  cmd: str) -> tuple:
        """(risk category of `asklist`, push target) of a policy `ask`."""
        if d.runner == "git_push":
            words = autorules._words(cmd) or []
            target = asklist.push_target(words, sess.ws.branch or "")
            return asklist.push_category(target, str(sess.ws.extra.get("base_branch") or "main")), target
        if d.no_auto:
            # the exfiltration guard (§83.2): only an unknown destination asks in Semi-/Full-auto
            text = cmd or json.dumps({k: args.get(k) for k in ("url", "urls", "query") if args.get(k)})
            return asklist.exfil_category(d.reason, text, self._known_hosts(sess)), None
        if tool == "bash" and d.reason == "delete outside the workspace":
            return asklist.DELETE_OUTSIDE, None
        if d.scope == DESTRUCTIVE_SCOPE:
            return asklist.GIT_REWRITE, None
        if tool in ASK_TOOLS:
            return asklist.CHILD_AGENT, None
        if self.policy._is_mcp(tool):
            # the code world (tickets, the coding journal) is not personal data: Semi-auto lets it through, memories,
            # reminders, contacts and every other MCP server still ask
            srv = self.policy._mcp_server(tool, args)
            return (asklist.MCP_CODE_WRITE if srv == "eri-coding" else asklist.MCP_WRITE), None
        if d.scope == WORKSPACE_SCOPE:
            return asklist.LOCAL, None
        # SPEC §855: what a sandbox command actually does decides, not the word that matched
        if d.reason in autorules.SANDBOX_LOCAL_REASONS:
            return asklist.SANDBOX_LOCAL, None
        member = not approval_policy.current().admin
        if tool == "bash" and d.reason in ("network tool", "network/package via python"):
            if member:
                # a member: ONE structured curl GET (exact flags, literal http(s) URLs to a host the owner knows), never wget
                known = self._known_hosts(sess) + list(asklist.REGISTRIES) + list(asklist.FORGES)
                if allowlist.curl_get(cmd, hosts_ok=lambda h: asklist.known_host(h, known), hardened=False):
                    return asklist.NET_READ, None
            elif asklist.net_read_only(cmd, self._known_hosts(sess)):
                return asklist.NET_READ, None
        if tool == "bash" and d.reason == "forge CLI" and (allowlist.gh_read(cmd) if member else asklist.forge_read_only(cmd)):
            return asklist.FORGE_READ, None
        return asklist.SANDBOX, None

    async def _execute(self, sess: Session, tool: str, args: Dict[str, Any], d: Decision, summary: str,
                       cat: str, target: Optional[tuple], cmd: str, how: str) -> Optional[Dict[str, Any]]:
        """Run an `ask` that needs no tap (`how` auto) or was approved: the
        automatic safety first (a snapshot of the workspace before a history
        rewrite), the audit, then the action (the runner pushes). None = the
        safety net failed for an automatic approval: ask the phone instead."""
        safety: Dict[str, Any] = {}
        if cat == asklist.GIT_REWRITE:
            try:
                safety = await asyncio.to_thread(workspace.snapshot, sess.ws, "a history rewrite in the session worktree")
            except Exception as e:  # noqa: BLE001
                log.warning("session %s: snapshot before a history rewrite failed (%s)", sess.id, type(e).__name__)
                if how == "auto":
                    return None
        if how == "auto":
            used = sess.auto.setdefault("used", {})
            used["auto_approved"] = int(used.get("auto_approved") or 0) + 1
            note = f"snapshot {safety['ref']}" if safety.get("ref") else ""
            await self._auto_approved(sess, tool, summary, d.reason, note=note)
        if cat in asklist.RISKY:
            self._risky(sess, cat, tool, summary, how, safety)
        if d.runner == "git_push":
            return await self._runner_push(sess, target)
        self._note_private(sess, tool, args)
        await self._mcp_grant(sess, tool, args)
        return {"allow": True}

    async def _mcp_grant(self, sess: Session, tool: str, args: Dict[str, Any]) -> None:
        """Egress MCP guard: the call the gate just let through gets a one-time proof the proxy will honour
        (a script in the sandbox cannot mint one). No-op when the guard is off."""
        sid = getattr(sess, "mcp_sid", "")
        if sid and mcp_ctl.active(self.s):
            await mcp_ctl.grant(self.s, sid, self.policy, tool, args)

    def _risky(self, sess: Session, cat: str, tool: str, what: str, how: str,
               safety: Optional[Dict[str, Any]] = None) -> None:
        """The audit of a risky action that ran: the end-of-run summary
        (`done.risky`) and the session log (SPEC §25.22)."""
        row = {"at": round(time.time()), "category": cat, "tool": tool, "what": _clip(what, 200), "how": how,
               **({"safety": {k: v for k, v in safety.items() if k in ("ref", "sha", "backup", "backup_tag",
                                                                         "backup_sha", "bak")}}
                  if safety else {})}
        meta = getattr(sess, "meta", None)
        if isinstance(meta, dict):
            run = meta.setdefault("risky_run", [])
            run.append(row)
            del run[:-100]
        log.info("session %s: risky action %s (%s, %s): %s", sess.id, cat, tool, how, _clip(what, 160))

    def _note_taint(self, sess: Session, tool: str, args: Dict[str, Any]) -> None:
        """A call that read text written by strangers has just been let through: the session is tainted for good (see `taint.py`)."""
        cls = taint.tool_class(self.policy, tool, args)
        if cls and taint.mark(sess.meta, cls, time.time()):
            self.save(sess)
            log.info("session %s: tainted by a read of untrusted content (%s)", sess.id, cls)

    def _note_private(self, sess: Session, tool: str, args: Dict[str, Any]) -> None:
        """Full access: the session read the owner's private data — from now
        on outbound requests that can carry data ask the phone (SPEC §83.2)."""
        if self.s.full_access and not sess.meta.get("private_read") \
                and self.policy.reads_private(tool, args) and not autorules.code_context_read(self.policy, tool, args):
            sess.meta["private_read"] = True
            self.save(sess)
