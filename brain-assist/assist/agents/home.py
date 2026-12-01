# SPDX-License-Identifier: AGPL-3.0-only
"""The agent's HOME channel (SPEC §425, work package W5).

An autonomous agent already reports into ONE conversation of its own (`agent:<id>:auto`, created by
`schedules.runner.ensure_agent_conversation`). With `AGENT_HOME_CHANNEL` on that conversation is also *the agent's
home*: marked (`meta.home`), pinned for the person it belongs to, reachable by `POST /v1/agents/{id}/home`, and the
runner tells it the 80 % cap warning. The status line is NOT a message: it is derived on read (roster), so a quiet
agent never floods its home. With the flag off nothing here writes anything.

Nothing in this module is callable by a model; the person who may use the agent opens it.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

from ..errors import ApiError
from . import caps

log = logging.getLogger("brain-assist.agents.home")


def key_of(agent_id: str, space_id: Optional[str] = None, run_as: Optional[str] = None) -> str:
    """The channel key of the agent's home (as the runner builds it: one conversation per member in a space)."""
    return f"agent:{agent_id}:auto" + (f":{run_as or ''}" if space_id else "")


def find(owner: str, agent_id: str, space_id: Optional[str] = None, run_as: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The home conversation if it already exists (never creates it)."""
    from ..history import service as history
    conv = history.store().latest_by_key(owner, key_of(agent_id, space_id, run_as))
    return conv if conv is not None and not conv.get("read_only") else None


def is_pinned_for(conv: Dict[str, Any], viewer: str, per_member: bool) -> bool:
    from ..history import service as history
    st = history.store()
    if per_member:
        return bool(st.get_user_state(conv["id"], viewer).get("pinned"))
    return bool(conv.get("pinned"))


def mark(cid: str, viewer: str, per_member: bool) -> bool:
    """Idempotent: `meta.home` / `meta.pinned` on the conversation and the viewer's own pin. True when pinned."""
    from ..history import service as history
    st = history.store()
    conv = st.get_conversation(cid)
    if conv is None:
        return False
    meta = dict(conv.get("meta") or {})
    if not (meta.get("home") and meta.get("pinned")):
        meta.update(home=True, pinned=True)
        st.update_conversation(cid, {"meta": meta})
    if per_member:
        if not st.get_user_state(cid, viewer).get("pinned"):
            st.set_user_state(cid, viewer, {"pinned": True})
    elif not conv.get("pinned"):
        st.update_conversation(cid, {"pinned": 1})
    return True


def _remember(agent_id: str, cid: str, owner: str) -> None:
    """`agents.meta.home` of a personal agent THE CALLER OWNS. Never written into an agent owned by someone else
    (a public agent is usable by everybody: the home of a stranger's run is not the owner's business) and never for a
    space agent (one home per member, found by key instead). Nothing reads it: the roster finds the home by key."""
    from . import service as svc
    a = svc.store().get(agent_id)
    if a is None or a.get("owner") != owner or a.get("space_id"):
        return

    def f(meta: Dict[str, Any]) -> None:
        if (meta.get("home") or {}).get("conversation_id") != cid:
            meta["home"] = {"conversation_id": cid, "pinned": True}
    caps._mutate_meta(agent_id, f)


async def open_home(p: Any, agent: Dict[str, Any], acc: Any) -> Dict[str, Any]:
    """`POST /v1/agents/{id}/home`: create (or find) the home channel the next run will post into, pin it for the
    caller. The very same conversation the runner uses (same key, same owner, same space)."""
    if not caps.home_enabled():
        raise ApiError(404, "agents.home_off", "the agent home channel is not enabled on this server")
    from .. import spaces
    from ..schedules import runner
    sch = {"owner": p.user_id, "space_id": spaces.space_id(p), "run_as": spaces.person(p)}
    cid = runner.ensure_agent_conversation(sch, runner.AgentSpec(id=agent["id"], name=agent.get("name") or ""))
    pinned = mark(cid, acc.viewer, acc.per_member(p.user_id))
    if not sch["space_id"]:
        _remember(agent["id"], cid, p.user_id)
    return {"conversation_id": cid, "pinned": pinned}


async def after_run(sch: Dict[str, Any], agent_id: str, agent_name: str, cid: Optional[str], status: str,
                    tokens: int, now: Optional[float] = None) -> None:
    """The runner's hook after an autonomous run (never raises): usage counters, the home mark/pin and the cap
    warning. A skipped run counted nothing. Flags off: returns at once and touches nothing."""
    if not (caps.surface() or caps.home_enabled()):
        return
    now = time.time() if now is None else now
    try:
        if status != "skipped":
            caps.note_tokens(agent_id, int(tokens or 0), now)
        if not cid:
            return
        if caps.home_enabled():
            who = sch.get("run_as") or sch["owner"]
            per_member = bool(sch.get("space_id"))
            mark(cid, who, per_member)
            if not per_member:
                _remember(agent_id, cid, sch["owner"])
        if status != "skipped":
            from . import service as svc
            a = svc.store().get(agent_id)
            for line in (caps.warnings(a, now) if a else []):
                from ..history import service as history
                st = history.store()
                conv = st.get_conversation(cid) or {}
                st.add_message(cid, "assistant", line, conv.get("current_leaf_id"), channel="schedule",
                               meta={"kind": "agent_caps_warning", "schedule_id": sch["id"]})
    except Exception:  # noqa: BLE001 - the home never fails the run it follows
        log.exception("agent %s: home channel update", agent_id)
