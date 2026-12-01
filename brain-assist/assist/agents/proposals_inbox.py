# SPDX-License-Identifier: AGPL-3.0-only
"""Proposals inbox helpers (SPEC §423): the cross-agent summary, the age of a proposal and the push.

Nothing here decides or executes a proposal: that stays in `routes._decide` (strong approver, the person the run
acted for, claim-once). Every behaviour is behind a flag read at call time and OFF by default; off = today's code
path. Text from agents and tools is data: it is only counted, labelled and shown, never obeyed."""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

log = logging.getLogger("assist.agents.proposals_inbox")

INBOX_ENV = "AGENT_PROPOSALS_INBOX"
PUSH_ENV = "AGENT_PROPOSALS_PUSH"
_PUSHED_MAX = 512
_pushed: Dict[str, float] = {}
_tasks: set = set()                      # keeps the fire-and-forget pushes alive until done          # run id -> when the one push of that run left


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def inbox_enabled() -> bool:
    return _flag(INBOX_ENV)


def push_enabled() -> bool:
    return _flag(PUSH_ENV)


def capabilities() -> Dict[str, Any]:
    """Flags the clients may show, added to the catalogue's `autonomy` block ONLY when on (off: nothing added)."""
    return {"proposals_inbox": True} if inbox_enabled() else {}


def schedule_push(store: Any, agent_id: str, person: str, space_id: Optional[str], run_id: str) -> None:
    """Called by `autonomy.add_proposal` (sync) after a proposal was recorded: fire-and-forget, never raises,
    nothing at all when the flag is off or no event loop is running."""
    if not push_enabled():
        return
    try:
        import asyncio
        loop = asyncio.get_running_loop()
        ag = store.get(agent_id) or {}
        sp = {"id": space_id, "name": space_id} if space_id else None
        task = loop.create_task(push_once_per_run(person, str(ag.get("name") or ""), run_id, sp))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    except Exception:  # noqa: BLE001 - a push that cannot be scheduled never fails the run
        log.debug("proposal push not scheduled", exc_info=True)


def decorate(row: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    """Additive field `age_s` on a proposal of the list (flag off: the row, untouched)."""
    if not inbox_enabled():
        return row
    now = time.time() if now is None else now
    return {**row, "age_s": max(0, int(now - float(row.get("created") or now)))}


def summary(rows: List[Dict[str, Any]], names: Dict[str, str]) -> Dict[str, Any]:
    """`rows`: the PENDING proposals this person may decide (already filtered by who and space)."""
    by: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        g = by.setdefault(r["agent_id"], {"agent_id": r["agent_id"], "name": names.get(r["agent_id"], ""),
                                          "pending": 0, "oldest": None})
        g["pending"] += 1
        c = float(r.get("created") or 0)
        if g["oldest"] is None or c < g["oldest"]:
            g["oldest"] = c
    groups = sorted(by.values(), key=lambda g: (-g["pending"], g["name"]))
    for g in groups:
        g["oldest"] = int(g["oldest"]) if g["oldest"] is not None else None
    return {"pending": len(rows), "by_agent": groups}


def _in_quiet(uid: str, now: float) -> bool:
    try:
        from ..proactive import engine, prefs, rules
        p = prefs.get(uid)
        return bool(rules.in_quiet(engine._local(now), p["quiet_start"], p["quiet_end"]))
    except Exception:  # noqa: BLE001 - unreadable prefs must not swallow or break a push
        return False


async def push_once_per_run(person: str, agent_name: str, run_id: str, space: Optional[Dict[str, str]] = None,
                            now: Optional[float] = None) -> bool:
    """ONE push per run that created proposals, outside quiet hours. Returns True when sent.
    The proposal stays in the inbox and the digest either way."""
    if not push_enabled() or not person or not run_id:
        return False
    now = time.time() if now is None else now
    if run_id in _pushed:
        return False
    if len(_pushed) >= _PUSHED_MAX:
        for k in sorted(_pushed, key=_pushed.get)[:_PUSHED_MAX // 2]:  # type: ignore[arg-type]
            _pushed.pop(k, None)
    _pushed[run_id] = now
    if _in_quiet(person, now):
        return False
    from .. import notify, user_texts
    try:
        res = await notify.notify(
            person, {"title": user_texts.t("proposal_push_title"),
                     "body": user_texts.t("proposal_push_body", agent=agent_name or user_texts.t("an_agent"))},
            category="job", source="agent:proposal", **({"space": space} if space else {}))
        return bool(getattr(res, "delivered", False))
    except Exception:  # noqa: BLE001 - a push that fails never fails the run
        log.warning("proposal push failed", exc_info=True)
        return False


def reset() -> None:
    _pushed.clear()
