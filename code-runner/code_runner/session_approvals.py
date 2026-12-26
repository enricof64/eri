# SPDX-License-Identifier: MPL-2.0
"""Asking the owner: auto-approvals, the approval guard, refusals."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Dict, Optional

from . import approvalguard, asklist, taint
from .session_common import (
    KID_REFUSAL,
    _clip,
    log,
)


class ApprovalsMixin:
    """Asking the owner: auto-approvals, the approval guard, refusals."""

    async def _auto_approved(self, sess: Any, tool: str, args: str, reason: str,
                             read_only: bool = False, note: str = "") -> None:
        """The audit trail of an action approved without the phone: an
        `approval_resolved {auto: true}` and a timeline step."""
        rid = uuid.uuid4().hex
        ev: Dict[str, Any] = {"type": "approval_resolved", "request_id": rid, "approved": True,
                              "auto": True, "reason": reason, "tool": tool, "args": args}
        step: Dict[str, Any] = {"id": f"auto-{rid[:8]}", "kind": "auto_approved", "name": tool,
                                "args": args, "text": reason, "status": "ok"}
        if read_only:
            ev["readonly"] = step["readonly"] = True
        if note:
            step["note"] = note
        await self.emit(sess, ev)
        await self.emit(sess, {"type": "step", "step": step})

    async def _ask_owner(self, sess: Any, tool: str, reason: str, args: str,
                         remember_key: Optional[Dict[str, str]] = None, net_offer: bool = False,
                         category: str = "") -> tuple:
        """A phone approval through brain-assist (`approval_pending` →
        `approval_resolved`). Returns (approved, request id, reason).
        `remember_key`: the owner may approve this rule + path for the rest of
        the session (SPEC §97.5)."""
        meta = getattr(sess, "meta", None) or {}
        if meta.get("child_of"):
            # SPEC §779 (F3): a board child is headless. Nothing is asked, no card, no push: the answer is no, and the
            # card learns what it could not do (`blocked(approval)` when the child produced nothing else)
            meta.setdefault("kid_needed", {"tool": tool, "args": _clip(args, 160)})
            return False, "", KID_REFUSAL
        refused = await self._approval_guard(sess, tool, args)
        if refused is not None:
            return False, "", refused
        rid = uuid.uuid4().hex
        info = {"request_id": rid, "reason": reason, "tool": tool, "args": args}
        if meta.get("tainted"):
            # the session read text written by others (`taint.py`): the card says so, in every mode
            info["tainted"] = True
            info["args"] = args = f"{args}\n{taint.NOTE}"
        if category in asklist.CATEGORIES:
            info["category"] = category        # brain-assist counts the rate cap per category (approval policy)
        if remember_key is not None or net_offer:
            info["remember"] = True
        if net_offer:
            info["net_session"] = True     # «approva per la sessione» = internet for the session (§138.2)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        sess.pending[rid] = fut
        sess.pending_info[rid] = info
        before = dict(getattr(sess, "activity", None) or {})
        await self.set_status(sess, "waiting_approval")
        await self.set_activity(sess, "waiting_approval", tool=tool, args=_clip(args, 160))
        await self.emit(sess, {"type": "approval_pending", **info})
        try:
            res = await asyncio.wait_for(fut, self.s.approval_timeout_s)
        except asyncio.TimeoutError:
            res = {"approved": False, "reason": "no answer in time"}
        finally:
            sess.pending.pop(rid, None)
            sess.pending_info.pop(rid, None)
        remembered = bool(res.get("approved") and res.get("remember") and (remember_key is not None or net_offer))
        if remembered and remember_key is not None:
            self._add_rule(sess, remember_key, rid)
        if remembered and net_offer:
            await self.grant_net(sess, str(res.get("by") or ""), rid)
        await self.emit(sess, {"type": "approval_resolved", "request_id": rid,
                               "approved": bool(res.get("approved")), "reason": res.get("reason") or "",
                               **({"remembered": True} if remembered else {})})
        if sess.status == "waiting_approval":
            await self.set_status(sess, "running")
        if (getattr(sess, "activity", None) or {}).get("phase") == "waiting_approval" and before.get("phase"):
            await self.set_activity(sess, before.pop("phase"), **{k: v for k, v in before.items()
                                                                  if k not in ("since", "llm")})
        why = str(res.get("reason") or "")
        if not res.get("approved"):
            await self._approval_refused(sess, tool, args, why, float(res.get("retry_after_s") or 0))
        return bool(res.get("approved")), rid, why

    # ── SPEC §171: the approval limit, retries after a denial ───────────────
    @staticmethod
    def approval_pause(sess: Any) -> Optional[Dict[str, Any]]:
        """The session's approvals are paused by the rate limit, until `until`."""
        p = (getattr(sess, "meta", None) or {}).get("approval_pause")
        return p if isinstance(p, dict) and float(p.get("until") or 0) > time.time() else None

    async def _approval_guard(self, sess: Any, tool: str, args: str) -> Optional[str]:
        """The reason an approval is refused WITHOUT asking (no card, no push),
        or None to ask. The STOP_AT-th such refusal in a prompt ends the run."""
        pause = self.approval_pause(sess)
        why = None
        if pause is not None:
            why, stop = str(pause.get("reason") or approvalguard.LIMIT_PREFIX + ")"), "approval_limit"
        elif any(d["tool"] == tool and approvalguard.similar(d["args"], args)
                 for d in getattr(sess, "approval_denied", None) or []):
            why, stop = approvalguard.DENIED_AGAIN, "loop"
        if why is None:
            return None
        sess.approval_refusals = int(getattr(sess, "approval_refusals", 0) or 0) + 1
        await self.emit(sess, {"type": "approval_skipped", "tool": tool, "args": _clip(args, 300),
                               "reason": why, "count": sess.approval_refusals})
        if sess.approval_refusals >= approvalguard.STOP_AT:
            sess.approval_stop = stop
        return why

    async def _approval_refused(self, sess: Any, tool: str, args: str, why: str, retry_after_s: float) -> None:
        if approvalguard.is_limit(why):
            until = time.time() + approvalguard.pause_s(why, retry_after_s)
            sess.meta["approval_pause"] = {"until": round(until, 1), "reason": why}
            self.save(sess)
            sess.approval_refusals = int(getattr(sess, "approval_refusals", 0) or 0) + 1
            await self.emit(sess, {"type": "approval_limit", "until": round(until, 1), "reason": why,
                                   "tool": tool})
        elif why == approvalguard.DENIED:
            sess.approval_denied = (list(getattr(sess, "approval_denied", None) or []) +
                                    [{"tool": tool, "args": args}])[-20:]

    @staticmethod
    def _host_text(req: Dict[str, Any]) -> str:
        """The text of a host request the circumvention tripwire compares."""
        return str(req.get("command") or "") if req.get("op") == "exec" else str(req.get("path") or "")

    @staticmethod
    def _host_refused(sess: Any, reason: str, text: str) -> None:
        """A host request that needed approval because of the secrets denylist
        and was not approved: remembered for the tripwire."""
        if approvalguard.DENYLIST_MARK not in (reason or "") or not text:
            return
        paths = approvalguard.protected_paths(text)
        if paths:
            sess.host_refused = (list(getattr(sess, "host_refused", None) or [])
                                 + [{"text": text[:approvalguard.CMP_CHARS], "paths": paths}])[-10:]

    async def _circumvention_check(self, sess: Any, op: str, req: Dict[str, Any]) -> None:
        """SPEC §171: a refused protected command retried with only the
        protected file renamed past the denylist is flagged (`guard_warning`)."""
        refused = getattr(sess, "host_refused", None) or []
        if not refused or op not in ("exec", "write", "read", "ls"):
            return
        hit = approvalguard.circumvention(refused, self._host_text(req))
        if hit is None:
            return
        log.warning("session %s: secrets denylist circumvented by renaming %s -> %s",
                    getattr(sess, "id", "?"), hit["from"], hit["to"])
        await self.emit(sess, {"type": "guard_warning", "kind": "circumvention", "tool": f"host_{op}",
                               "from": hit["from"], "to": hit["to"],
                               "text": "a protected path was renamed to get past the secrets denylist"})

    @staticmethod
    def refused_text(why: str, default: str) -> str:
        """The agent's text for an approval that did not come back as a yes."""
        if approvalguard.is_limit(why):
            return approvalguard.limit_text(why)
        if why == approvalguard.DENIED_AGAIN:
            return why
        return default
