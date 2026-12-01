# SPDX-License-Identifier: AGPL-3.0-only
"""Advisor offer, graph tool, Auto caps, budget warnings, extensions and per-session approval rules."""

from __future__ import annotations

import os
import time
from typing import Any, Dict, Optional

from . import modes
from . import graph as graph_mod
from .session_common import (
    ADVISOR_OFFER_TEXT,
    ADVISOR_OFFER_TOOL,
    ADVISOR_RESUME_TEXT,
    NO_ADVISOR_MODEL,
    _clip,
    advisor_of,
    log,
)
from .session_model import (
    Session,
)


class LimitsMixin:
    """Advisor offer, graph tool, Auto caps, budget warnings, extensions and per-session approval rules."""

    async def _advisor_offer(self, sess: Session, ev: Dict[str, Any]) -> str:
        """SPEC §203: the pi-advisor crash offer. The sandbox's executor keeps failing and the advisor is off:
        ask the person on the phone (an approval, like any other: push, rate limit, «denied again» guard,
        timeout = no) whether to turn on an API advisor for this session. Returns what the extension is told:
        `yes` (on from the next run: the engine's tools and models are fixed per run, and a paid model is NEVER
        pre-authorised in the sandbox's token), `none` (the person has no API model to use) or `no`.
        The consent text lives in `args` (stable, so a «no» is not asked again); the crash reason is `reason`."""
        if advisor_of(sess) is not None:
            return "no"                       # already on: nothing to offer
        reason = _clip(" ".join(str(ev.get("reason") or "").split()), 200)
        approved, _rid, why = await self._ask_owner(
            sess, ADVISOR_OFFER_TOOL, _clip("the local model is struggling: " + reason, 160), ADVISOR_OFFER_TEXT)
        if approved:
            # when this run ends, the next one starts by itself (see `_run`), now with the advisor on
            sess.meta["advisor_resume"] = ADVISOR_RESUME_TEXT
            return "yes"
        return "none" if str(why).startswith(NO_ADVISOR_MODEL) else "no"

    async def _graph(self, sess: Session, ev: Dict[str, Any]) -> Dict[str, Any]:
        """The sandbox's graph_* / coding_sessions tools: the runner asks the
        eri-coding MCP (its own token, never in the sandbox). Read-only."""
        default = sess.meta.get("graph_repo") or graph_mod.repo_slug(os.path.basename(sess.ws.repo or sess.ws.path))
        req = ev.get("req") or {}
        if sess.meta.get("space_id"):
            # a WORK space's session (brain-assist SPEC §55) reads the graph of
            # its own repository only: the other graphs are other projects'
            op = str(req.get("op") or "")
            repo = str(req.get("repo") or "").strip()
            if op == "repos":
                return {"ok": True, "output": f"1 repo (this session's): {default}"}
            if repo and graph_mod.repo_slug(repo) != default:
                return {"ok": False, "error": f"this session can read only the graph of {default!r}"}
        return await graph_mod.execute(req, default, sess.owner, self.s, session_id=str(sess.id),
                                       turn_id=sess.meta.get("docs_turn"))

    def _auto_cap(self, sess: Session, wall: Optional[float] = None) -> Optional[str]:
        """Semi-auto / Full-auto per session (SPEC §25.22): the operator's caps
        (0 = none, the default) stop the run ('cap'); N failed tool calls in a
        row PAUSE it ('paused', resumed with a message or «Riprendi»)."""
        caps, used = sess.auto.get("caps") or {}, sess.auto.get("used") or {}
        if caps.get("failures") and int(used.get("failures") or 0) >= int(caps["failures"]):
            sess.error_code = "auto.paused_failures"
            sess.error = (f"Paused: {caps['failures']} failed tool calls in a row. Look at the last errors, "
                          "then resume to continue.")
            return "paused"
        hit = None
        if wall is not None and caps.get("wall_s") and wall >= float(caps["wall_s"]):
            hit = ("auto.cap_wall", f"Auto mode: {int(float(caps['wall_s']) // 60)} min of agent time used up")
        elif caps.get("llm_calls") and int(used.get("llm_calls") or 0) >= int(caps["llm_calls"]):
            hit = ("auto.cap_calls", f"Auto mode: {caps['llm_calls']} LLM calls used up")
        if hit is None:
            return None
        sess.error_code, sess.error = hit
        return "cap"

    # ── limits: «+1 h» and the early warning (SPEC §97.3) ──────────────────
    def _reset_prompt_limits(self, sess: Session) -> None:
        """The limits of the prompt starting now: the configured ones plus
        every «+1 h» of this session; the prompt warnings may fire again."""
        extra_s = float(sess.meta.get("extend_s") or 0)
        extra_c = int(sess.meta.get("extend_llm_calls") or 0)
        sess.budget_limits = {"wall_s": self.s.wall_s + extra_s, "max_llm_calls": self.s.max_llm_calls + extra_c}
        if extra_s:
            sess.budget_limits["extended_s"] = extra_s
        sess.meta["budget_warned"] = [w for w in sess.meta.get("budget_warned") or []
                                      if not str(w).startswith("prompt_")]
        if (sess.auto.get("used") or {}).get("failures"):
            sess.auto["used"]["failures"] = 0      # a new prompt resumes a paused session
        sess.meta["risky_run"] = []                # the risky actions of this run (`done.risky`)

    async def _warn(self, sess: Session, limit: str, remaining: float, unit: str) -> None:
        warned = sess.meta.setdefault("budget_warned", [])
        if limit in warned:
            return
        warned.append(limit)
        await self.emit(sess, {"type": "budget_warning", "limit": limit,
                               "remaining": max(0, int(remaining)), "unit": unit})

    async def _time_warnings(self, sess: Session, prompt_left: float, prompt_used: float) -> None:
        w = self.s.warn_s
        if w <= 0:
            return
        if 0 < prompt_left <= w < float(sess.budget_limits.get("wall_s") or 0) / 2:
            await self._warn(sess, "prompt_wall", prompt_left, "s")
        if modes.perm_of(sess) in modes.AUTO_PERMS and sess.auto.get("caps"):
            cap = float(sess.auto["caps"].get("wall_s") or 0)
            left = cap - float((sess.auto.get("used") or {}).get("wall_s") or 0) - prompt_used
            if cap and 0 < left <= w < cap / 2:
                await self._warn(sess, "auto_wall", left, "s")

    async def _call_warnings(self, sess: Session, prompt_left: int) -> None:
        w = self.s.warn_llm_calls
        if w <= 0:
            return
        if 0 < prompt_left <= w < int(sess.budget_limits.get("max_llm_calls") or 0) / 2:
            await self._warn(sess, "prompt_calls", prompt_left, "calls")
        if modes.perm_of(sess) in modes.AUTO_PERMS and sess.auto.get("caps"):
            cap = int(sess.auto["caps"].get("llm_calls") or 0)
            left = cap - int((sess.auto.get("used") or {}).get("llm_calls") or 0)
            if cap and 0 < left <= w < cap / 2:
                await self._warn(sess, "auto_calls", left, "calls")

    async def extend(self, sid: str, by: str = "") -> Dict[str, Any]:
        """«+1 h» from the app: the Auto caps of the session and the limits of
        every prompt (also the one running) grow by CODE_EXTEND_S /
        CODE_EXTEND_LLM_CALLS. An owner action: no phone approval."""
        sess = self.get(sid)
        if sess.status in ("finished", "discarded"):
            raise RuntimeError("session is closed")
        secs, calls = self.s.extend_s, self.s.extend_llm_calls
        sess.meta["extend_s"] = float(sess.meta.get("extend_s") or 0) + secs
        sess.meta["extend_llm_calls"] = int(sess.meta.get("extend_llm_calls") or 0) + calls
        if sess.prompt_t0 is not None:            # the prompt running now
            sess.budget_limits["wall_s"] = float(sess.budget_limits.get("wall_s") or self.s.wall_s) + secs
            sess.budget_limits["max_llm_calls"] = int(sess.budget_limits.get("max_llm_calls")
                                                      or self.s.max_llm_calls) + calls
            sess.budget_limits["extended_s"] = sess.meta["extend_s"]
        auto = None
        if modes.perm_of(sess) in modes.AUTO_PERMS:
            self._init_mode(sess)
            caps = sess.auto.setdefault("caps", {})
            # 0 = no cap: an extension never turns «no cap» into one
            if caps.get("wall_s"):
                caps["wall_s"] = float(caps["wall_s"]) + secs
            if caps.get("llm_calls"):
                caps["llm_calls"] = int(caps["llm_calls"]) + calls
            auto = {"caps": dict(caps), "used": dict(sess.auto.get("used") or {})}
        sess.meta["budget_warned"] = []
        log.info("session %s: limits extended by %ss / %s calls (by %s)", sess.id, int(secs), calls, by or "?")
        self.save(sess)
        await self.emit(sess, {"type": "extended", "by": by, "seconds": int(secs), "llm_calls": calls})
        return {"extended_s": int(secs), "extended_llm_calls": calls, "auto": auto, "budget": sess.budget()}

    # ── «approva per questa sessione» (SPEC §97.5) ─────────────────────────
    # bash `ask` reasons that may be approved for the rest of a session: each
    # one runs inside the sandbox (an MCP write is per tool name). Never: a
    # push, a forge CLI, a publish, a delete outside the workspace, destructive
    # git, a child agent, anything under the exfiltration guard.
    REMEMBER_BASH = ("package install", "one-shot package runner", "inline interpreter code", "network tool",
                     "network/package via python")
    MAX_SESSION_RULES = 20

    def _rule_key(self, tool: str, reason: str, path: str) -> Optional[Dict[str, str]]:
        if tool == "host_write" and path:
            return {"tool": tool, "reason": reason, "path": os.path.normpath(path)}
        if tool == "host_exec" and reason.startswith(("host_unchecked:", "host_exec:")):
            return {"tool": tool, "reason": reason, "path": ""}      # SPEC §744: an exec the check cannot see through
        if tool == "bash" and reason in self.REMEMBER_BASH:
            return {"tool": tool, "reason": reason, "path": ""}
        if reason.startswith("MCP write: ") and reason != "MCP write: unknown tool":
            return {"tool": tool, "reason": reason, "path": ""}
        return None

    @staticmethod
    def _rule_hit(sess: Session, key: Optional[Dict[str, str]]) -> Optional[str]:
        """The approval id of a session rule equal to `key` (tool, reason and
        exactly the same path), else None."""
        if key is None:
            return None
        for r in (getattr(sess, "meta", None) or {}).get("session_rules") or []:
            if all(r.get(k) == key[k] for k in ("tool", "reason", "path")):
                return str(r.get("approval") or "rule")
        return None

    def _add_rule(self, sess: Session, key: Dict[str, str], rid: str) -> None:
        if not isinstance(getattr(sess, "meta", None), dict):
            return
        rules = sess.meta.setdefault("session_rules", [])
        if self._rule_hit(sess, key) is None and len(rules) < self.MAX_SESSION_RULES:
            rules.append({**key, "approval": rid, "at": round(time.time())})
            log.info("session %s: %s %r approved for the session (%s)", sess.id, key["tool"], key["reason"],
                     key["path"] or "workspace")
            self.save(sess)
