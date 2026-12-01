# SPDX-License-Identifier: AGPL-3.0-only
"""The agent roster with live status (SPEC §425, work package W5).

`derive` is pure and cheap: the state is computed from rows that already exist (schedules, their runs, the
proposals, the pending approvals of the agent's home conversation), never written by a model and never stored.

State precedence (first that applies):

1. `working`          a run of one of the agent's schedules is `running` (detail: the schedule's name; the step is
                      not known before the run ends, so it is not shown);
2. `waiting_for_you`  a pending proposal or approval of this agent waits for a person;
3. `paused`           autonomy `off`, or the agent has schedules and every one of them is disabled;
4. `idle`             everything else (autonomous, nothing running, nothing waiting).

A waiting item beats `paused` on purpose: a paused agent that still has something for you must say so.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from . import autonomy, caps, home

log = logging.getLogger("brain-assist.agents.roster")

STATES = ("idle", "working", "waiting_for_you", "paused")


def derive(level: str, schedules: List[Dict[str, Any]], running_names: List[str], pending_approvals: int,
           pending_proposals: int) -> Dict[str, str]:
    """`{"state", "detail"}` from plain facts (no I/O)."""
    if running_names:
        return {"state": "working", "detail": running_names[0]}
    if pending_approvals > 0 or pending_proposals > 0:
        return {"state": "waiting_for_you", "detail": ""}
    if level not in ("read", "propose", "act") or (schedules and not any(s.get("enabled") for s in schedules)):
        return {"state": "paused", "detail": ""}
    return {"state": "idle", "detail": ""}


def _safe(default: Any, fn, *a: Any) -> Any:
    try:
        return fn(*a)
    except Exception:  # noqa: BLE001 - one source failing never empties the roster
        log.exception("roster source")
        return default


def _pending_approvals(owner: str, space_id: Optional[str], person: str, cid: Optional[str]) -> int:
    if not cid:
        return 0
    from .. import approvals
    if space_id:
        where, args = "owner=? AND space_id=? AND requested_by=?", (owner, space_id, person)
    else:
        where, args = "owner=? AND space_id IS NULL", (owner,)
    rows = approvals._rows(f"SELECT COUNT(*) AS n FROM approvals WHERE status='pending' AND conversation_id=? AND {where}",
                           (cid, *args))
    return int(rows[0]["n"]) if rows else 0


def entry(agent: Dict[str, Any], *, owner: str, space_id: Optional[str], person: str, schedules: List[Dict[str, Any]],
          running: List[Dict[str, Any]], proposals: int, can_edit: bool, last_run: Optional[Dict[str, Any]],
          now: Optional[float] = None) -> Dict[str, Any]:
    """One roster row of an agent for `person` (see the contract's JSON)."""
    now = time.time() if now is None else now
    meta = agent.get("meta") or {}
    level = autonomy.effective(meta)
    conv = _safe(None, home.find, owner, agent["id"], space_id, person)
    cid = conv["id"] if conv else None
    approvals = _safe(0, _pending_approvals, owner, space_id, person, cid)
    by_id = {s["id"]: s for s in schedules}
    names = [by_id[r["schedule_id"]]["name"] for r in running if r.get("schedule_id") in by_id]
    st = derive(level, schedules, names, approvals, proposals if can_edit else 0)
    nxt = [s["next_run"] for s in schedules if s.get("enabled") and s.get("next_run")]
    out = {"id": agent["id"], "name": agent.get("name") or "", "emoji": agent.get("emoji"), "color": agent.get("color"),
           "state": st["state"], "detail": st["detail"], "autonomy": autonomy.level_of(meta),
           "pending": {"approvals": approvals, "proposals": proposals if can_edit else 0},
           "last_run": ({"status": last_run.get("status"), "at": last_run.get("finished") or last_run.get("created")}
                        if last_run else None),
           "next_run": min(nxt) if nxt else None, "home_conversation": cid,
           "usage": caps.meter(agent, now)}
    if last_run and last_run.get("error") and last_run.get("status") in ("failed", "interrupted"):
        out["last_error"] = str(last_run["error"])[:200]
    return out
