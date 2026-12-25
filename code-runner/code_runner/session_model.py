# SPDX-License-Identifier: MPL-2.0
"""The session state itself: activity snapshots, the GPU Slot, the Session dataclass and its errors."""

from __future__ import annotations

import asyncio
import collections
import os
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional

from . import modes
from .loopguard import LoopGuard
from .workspace import Workspace
from .session_common import (
    PLAN_TASKS_SHOWN,
)
from .session_text import (
    host_access_public,
    host_grant_applies,
)


ACTIVITY_SEQ_GAP = 1000
ACTIVE_STATES = ("queued", "running", "waiting_approval", "starting")
# phases the runner knows better than the egress proxy: an LLM snapshot only
# refreshes their `llm` detail (a compaction IS a model call: its tokens show)
STICKY_PHASES = ("queued", "starting", "tool", "waiting_approval", "compacting")
LLM_KEYS = ("model", "upstream", "tokens", "think_tokens", "tps", "ttft_ms", "prefill", "slots",
            "interactive", "loading", "usage", "last", "error", "calls", "call_ms",
            "lines")      # SPEC §195: the headlines of a long reasoning


def activity_public(a: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The activity as the clients get it: `elapsed_ms` in the phase instead of
    the server clock (the phone adds the time since it received it)."""
    if not a or not a.get("phase"):
        return None
    out = {k: v for k, v in a.items() if k != "since"}
    out["elapsed_ms"] = max(0, round((time.time() - float(a.get("since") or time.time())) * 1000))
    return out


class Slot:
    """The GPU slot: one prompt generating at a time, FIFO queue."""

    def __init__(self, size: int = 1):
        self.size = size
        self.active: List[str] = []
        self.waiting: Deque[str] = collections.deque()
        self._cond = asyncio.Condition()

    def position(self, sid: str) -> Optional[int]:
        try:
            return list(self.waiting).index(sid) + 1
        except ValueError:
            return None

    async def acquire(self, sid: str, on_wait: Callable[[int], Awaitable[None]]) -> None:
        async with self._cond:
            self.waiting.append(sid)
            try:
                while self.waiting[0] != sid or len(self.active) >= self.size:
                    await on_wait(self.position(sid) or 0)
                    await self._cond.wait()
            except BaseException:
                if sid in self.waiting:
                    self.waiting.remove(sid)
                self._cond.notify_all()
                raise
            self.waiting.popleft()
            self.active.append(sid)
            self._cond.notify_all()

    async def release(self, sid: str) -> None:
        async with self._cond:
            if sid in self.active:
                self.active.remove(sid)
            self._cond.notify_all()

    def length(self) -> int:
        return len(self.waiting)

    def state(self) -> Dict[str, Any]:
        return {"size": self.size, "active": list(self.active), "waiting": list(self.waiting)}


@dataclass
class Session:
    id: str
    owner: str
    task: str
    ws: Workspace
    model: str
    models: List[Dict[str, Any]]
    planner_model: Optional[str] = None
    engine: str = "pi"
    check: Optional[str] = None
    title: str = ""
    status: str = "idle"
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    runs: int = 0
    usage: Dict[str, int] = field(default_factory=lambda: {"llm_calls": 0, "input": 0, "output": 0,
                                                           "cache_read": 0})
    usage_by_model: Dict[str, Dict[str, int]] = field(default_factory=dict)
    error_code: Optional[str] = None
    context_info: Dict[str, Any] = field(default_factory=dict)
    last_text: str = ""
    last_outcome: Optional[str] = None
    pr_url: Optional[str] = None
    commit: Optional[str] = None
    error: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)
    # the workflow under Plan (SPEC §25.16): classic (no pipeline) | plan | task
    session_mode: str = "classic"
    plan: Dict[str, Any] = field(default_factory=dict)
    auto: Dict[str, Any] = field(default_factory=dict)
    # the session board (SPEC §779): {} until the first card; persisted with the session, gone with it
    board: Dict[str, Any] = field(default_factory=dict)
    # the mode (SPEC §25.22): classic | plan | semi_auto | full_auto
    code_mode: str = "classic"
    # the person who started the session (work space sessions only)
    actor: str = ""
    # the engine's context window in use (`context_usage` event, the clients' ring)
    context_usage: Dict[str, Any] = field(default_factory=dict)
    # runtime only
    seq: int = 0
    events: List[Dict[str, Any]] = field(default_factory=list, repr=False)
    task_handle: Optional[asyncio.Task] = field(default=None, repr=False)
    eng: Any = field(default=None, repr=False)
    pending: Dict[str, asyncio.Future] = field(default_factory=dict, repr=False)
    pending_info: Dict[str, Dict[str, Any]] = field(default_factory=dict, repr=False)
    queued_texts: List[str] = field(default_factory=list, repr=False)
    # kept index-aligned with queued_texts: the base64 images (SPEC: a follow-up's
    # or steer's images reach the model the same way a fresh message's do)
    queued_images: List[List[Dict[str, Any]]] = field(default_factory=list, repr=False)
    abort_requested: bool = False
    loop: LoopGuard = field(default_factory=LoopGuard, repr=False)
    # SPEC §171 (runtime only, per prompt): approvals refused without asking,
    # the requests denied in this prompt, the outcome that ends the run; the
    # host commands refused for the secrets denylist (per session)
    approval_refusals: int = field(default=0, repr=False)
    approval_denied: List[Dict[str, str]] = field(default_factory=list, repr=False)
    approval_stop: Optional[str] = field(default=None, repr=False)
    host_refused: List[Dict[str, Any]] = field(default_factory=list, repr=False)
    cond: Optional[asyncio.Condition] = field(default=None, repr=False)
    # budget display of the prompt running now (runtime only)
    prompt_t0: Optional[float] = field(default=None, repr=False)
    prompt_paused: float = field(default=0.0, repr=False)
    prompt_calls: int = field(default=0, repr=False)
    current_model: Optional[str] = field(default=None, repr=False)
    queue: Optional[Dict[str, int]] = field(default=None, repr=False)
    checking: bool = field(default=False, repr=False)
    budget_limits: Dict[str, Any] = field(default_factory=dict, repr=False)
    compaction_step: Optional[str] = field(default=None, repr=False)
    perm_options: List[str] = field(default_factory=list, repr=False)
    host_tools: bool = field(default=False, repr=False)
    # SPEC §27.9: host tools by project (CODE_HOST_PROJECTS) vs on request;
    # why they cannot be requested ('' = they can)
    host_always: bool = field(default=False, repr=False)
    host_request_why: str = field(default="", repr=False)
    full_access: bool = field(default=False, repr=False)
    # live activity (SPEC §90): what the agent does now; never persisted
    activity: Dict[str, Any] = field(default_factory=dict, repr=False)
    egress_tok: str = field(default="", repr=False)
    mcp_sid: str = field(default="", repr=False)    # egress MCP guard: id of this run's MCP token (not persisted)
    llm_follow: Optional[asyncio.Task] = field(default=None, repr=False)

    PERSIST = ("id", "owner", "task", "model", "models", "planner_model", "engine", "check", "title",
               "status", "created", "updated", "runs", "usage", "last_text", "last_outcome",
               "pr_url", "commit", "error", "meta", "usage_by_model", "error_code", "context_info",
               "session_mode", "plan", "auto", "context_usage", "code_mode", "actor", "board")

    def elapsed(self) -> float:
        """Seconds of the running prompt, approval waits excluded."""
        if self.prompt_t0 is None:
            return 0.0
        return max(0.0, time.monotonic() - self.prompt_t0 - self.prompt_paused)

    def budget(self) -> Dict[str, Any]:
        return {**self.budget_limits, "prompt_llm_calls": self.prompt_calls,
                "prompt_elapsed_s": round(self.elapsed(), 1)}

    def plan_public(self, tasks: bool = True) -> Optional[Dict[str, Any]]:
        """The plan as the clients see it (None outside plan/task mode)."""
        if self.session_mode not in modes.PLANNED and not self.plan.get("state"):
            return None
        p = self.plan
        lst = p.get("tasks") or []
        out = {k: p.get(k) for k in ("state", "change", "revision", "current", "error", "verify",
                                     "validation", "archived_as", "light", "init")}
        out.update(modes.progress(lst))
        if tasks:
            out["tasks"] = [{k: t.get(k) for k in ("id", "text", "done", "section")} for t in lst[:PLAN_TASKS_SHOWN]]
        return out

    def public(self) -> Dict[str, Any]:
        from .sessions import Manager  # lazy: sessions imports this module
        d = {k: getattr(self, k) for k in self.PERSIST}
        d["plan"] = self.plan_public()
        # SPEC §28.5: created without a task, waiting for the first message
        d["awaiting_first_message"] = not self.task
        d.pop("auto", None)
        # SPEC §779: never the whole board in the session's JSON (256 KiB): a compact line, and only when it is on
        d.pop("board", None)
        from .config import settings
        if settings().board_enabled:
            cards = self.board.get("cards") or []
            d["board"] = {"enabled": True, "state": self.board.get("state") or "idle",
                          "done": sum(1 for c in cards if c.get("column") == "done"), "total": len(cards)}
        d["context_usage"] = dict(self.context_usage) if self.context_usage else None
        if not self.actor:
            d.pop("actor", None)
        if modes.perm_of(self) in modes.AUTO_PERMS:
            d["auto"] = {"caps": dict(self.auto.get("caps") or {}), "used": dict(self.auto.get("used") or {})}
        cm = modes.code_mode_of(self)
        offered = list(self.perm_options or ("classic", "plan", "semi_auto"))
        d["code_mode"] = cm
        d["code_modes"] = offered
        d["plan_tasks"] = self.session_mode == "task"
        # the pre-#42 fields, for older clients
        d["permission_mode"] = modes.CODE_TO_PERMISSION[cm]
        d["permission_modes"] = [modes.CODE_TO_PERMISSION[m] for m in offered]
        grant = host_grant_applies(self)
        d["host_tools"] = self.host_tools or self.host_always or grant is not None
        d["host_access"] = host_access_public(self, grant)
        d["full_access"] = self.full_access        # the welcome banner says which regime (SPEC §90)
        d["net_access"] = Manager.net_access_public(self)   # SPEC §138: internet after a private read
        d["pr"] = self.meta.get("pr")              # SPEC §97: last known PR status (compact)
        d["session_rules"] = [{k: r.get(k) for k in ("tool", "reason", "path")}
                              for r in self.meta.get("session_rules") or []]
        d["activity"] = activity_public(self.activity) if self.status in ACTIVE_STATES else None
        d.update({"mode": self.ws.mode, "path": os.path.basename(self.ws.path),
                  "repo": os.path.basename(self.ws.repo) if self.ws.repo else None,
                  "branch": self.ws.branch, "base": self.ws.base, "seq": self.seq,
                  "pending_approvals": list(self.pending_info.values()),
                  "remotes": list(self.ws.extra.get("remotes") or []),
                  "base_branch": self.ws.extra.get("base_branch"),
                  "queue": self.queue if self.status == "queued" else None,
                  "budget": self.budget(),
                  "parked": bool(self.ws.extra.get("parked")),
                  "resumable": self.status == "idle" and (
                      self.last_outcome not in (None, "ok")
                      or self.plan.get("state") in ("blocked", "failed")
                      or (self.plan.get("state") == "exploring" and bool(self.plan.get("error")))),
                  "memory": self.context_info or None,
                  # SPEC §28: cloned for this session, fetch before the worktree, graph id
                  "cloned": self.ws.extra.get("cloned"), "fetch": self.ws.extra.get("fetch"),
                  "graph_repo": self.meta.get("graph_repo")})
        d["last_text"] = (self.last_text or "")[:4000]
        d["error"] = ({"code": self.error_code or "error", "message": self.error or ""}
                      if (self.error or self.error_code) and self.last_outcome not in (None, "ok") else None)
        return d


class SessionBusy(RuntimeError):
    """The session is running (HTTP 409 session.running)."""


class MergeRefused(RuntimeError):
    """A merge that cannot happen now (HTTP status + code, SPEC §97.4)."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
