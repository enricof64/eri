# SPDX-License-Identifier: AGPL-3.0-only
"""Open specialist sessions of `consult_agent` (SPEC §154.12).

A consulted specialist that lacks a fact can ask ERI a question back (`ask_caller`). Its sub-turn then ends
with state `needs_input` but its SESSION stays open here: the specialist's own `Session` (its history, i.e. its
thread) is kept in memory, ERI relays the question to the person (a question card or plain text), and the
person's answer goes INTO THE SAME session (`consult_agent(continue_session, answer)`): the specialist goes on
from where it stopped, it does not restart and does not ask again what it was told.

- Memory only, never persisted, never created in a temporary chat or without a recorded conversation.
- Bound to (user, conversation, agent): a session id of another user, chat or agent is "unknown", with the
  same message as an expired one (nobody learns that it exists). Ids are unguessable (`secrets`).
- TTL `CONSULT_SESSION_TTL_S` (default 1200 s) from the last use; no cap per conversation by default
  (`CONSULT_SESSION_MAX`, 0 = none), only a high safety cap for the process (`CONSULT_SESSION_GLOBAL_MAX`, 200,
  the oldest goes); at most `CONSULT_RETURN_QUESTIONS` (5, 0 = off) questions back per consult.
- Dropped when the conversation goes to the trash (`drop_conversation`) or when the specialist answers.
"""
from __future__ import annotations

import os
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _num(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def ttl_s() -> float:
    return max(5.0, _num("CONSULT_SESSION_TTL_S", 1200))


def max_per_conversation() -> int:
    """Open sessions per conversation; 0 (the default) = no cap: a long chat is never bothered."""
    return max(0, int(_num("CONSULT_SESSION_MAX", 0)))


def global_max() -> int:
    """Safety cap for the whole process (the oldest goes); default 200."""
    return max(1, int(_num("CONSULT_SESSION_GLOBAL_MAX", 200)))


def max_questions() -> int:
    return max(0, int(_num("CONSULT_RETURN_QUESTIONS", 5)))


@dataclass
class ConsultSession:
    id: str
    user_id: str
    conversation_id: str
    agent_id: str
    agent_name: str
    sub: Any                      # the specialist's own orchestrator.Session (its history = its thread)
    asked: int = 0                # questions the specialist has asked back so far
    question: str = ""            # the one waiting for an answer
    created: float = field(default_factory=time.time)
    touched: float = field(default_factory=time.time)
    busy: bool = False            # a resumption is running: a second one is refused


_OPEN: Dict[str, ConsultSession] = {}


def _live(cs: ConsultSession, now: float) -> bool:
    return now - cs.touched <= ttl_s()


def sweep(now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    for k in [k for k, cs in _OPEN.items() if not _live(cs, now) and not cs.busy]:
        _OPEN.pop(k, None)


def open_session(user_id: str, conversation_id: str, agent_id: str, agent_name: str, sub: Any,
                 asked: int = 0, now: Optional[float] = None) -> ConsultSession:
    """A new open session (its id is unguessable); the oldest of the conversation goes past the cap."""
    now = time.time() if now is None else now
    sweep(now)
    cap = max_per_conversation()
    if cap:
        mine = sorted((cs for cs in _OPEN.values()
                       if cs.user_id == user_id and cs.conversation_id == conversation_id and not cs.busy),
                      key=lambda c: c.touched)
        while len(mine) >= cap:
            _OPEN.pop(mine.pop(0).id, None)
    idle = sorted((cs for cs in _OPEN.values() if not cs.busy), key=lambda c: c.touched)
    while len(_OPEN) >= global_max() and idle:
        _OPEN.pop(idle.pop(0).id, None)
    cs = ConsultSession(id="cs_" + secrets.token_urlsafe(18), user_id=user_id, conversation_id=conversation_id,
                        agent_id=agent_id, agent_name=agent_name, sub=sub, asked=asked, created=now, touched=now)
    _OPEN[cs.id] = cs
    return cs


def get(sid: str, user_id: str, conversation_id: str, agent_id: str,
        now: Optional[float] = None) -> Optional[ConsultSession]:
    """The open session `sid` of THIS user, conversation and agent; None for anything else (unknown, expired,
    someone else's, another chat's, another agent's: the same answer)."""
    now = time.time() if now is None else now
    cs = _OPEN.get(str(sid or ""))
    if cs is None:
        return None
    if not _live(cs, now):
        if not cs.busy:
            _OPEN.pop(cs.id, None)
        return None
    if cs.user_id != user_id or cs.conversation_id != str(conversation_id or "") or cs.agent_id != agent_id:
        return None
    return cs


def close(sid: str) -> None:
    _OPEN.pop(str(sid or ""), None)


def drop_conversation(conversation_id: str) -> int:
    ids = [k for k, cs in _OPEN.items() if cs.conversation_id == str(conversation_id or "")]
    for k in ids:
        _OPEN.pop(k, None)
    return len(ids)


def open_count(user_id: str, conversation_id: str) -> int:
    sweep()
    return sum(1 for cs in _OPEN.values() if cs.user_id == user_id and cs.conversation_id == conversation_id)


def reset() -> None:
    """Tests."""
    _OPEN.clear()


def ids() -> List[str]:
    return list(_OPEN)
