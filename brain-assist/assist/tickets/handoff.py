# SPDX-License-Identifier: MPL-2.0
"""Hand-off records on tickets, brain-assist's half (SPEC §427): who may be handed work, the wake lane that runs
an assignment, and the restart rule after a crash.

The record itself (tree, events, authorization of who may report) lives in eri-brain-api (``tickets.py``, migration
0019); the pure rules in ``brain_core.scopes.assignments``. Here:

* the flag ``AGENT_HANDOFF_RECORD`` (off = every route answers 404 and no tool is offered);
* ``allowed_target``: an agent hands off only to agents it may *consult* (``can_consult`` on the caller,
  ``callable`` on the callee, SPEC §264.5), in the same space and for the same person;
* the wake lane: ``run_assignment`` reports ``running`` -> ``done|failed`` to eri-brain-api as the assignee, through a
  runner the host registers (``set_runner``); with no runner an assignment simply stays queued;
* ``recover``: after a restart, each ``running`` assignment is cut. eri-brain-api decides atomically: re-run ONCE with
  the note «check what you already did before repeating any step», the second cut marks it failed with the
  warning that some steps may have taken effect, and the requester is pushed. Never a third try.

Nothing here closes a ticket: a finished assignment leaves the ticket where it is (SPEC §423: a person closes it).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional

from .. import brain, http, spaces
from ..errors import ApiError
from . import client

log = logging.getLogger("brain-assist.tickets.handoff")

FLAG = "AGENT_HANDOFF_RECORD"
# Copies of brain_core.scopes.assignments (the brain-assist image has no brain_core but instance.py;
# tests/test_ticket_handoff.py keeps the two in step).
RESTART_NOTE = "check what you already did before repeating any step"
FAIL_WARNING = "interrupted twice by a restart: some steps may have taken effect"
Runner = Callable[[Dict[str, Any], str], Awaitable[str]]
_RUNNER: Optional[Runner] = None


def enabled() -> bool:
    """Read at call time. Off (default): the hand-off routes are 404 and the ticket tools behave as today."""
    return os.getenv(FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def board_url(space_id: str, agent_id: str) -> Optional[str]:
    """SPEC §434: where an agent's board opens on the web (`/?space=<ws>&board=<agent>`), absolute, so an app can
    hand it to the system without knowing the web address. None unless the flag is on, `WEB_PUBLIC_URL` is https
    and both ids are plain (a client never builds this itself)."""
    base = os.getenv("WEB_PUBLIC_URL", "").strip().rstrip("/")
    ok = re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(space_id or "")) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(agent_id or ""))
    if not enabled() or not base.startswith("https://") or not ok:
        return None
    return f"{base}/?space={space_id}&board={agent_id}"


def need() -> None:
    if not enabled():
        raise ApiError(404, "tickets.handoff_off", "hand-off records are not enabled")


def set_runner(fn: Optional[Runner]) -> None:
    """The host's way to run one assignment (the assignee's own turn, under its own allowlist and autonomy):
    ``async fn(assignment, note) -> result text``. None = nobody runs them (assignments wait)."""
    global _RUNNER
    _RUNNER = fn


# ── who may be handed work ───────────────────────────────────────────────────

def _match(rows: List[Dict[str, Any]], ref: str) -> Optional[Dict[str, Any]]:
    want = " ".join(str(ref or "").split()).casefold()
    for a in rows:
        if want and (str(a.get("id") or "").casefold() == want
                     or " ".join(str(a.get("name") or "").split()).casefold() == want):
            return a
    return None


async def agent_of_token(person: str, space_id: str, token_name: str) -> Dict[str, Any]:
    """The stored agent a token speaks for: its name (or id) is the agent's. A token that is not an ERI agent
    (a plain MCP client) has no hand-off identity: 403 ``handoff.caller_unknown``."""
    from ..agents import consult
    p = await spaces.for_person(person, space_id, token_name or "agent")
    a = _match(consult.consultable(p), token_name)
    if a is None:
        raise ApiError(403, "handoff.caller_unknown",
                       "hand-offs are between ERI agents: this token's name must be an agent's name")
    return a


async def allowed_target(person: str, space_id: str, token_name: str, to: str) -> Dict[str, Any]:
    """``{caller, callee}`` (stored agents): the caller opted in to consult (``can_consult``), the callee opted in
    to be called (``callable``), both usable by this person in this space. Else a precise 403."""
    from ..agents import consult
    p = await spaces.for_person(person, space_id, token_name or "agent")
    caller = _match(consult.consultable(p), token_name)
    if caller is None:
        raise ApiError(403, "handoff.caller_unknown",
                       "hand-offs are between ERI agents: this token's name must be an agent's name")
    if not (caller.get("meta") or {}).get("can_consult"):
        raise ApiError(403, "handoff.cannot_consult", "this agent has not opted in to consult other agents")
    callee = _match(consult.consultable(p, caller), to)
    if callee is None:
        raise ApiError(403, "handoff.not_callable",
                       "that agent does not exist in this space, is not callable, or is the caller itself")
    return {"caller": caller, "callee": callee}


def via_of(agent_id: str) -> str:
    """The ``via`` eri-brain-api sees for an agent acting through the server (it is trusted: the service credential
    vouches for it). Agent ids are 32 hex digits."""
    return "eri:" + str(agent_id).lower()[:40]


# ── the wake lane ────────────────────────────────────────────────────────────

async def _report(a: Dict[str, Any], person: str, status: str, **fields: Any) -> Dict[str, Any]:
    return await client.call("PATCH", client.space_path(a["space_id"], "assignments", a["id"]), as_user=person,
                             via=via_of(a["assignee"]), json={"status": status, **fields})


async def run_assignment(a: Dict[str, Any], person: str, note: str = "") -> str:
    """One attempt of one assignment, as its assignee. ``no_runner`` / ``done`` / ``failed``. A cancelled task
    (the process is stopping) reports nothing: the next start's ``recover`` decides, never this one."""
    if _RUNNER is None:
        return "no_runner"
    await _report(a, person, "running")
    try:
        text = await _RUNNER(a, note)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001 - a failing run is a result, not a crash of the lane
        log.exception("hand-off %s failed", a.get("id"))
        await _report(a, person, "failed", outcome=f"the run raised {type(e).__name__}"[:200])
        return "failed"
    await _report(a, person, "done", **({"result": str(text or "")[:8000]} if a.get("mode") != "notify" and text else {}))
    return "done"


_tasks: set = set()


def wake(a: Dict[str, Any], person: str, note: str = "") -> bool:
    """Start the assignment in the background (fire and forget). False when nobody runs assignments."""
    if _RUNNER is None:
        return False
    try:
        t = asyncio.get_running_loop().create_task(run_assignment(a, person, note))
    except RuntimeError:
        return False
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return True


async def _running() -> List[Dict[str, Any]]:
    r = await http.client().get(brain._m("/v1/internal/assignments/running"), headers=brain._h(), timeout=15)
    if r.status_code == 404:
        return []                                   # the record is off on eri-brain-api's side
    r.raise_for_status()
    return list((r.json() or {}).get("assignments") or [])


async def recover(push: Optional[Callable[..., Awaitable[Any]]] = None) -> Dict[str, int]:
    """After a restart: every `running` assignment was cut. Re-run once (note), or fail with the warning and push
    the requester. Returns ``{rerun, failed, ignored}``. Never raises."""
    out = {"rerun": 0, "failed": 0, "ignored": 0}
    if not enabled():
        return out
    try:
        rows = await _running()
    except Exception:  # noqa: BLE001
        log.exception("hand-off recovery: the running list is unreadable")
        return out
    for a in rows:
        person = str(a.get("person") or "")
        try:
            d = await client.call("POST", client.space_path(a["space_id"], "assignments", a["id"], "restart"),
                                  as_user=person, via="eri")
        except Exception:  # noqa: BLE001
            log.exception("hand-off %s: restart not recorded", a.get("id"))
            out["ignored"] += 1
            continue
        decision = d.get("decision")
        if decision == "rerun":
            out["rerun"] += 1
            wake({**a, **(d.get("assignment") or {})}, person, RESTART_NOTE)
        elif decision == "fail":
            out["failed"] += 1
            if push is not None:
                try:
                    await push(person, a, d.get("warning") or FAIL_WARNING)
                except Exception:  # noqa: BLE001
                    log.warning("hand-off %s: failure push skipped", a.get("id"), exc_info=True)
        else:
            out["ignored"] += 1
    return out
