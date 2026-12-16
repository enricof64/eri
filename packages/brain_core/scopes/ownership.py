# SPDX-License-Identifier: MPL-2.0
"""Agent scopes and who owns them — the read/write rules of agent memory.

An **agent scope** is a registry user with ``kind='agent'`` and an
``owner_id``: the human who runs the agents writing there (Claude Code, Pi,
Hermes, an agentmemory client...). The rules, in one place:

  * the owner can always READ and WRITE their agent scopes — no grant needed;
  * anybody else reads an agent scope only through an explicit ``reader``
    grant, and a reader grant never gives WRITE;
  * a token minted for an agent is scoped to ONE agent scope of the token's
    owner (created on first use, default ``<owner>-agents``), never ``all``;
  * an agent scope reads and writes only itself: it is not a member of shared
    groups and it does not inherit its owner's personal scope.

**Work scopes** (``kind='work'``, spaces design §2.1 rule 3) are the memory
scopes of work spaces. They are reached ONLY through space membership
(``brain_core.scopes.spaces``), never through a grant, a group or the
administrator shortcut, so every function here leaves them — and the agent
scope a work space owns (``<work scope>-agents``, ``owner_id`` = the work
scope) — out of the sets it returns for a person.

Pure functions over a registry snapshot (the shape of eri-brain-api ``registry()``:
``{"users": {uid: {...,"kind","active","owner_id"}}, "grants": [...]}``), so
eri-brain-api, brain_core.auth and the agentmemory gateway share them and the tests
need no database. Nothing here is specific to one installation: names come
from the registry, the default agent-scope name is derived from the owner.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List, Mapping, Optional, Tuple

KIND_HUMAN = "human"
KIND_SHARED = "shared"
KIND_AGENT = "agent"
#: Registry row of a work space's memory scope (spaces design §2.3).
KIND_WORK = "work"

#: Suffix of the agent scope created on first use: ``<owner>-agents``.
DEFAULT_AGENT_SUFFIX = "-agents"

#: Same rule as eri-brain-api ``_valid_uid``: lowercase, 2-31 chars.
_UID_RE = re.compile(r"[a-z][a-z0-9_-]{1,30}")

#: The agent clients the dashboard knows how to connect. Only a label for the
#: token name and the instructions shown: the server treats them all alike.
AGENT_CLIENTS: Tuple[str, ...] = ("claude-code", "pi", "hermes", "agentmemory", "other")


def _n(v: Any) -> str:
    return str(v or "").strip().lower()


def _users(reg: Mapping[str, Any]) -> Mapping[str, Any]:
    return (reg or {}).get("users") or {}


def _grant_rows(reg: Mapping[str, Any]) -> Iterable[Tuple[str, str, str]]:
    """(subject, object, mode) from the snapshot's grants (tuples or dicts)."""
    for row in (reg or {}).get("grants") or []:
        if isinstance(row, Mapping):
            s, o, m = row.get("subject"), row.get("object"), row.get("mode")
        else:
            r = list(row) + [None] * 3
            s, o, m = r[0], r[1], r[2]
        s, o, m = _n(s), _n(o), _n(m)
        if s and o and m:
            yield s, o, m


def is_active(reg: Mapping[str, Any], uid: str) -> bool:
    return bool((_users(reg).get(_n(uid)) or {}).get("active"))


def token_person(reg: Mapping[str, Any], first: str) -> str:
    """WHO a registry-scoped MCP token speaks for, from the first part of its scope.

    A person is themselves; an agent scope acts as its owner (the person who
    connected it). '' when that person is unknown or DEACTIVATED: the token is
    then dead, whatever shared group its scope also names (deactivation is the
    administrator's immediate revocation lever). An agent owned by a work scope
    stays itself (its space decides, not the registry)."""
    u = _n(first)
    d = _users(reg).get(u)
    if not u or not d or not d.get("active"):
        return ""
    if _n(d.get("kind")) == KIND_AGENT:
        owner = _n(d.get("owner_id"))
        if owner and not is_work(reg, owner):
            return owner if is_active(reg, owner) else ""
    return u


def kind_of(reg: Mapping[str, Any], uid: str) -> str:
    return _n((_users(reg).get(_n(uid)) or {}).get("kind")) or KIND_HUMAN


def is_agent(reg: Mapping[str, Any], uid: str) -> bool:
    return kind_of(reg, uid) == KIND_AGENT and _n(uid) in _users(reg)


def is_work(reg: Mapping[str, Any], uid: str) -> bool:
    """`uid` is the scope of a work space (registry kind ``work``)."""
    return kind_of(reg, uid) == KIND_WORK and _n(uid) in _users(reg)


def is_space_scope(reg: Mapping[str, Any], uid: str) -> bool:
    """A work scope, or the agent scope owned by one.

    These scopes enter a request only when their space is active; anything
    that builds a person's scope set from grants, groups, ownership or the
    administrator shortcut must skip them."""
    u = _n(uid)
    if is_work(reg, u):
        return True
    d = _users(reg).get(u) or {}
    return _n(d.get("kind")) == KIND_AGENT and is_work(reg, _n(d.get("owner_id")))


def work_agent_scope(scope_id: str) -> str:
    """The agentmemory namespace of a work space: ``<work scope>-agents``
    (``kind='agent'``, ``owner_id`` = the work scope)."""
    return default_agent_scope(scope_id)


def owner_of(reg: Mapping[str, Any], agent_id: str) -> str:
    """The owner of an agent scope ('' for non-agents and orphan agents)."""
    d = _users(reg).get(_n(agent_id)) or {}
    if _n(d.get("kind")) != KIND_AGENT:
        return ""
    return _n(d.get("owner_id"))


def owned_agents(reg: Mapping[str, Any], uid: str) -> List[str]:
    """Active agent scopes owned by `uid`, sorted (empty for unknown users)."""
    u = _n(uid)
    if not u or not is_active(reg, u):
        return []
    return sorted(a for a, d in _users(reg).items()
                  if _n(d.get("kind")) == KIND_AGENT and d.get("active")
                  and _n(d.get("owner_id")) == u)


def _member_groups(reg: Mapping[str, Any], uid: str) -> List[str]:
    out: List[str] = []
    for s, o, m in _grant_rows(reg):
        # kind == shared excludes work scopes too: a work space is never a group.
        if s == uid and m == "member" and o not in out and is_active(reg, o) \
                and kind_of(reg, o) == KIND_SHARED:
            out.append(o)
    return out


def writable_scopes(reg: Mapping[str, Any], uid: str) -> List[str]:
    """Where `uid` may WRITE: itself, its shared groups, the agents it owns.

    Never through a ``reader`` grant. An agent scope writes only itself.
    Unknown or deactivated → empty (fail-closed). Admin shortcut NOT applied:
    the caller decides (eri-brain-api lets administrators through separately).
    """
    u = _n(uid)
    if not u or not is_active(reg, u):
        return []
    if is_agent(reg, u) or is_work(reg, u):
        # An agent scope writes only itself; so does a work scope (its
        # members write it through the space, spaces.space_scopes).
        return [u]
    out = [u]
    for g in _member_groups(reg, u):
        if g not in out:
            out.append(g)
    for a in owned_agents(reg, u):
        if a not in out:
            out.append(a)
    return out


def readable_scopes(reg: Mapping[str, Any], uid: str) -> List[str]:
    """Where `uid` may READ: writable scopes + active ``reader`` grants."""
    u = _n(uid)
    out = writable_scopes(reg, u)
    if not out or is_agent(reg, u) or is_work(reg, u):
        return out
    for s, o, m in _grant_rows(reg):
        # A reader grant never opens a work space (membership only).
        if s == u and m == "reader" and o not in out and is_active(reg, o) \
                and not is_space_scope(reg, o):
            out.append(o)
    return out


def readers_of(reg: Mapping[str, Any], scope: str) -> List[dict]:
    """Who can read `scope` and why: owner, members, reader grants.

    For the read-only "who can read my data" view. Administrators are not
    listed per row (they can read everything by role); the UI says so once.
    """
    sc = _n(scope)
    out: List[dict] = []
    owner = owner_of(reg, sc)
    if owner:
        out.append({"user_id": owner, "via": "owner"})
    for s, o, m in _grant_rows(reg):
        if o == sc:
            out.append({"user_id": s, "via": m})
    return out


def default_agent_scope(owner: str) -> str:
    """``<owner>-agents``, cut to the registry's 31-char limit."""
    o = _n(owner)
    base = o[: 31 - len(DEFAULT_AGENT_SUFFIX)]
    return base + DEFAULT_AGENT_SUFFIX


def valid_scope_id(uid: str) -> bool:
    return bool(_UID_RE.fullmatch(_n(uid)))


class AgentScopeError(ValueError):
    """A request about an agent scope that must be refused.

    `code` is the stable machine-readable reason (the X-Error-Code the web
    layer sends), `status` the HTTP status it maps to.
    """

    def __init__(self, message: str, code: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.status = status


def plan_agent_scope(reg: Mapping[str, Any], owner: str,
                     requested: Optional[str] = None) -> Tuple[str, bool]:
    """Decide which agent scope a token of `owner` goes to.

    Returns ``(scope_id, must_create)``. Raises AgentScopeError when the
    requested name belongs to someone else, is not an agent scope, or the
    owner itself is not a usable human account.
    """
    o = _n(owner)
    od = _users(reg).get(o) or {}
    if not o or not od.get("active"):
        raise AgentScopeError(f"owner '{o}' unknown or deactivated", "agent.owner_unknown", 404)
    if _n(od.get("kind")) != KIND_HUMAN:
        raise AgentScopeError("only a person can own agents", "agent.owner_not_human", 422)
    sid = _n(requested) or default_agent_scope(o)
    if not valid_scope_id(sid):
        raise AgentScopeError("agent scope must be lowercase [a-z0-9_-], 2-31 chars",
                              "agent.bad_scope_id", 422)
    d = _users(reg).get(sid)
    if d is None:
        return sid, True
    if _n(d.get("kind")) != KIND_AGENT:
        raise AgentScopeError(f"'{sid}' exists and is not an agent scope",
                              "agent.not_agent_scope", 409)
    if _n(d.get("owner_id")) != o:
        raise AgentScopeError(f"agent scope '{sid}' belongs to someone else",
                              "agent.not_owner", 403)
    if not d.get("active"):
        raise AgentScopeError(f"agent scope '{sid}' is deactivated", "agent.inactive", 409)
    return sid, False
