# SPDX-License-Identifier: MPL-2.0
"""Audience per mailbox (SPEC §941.5D): who may use a connected mailbox besides the person, from one login.

```
audience: { chat: none|read|read_write, agents: {<agent_id>: level}, ai_cloud: false }
```
Extra keys on the existing mailbox row, written only by the server. The web client (the person driving the Posta
tab) is always allowed and is NOT part of it. **A new mailbox starts closed** (`chat: none`, no agents); a row that
has no `audience` at all is a mailbox connected before this existed and is read as `chat: read`, which is exactly
what the tools could do then, so nothing stops working. It is a CEILING, never a grant: the effective level is the
minimum of this and what the provider granted (and, later, depth and work consent).

Slice 1 enforces the `none`/`read` boundary for the agent tools (`mailboxes.for_ctx`). The `read_write` level
(proposals: cards, drafts) and the PUT route that edits it arrive with the compose slice.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

LEVELS = ("none", "read", "read_write")
_RANK = {lv: i for i, lv in enumerate(LEVELS)}


def default_new() -> Dict[str, Any]:
    """What a mailbox connected from now on starts with: usable from the web client only."""
    return {"chat": "none", "agents": {}, "ai_cloud": False}


def _level(v: Any, default: str = "none") -> str:
    v = str(v or "").strip().lower()
    return v if v in _RANK else default


def normalize(raw: Any) -> Dict[str, Any]:
    """A stored value as a well-formed audience. Anything unrecognisable is the CLOSED default, never an open one
    (a malformed row must not widen access). `None` is not handled here: see `effective`."""
    if not isinstance(raw, dict):
        return default_new()
    agents = raw.get("agents")
    agents = {str(k)[:64]: _level(v) for k, v in agents.items()} if isinstance(agents, dict) else {}
    return {"chat": _level(raw.get("chat")), "agents": {k: v for k, v in agents.items() if v != "none"},
            "ai_cloud": raw.get("ai_cloud") is True}


def effective(raw: Any) -> Dict[str, Any]:
    """The audience a mailbox row really has: no `audience` key = connected before this existed = `chat: read`."""
    if raw is None:
        return {"chat": "read", "agents": {}, "ai_cloud": False, "legacy": True}
    return dict(normalize(raw), legacy=False)


def level_for(raw: Any, *, agent_id: str = "") -> str:
    """The level of the person's main ERI (`agent_id` empty) or of one named agent on this mailbox."""
    a = effective(raw)
    if agent_id:
        return a["agents"].get(agent_id, "none")
    return a["chat"]


def principal_level(raw: Any, principal: Any) -> str:
    """The level the agent tools get for the principal in a ToolContext. A project agent is judged by its own entry,
    never by `chat`: giving the person's assistant access does not give it to every agent."""
    pa = getattr(principal, "project_agent", None)
    if pa is not None:
        return level_for(raw, agent_id=str(getattr(pa, "agent_id", "") or getattr(pa, "id", "") or ""))
    return level_for(raw)


def allows_read(raw: Any, principal: Any) -> bool:
    return _RANK[principal_level(raw, principal)] >= _RANK["read"]


def label_key(raw: Any) -> str:
    """The sidebar badge's i18n suffix: only_you | chat_read | chat_read_write (+ `agents` count on its own)."""
    a = effective(raw)
    return {"none": "only_you", "read": "chat_read", "read_write": "chat_read_write"}[a["chat"]]


def clamp(level: str, ceiling: Optional[str]) -> str:
    """The minimum of two levels (the provider's grant is the ceiling)."""
    level, ceiling = _level(level), _level(ceiling, "read_write") if ceiling else "read_write"
    return level if _RANK[level] <= _RANK[ceiling] else ceiling
