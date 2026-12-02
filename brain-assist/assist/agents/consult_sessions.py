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
- Reliability (SPEC §154.13): a session that expires leaves a compact TOMBSTONE (the request and the questions
  already answered, `TOMB_TTL_S`, 6 h) so a late answer starts a fresh consult that carries that summary instead
  of failing; a session is found by its id, by a unique prefix of it (a truncated id) or, when the model forgot
  it, as the one waiting session of that agent in the chat; extra questions of a bundled `ask_caller` wait in
  `queue` and are put to the person one at a time.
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
    request: str = ""             # what ERI asked the specialist (clipped): the tombstone's summary
    qa: List[Any] = field(default_factory=list)       # [(question, answer)] already answered
    queue: List[str] = field(default_factory=list)    # questions bundled by the specialist, still to put
    collected: List[Any] = field(default_factory=list)  # answers to queued questions not yet given to it


@dataclass
class Tombstone:
    """What is left of an expired session: enough to carry on in a fresh consult."""
    id: str
    user_id: str
    conversation_id: str
    agent_id: str
    agent_name: str
    request: str
    qa: List[Any]
    question: str
    at: float


_OPEN: Dict[str, ConsultSession] = {}
_TOMB: Dict[str, Tombstone] = {}
TOMB_TTL_S = 6 * 3600.0
TOMB_MAX = 200


def _live(cs: ConsultSession, now: float) -> bool:
    return now - cs.touched <= ttl_s()


def _bury(cs: ConsultSession, now: float) -> None:
    """Keep a compact trace of an expired session (never of a closed one: that one was answered)."""
    _TOMB[cs.id] = Tombstone(cs.id, cs.user_id, cs.conversation_id, cs.agent_id, cs.agent_name, cs.request,
                             list(cs.qa), cs.question, now)
    while len(_TOMB) > TOMB_MAX:
        _TOMB.pop(next(iter(_TOMB)), None)


def sweep(now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    for k in [k for k, cs in _OPEN.items() if not _live(cs, now) and not cs.busy]:
        _bury(_OPEN.pop(k), now)
    for k in [k for k, t in _TOMB.items() if now - t.at > TOMB_TTL_S]:
        _TOMB.pop(k, None)


def open_session(user_id: str, conversation_id: str, agent_id: str, agent_name: str, sub: Any,
                 asked: int = 0, now: Optional[float] = None, request: str = "") -> ConsultSession:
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
                        agent_id=agent_id, agent_name=agent_name, sub=sub, asked=asked, created=now, touched=now,
                        request=request)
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
            _bury(_OPEN.pop(cs.id), now)
        return None
    if cs.user_id != user_id or cs.conversation_id != str(conversation_id or "") or cs.agent_id != agent_id:
        return None
    return cs


def close(sid: str) -> None:
    _OPEN.pop(str(sid or ""), None)
    _TOMB.pop(str(sid or ""), None)


def waiting(user_id: str, conversation_id: str, agent_id: str, now: Optional[float] = None) -> List[ConsultSession]:
    """The live sessions of this user, chat and agent that wait for an answer, newest first."""
    now = time.time() if now is None else now
    sweep(now)
    rows = [cs for cs in _OPEN.values() if cs.user_id == user_id and cs.conversation_id == str(conversation_id or "")
            and cs.agent_id == agent_id and cs.question and not cs.busy]
    return sorted(rows, key=lambda c: c.touched, reverse=True)


def find(sid: str, user_id: str, conversation_id: str, agent_id: str,
         now: Optional[float] = None) -> Optional[ConsultSession]:
    """The session the model means by `sid`: the exact id, a unique prefix of it (an id the model cut short)
    or, with a missing/unknown id, the ONE session of that agent waiting in the chat. None otherwise."""
    cs = get(sid, user_id, conversation_id, agent_id, now)
    if cs is not None:
        return cs
    mine = waiting(user_id, conversation_id, agent_id, now)
    key = str(sid or "").strip()
    if len(key) >= 6:
        hit = [c for c in mine if c.id.startswith(key) or key.startswith(c.id)]
        if len(hit) == 1:
            return hit[0]
    return mine[0] if len(mine) == 1 else None


def tomb(sid: str, user_id: str, conversation_id: str, agent_id: str,
         now: Optional[float] = None) -> Optional[Tombstone]:
    """The tombstone of an expired session of THIS user, chat and agent (else None)."""
    sweep(now)
    t = _TOMB.get(str(sid or "").strip())
    if t is None or t.user_id != user_id or t.conversation_id != str(conversation_id or "") or t.agent_id != agent_id:
        return None
    return t


def drop_conversation(conversation_id: str) -> int:
    ids = [k for k, cs in _OPEN.items() if cs.conversation_id == str(conversation_id or "")]
    for k in ids:
        _OPEN.pop(k, None)
    for k in [k for k, t in _TOMB.items() if t.conversation_id == str(conversation_id or "")]:
        _TOMB.pop(k, None)
    return len(ids)


def open_count(user_id: str, conversation_id: str) -> int:
    sweep()
    return sum(1 for cs in _OPEN.values() if cs.user_id == user_id and cs.conversation_id == conversation_id)


def reset() -> None:
    """Tests."""
    _OPEN.clear()
    _TOMB.clear()


def ids() -> List[str]:
    return list(_OPEN)
