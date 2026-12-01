# SPDX-License-Identifier: AGPL-3.0-only
"""Who may read whose memories — the admin page «Accessi alle memorie».

One place, on top of the existing registry (``brain_users``) and grants table
(``brain_scope_grants``), for:

  * ``GET  /v1/memory-access``                  overview. Administrator: every
    user, every scope (personal, shared groups, agent scopes with their
    owner) and every grant. Anybody else: read-only, the scopes they own and
    who can read them, plus what they can read themselves;
  * ``POST /v1/memory-access/grants``           admin: give `subject` read
    (``reader``) or membership (``member``, shared groups only) on `object`;
  * ``DELETE /v1/memory-access/grants``         admin: revoke;
  * ``POST /v1/memory-access/agent-scopes``     create an agent scope owned by
    the caller (an administrator may name another owner);
  * ``PATCH /v1/memory-access/agent-scopes/{id}`` admin: change the owner;
  * ``GET  /v1/memory-access/agent-namespaces`` the agentmemory gateway's
    question: which agent namespaces may this caller read / write;
  * ``GET  /v1/memory-access/admin-check``      204 for an administrator, 403
    otherwise (nginx ``auth_request`` for the file-based /sessions, /graphs).

Also ``agent_token_scope()``: the rule ``POST /v1/mcp-tokens/`` applies when a
token is minted for an agent («Collega un agente»): one agent scope of the
token's owner, created on first use, never ``all``.

Kept apart from server.py (like app_pairing.py): server.py only mounts
``make_router(...)`` with its own helpers, injected so the tests can drive it
without a database. The read/write rules themselves live in
``brain_core.scopes.ownership``.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

import os

from brain_core.scopes import ownership as own
from brain_core.scopes import spaces as sp

VIA_SERVICE_TOKEN = "service-token"


def _n(v: Any) -> str:
    return str(v or "").strip().lower()


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


class GrantBody(BaseModel):
    subject: str = Field(min_length=2, max_length=63)
    object: str = Field(min_length=2, max_length=63)
    mode: str = "reader"          # reader | member


class AgentScopeBody(BaseModel):
    scope_id: Optional[str] = None      # default: <owner>-agents
    display_name: Optional[str] = None
    owner: Optional[str] = None         # administrators only; default: the caller


class AgentScopePatch(BaseModel):
    owner_id: str


def _create_agent_scope(cur, scope_id: str, owner: str, display_name: str) -> None:
    cur.execute(
        "INSERT INTO brain_users(user_id, display_name, kind, emails, is_primary, "
        "persona_prompt, is_admin, owner_id) "
        "VALUES (%s, %s, 'agent', '{}', false, NULL, false, %s) "
        "ON CONFLICT (user_id) DO NOTHING",
        (scope_id, display_name, owner))


def agent_token_scope(act, reg: Dict[str, Any], get_pg_conn: Callable[[], Any],
                      refresh: Callable[[], None], *, requested: Optional[str],
                      owner: Optional[str]) -> Dict[str, str]:
    """The agent scope a new agent token is bound to (created if missing).

    Owner = the caller; an administrator may mint for someone else. The token
    is then scoped to that ONE agent scope: never 'all', never the owner's
    personal memories. Raises HTTPException with a stable X-Error-Code.
    """
    who = _n(owner) or act.user_id
    if who != act.user_id and not act.is_admin:
        raise _err(403, "agent.owner_admin_only",
                   "only an administrator can connect an agent for someone else")
    try:
        sid, create = own.plan_agent_scope(reg, who, requested)
    except own.AgentScopeError as e:
        raise _err(e.status, e.code, str(e))
    if create:
        disp = f"{(reg.get('users') or {}).get(who, {}).get('display_name') or who} — agents"
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                _create_agent_scope(cur, sid, who, disp)
            conn.commit()
        finally:
            conn.close()
        refresh()
    return {"scope": sid, "owner": who, "created": "1" if create else ""}


def namespaces_for(act, reg: Dict[str, Any]) -> Dict[str, Any]:
    """Which agent namespaces `act` may read/write (agentmemory gateway).

    * in a WORK space (X-Brain-Space or a space-bound token, SPEC §50): only
      that space's agent scope (`<work scope>-agents`), never a wildcard —
      whoever the caller is, administrator included;
    * administrators and unrestricted credentials (service token, legacy
      'all' tokens): every agent namespace, plus the wildcard (requests are
      forwarded unchanged — what an 'all' credential could already do);
    * everybody else: the agent scopes in their read set / write set. A
      reader grant shows up in `read`, never in `write`.

    `blocked` lists the work-space agent namespaces this caller may never
    touch — the gateway refuses them even under the wildcard, and filters
    them out of unfiltered answers. Present only when some exist, so the
    answer is unchanged on an install without work spaces.
    """
    users = reg.get("users") or {}
    space_agents = sorted(a for a, d in users.items()
                          if _n(d.get("kind")) == own.KIND_AGENT and own.is_space_scope(reg, a))
    agents = sorted(a for a, d in users.items()
                    if _n(d.get("kind")) == own.KIND_AGENT and d.get("active")
                    and not own.is_space_scope(reg, a))
    space = getattr(act, "space", None)
    if space is not None:
        ag = space.agent_scope
        read = [ag] if ag in act.scopes else []
        ws = act.scopes if act.write_scopes is None else act.write_scopes
        write = [ag] if ag in read and ag in ws else []
        out = {"user_id": act.user_id, "via": act.via, "wildcard": False,
               "read": read, "write": write, "default": ag if read else None,
               "owners": {a: own.owner_of(reg, a) for a in read}, "space": space.id}
        blocked = [a for a in space_agents if a not in read]
        if blocked:
            out["blocked"] = blocked
        return out
    out_blocked = {"blocked": space_agents} if space_agents else {}
    if act.is_admin or act.unrestricted:
        return {"user_id": act.user_id, "via": act.via, "wildcard": True,
                "read": agents, "write": agents, "default": None,
                "owners": {a: own.owner_of(reg, a) for a in agents}, **out_blocked}
    read = [s for s in act.scopes if s in agents]
    ws = act.scopes if act.write_scopes is None else act.write_scopes
    write = [s for s in ws if s in agents and s in read]
    if act.user_id in agents:
        default = act.user_id if act.user_id in write else None
    else:
        mine = own.default_agent_scope(act.user_id)
        default = mine if mine in write else (write[0] if write else None)
    return {"user_id": act.user_id, "via": act.via, "wildcard": False,
            "read": read, "write": write, "default": default,
            "owners": {a: own.owner_of(reg, a) for a in read}, **out_blocked}


def _scope_row(reg: Dict[str, Any], uid: str, d: Dict[str, Any]) -> Dict[str, Any]:
    kind = _n(d.get("kind")) or own.KIND_HUMAN
    return {"id": uid, "display_name": d.get("display_name") or uid, "kind": kind,
            "active": bool(d.get("active")),
            "owner": own.owner_of(reg, uid) if kind == own.KIND_AGENT else (
                uid if kind == own.KIND_HUMAN else ""),
            "readers": own.readers_of(reg, uid)}


def _grants(reg: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for row in reg.get("grants") or []:
        r = list(row) + [None] * 4
        out.append({"subject": _n(r[0]), "object": _n(r[1]), "mode": _n(r[2]),
                    "granted_by": r[3] or ""})
    return out


def space_scopes_of(reg: Dict[str, Any], uid: str) -> List[Dict[str, Any]]:
    """The work scopes `uid` reaches as a space member (SPEC §49), for the
    «Accessi alle memorie» page. Listed apart from the grants on purpose:
    they never enter a token, only the space they belong to. Empty while
    SPACES_ENABLED is off."""
    if not sp.spaces_enabled(os.environ):
        return []
    out = []
    members = reg.get("space_members") or {}
    for sid, s in sorted((reg.get("spaces") or {}).items()):
        m = (members.get(sid) or {}).get(uid)
        if not m or s.get("kind") != sp.SPACE_WORK or s.get("status") == "archived":
            continue
        out.append({"space_id": sid, "name": s.get("name") or sid, "scope": s.get("scope_id"),
                    "agent_scope": own.work_agent_scope(s.get("scope_id") or ""),
                    "role": m.get("role"), "project_scope": m.get("project_scope") or "all"})
    return out


def overview(act, reg: Dict[str, Any]) -> Dict[str, Any]:
    # Work scopes live in their spaces, not in this page's grant matrix.
    reg = {**reg, "users": {u: d for u, d in (reg.get("users") or {}).items()
                            if not own.is_space_scope(reg, u)}}
    users = reg.get("users") or {}
    order = {"human": 0, "shared": 1, "agent": 2}
    ids = sorted(users, key=lambda u: (order.get(_n(users[u].get("kind")), 3), u))
    if act.is_admin:
        return {
            "is_admin": True, "user_id": act.user_id,
            "users": [{"user_id": u, "display_name": users[u].get("display_name") or u,
                       "kind": _n(users[u].get("kind")) or "human",
                       "active": bool(users[u].get("active")),
                       "is_admin": bool(users[u].get("is_admin"))}
                      for u in ids if _n(users[u].get("kind")) == own.KIND_HUMAN],
            "scopes": [_scope_row(reg, u, users[u]) for u in ids],
            "grants": _grants(reg),
            "spaces": space_scopes_of(reg, act.user_id),
        }
    # Non-admin: read-only. "My data" = myself + the agent scopes I own; for
    # each, who can read it. Plus what I can read and why. Nothing about
    # scopes that do not concern me.
    me = act.user_id
    mine = [me] + own.owned_agents(reg, me)
    readable = own.readable_scopes(reg, me)
    rel = {}
    for s in readable:
        if s == me:
            rel[s] = "self"
        elif own.owner_of(reg, s) == me:
            rel[s] = "owner"
        else:
            modes = {g["mode"] for g in _grants(reg) if g["subject"] == me and g["object"] == s}
            rel[s] = "member" if "member" in modes else ("reader" if "reader" in modes else "")
    return {
        "is_admin": False, "user_id": me,
        "scopes": [_scope_row(reg, s, users.get(s) or {}) for s in mine if s in users],
        "can_read": [{"id": s, "kind": _n((users.get(s) or {}).get("kind")) or "human",
                      "display_name": (users.get(s) or {}).get("display_name") or s,
                      "owner": own.owner_of(reg, s), "via": rel.get(s, ""),
                      "writable": s in own.writable_scopes(reg, me)}
                     for s in readable],
        "admins_read_all": True,
        "spaces": space_scopes_of(reg, me),
    }


def make_router(*, get_pg_conn: Callable[[], Any], any_actor: Callable[..., Any],
                admin_only: Callable[..., Any], get_registry: Callable[[], Dict[str, Any]],
                refresh: Callable[[], None]) -> APIRouter:
    """`get_registry()` is server.py's registry() (with `grants`), `refresh()`
    reloads it and the scope resolver after a write."""
    router = APIRouter()

    @router.get("/v1/memory-access")
    def access_overview(act=Depends(any_actor)):
        return overview(act, get_registry())

    @router.get("/v1/memory-access/agent-namespaces")
    def agent_namespaces(act=Depends(any_actor)):
        return namespaces_for(act, get_registry())

    @router.get("/v1/memory-access/admin-check", status_code=204)
    def admin_check(act=Depends(any_actor)):
        if not act.is_admin:
            raise _err(403, "auth.admin_only", "administrator privileges required")
        return Response(status_code=204)

    @router.post("/v1/memory-access/grants")
    def grant(req: GrantBody, act=Depends(admin_only)):
        reg = get_registry()
        users = reg.get("users") or {}
        s, o, m = _n(req.subject), _n(req.object), _n(req.mode) or "reader"
        if m not in ("reader", "member"):
            raise _err(422, "grant.bad_mode", "mode must be 'reader' or 'member'")
        if s == o:
            raise _err(422, "grant.self", "a scope always reads itself: redundant grant")
        for u in (s, o):
            if not (users.get(u) or {}).get("active"):
                raise _err(404, "grant.unknown_user", f"'{u}' does not exist or is deactivated")
            if own.is_space_scope(reg, u):
                # A grant would merge a work space into tokens (SPEC §46/§49).
                raise _err(422, "grant.space_scope",
                           f"'{u}' belongs to a work space: add the person to the space instead")
        sk, ok = _n(users[s].get("kind")), _n(users[o].get("kind"))
        if sk != own.KIND_HUMAN:
            # A group has nobody behind it who reads; an agent reads only
            # its own scope (ownership.readable_scopes): a grant to them
            # would be an inert row that looks like a permission.
            raise _err(422, "grant.subject_not_person", "only a person can be given access")
        if m == "member" and ok != own.KIND_SHARED:
            raise _err(422, "grant.not_shared", f"'{o}' is not a shared group: use mode='reader'")
        if ok == own.KIND_AGENT and own.owner_of(reg, o) == s:
            raise _err(422, "grant.owner", f"'{s}' owns '{o}' and already reads and writes it")
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_scope_grants(subject,object,mode,granted_by) "
                            "VALUES(%s,%s,%s,%s) ON CONFLICT (subject,object,mode) DO NOTHING",
                            (s, o, m, f"api:{act.user_id}"))
                if m == "member":   # doppia scrittura finché brain_user_groups esiste
                    cur.execute("INSERT INTO brain_user_groups VALUES(%s,%s) ON CONFLICT DO NOTHING",
                                (s, o))
            conn.commit()
        finally:
            conn.close()
        refresh()
        return {"status": "granted", "subject": s, "object": o, "mode": m}

    @router.delete("/v1/memory-access/grants")
    def revoke(subject: str, object: str, mode: str = "reader", act=Depends(admin_only)):
        s, o, m = _n(subject), _n(object), _n(mode) or "reader"
        if m not in ("reader", "member"):
            raise _err(422, "grant.bad_mode", "mode must be 'reader' or 'member'")
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM brain_scope_grants WHERE subject=%s AND object=%s AND mode=%s",
                            (s, o, m))
                removed = cur.rowcount
                if m == "member":
                    cur.execute("DELETE FROM brain_user_groups WHERE user_id=%s AND shared_id=%s",
                                (s, o))
            conn.commit()
        finally:
            conn.close()
        refresh()
        if not removed:
            raise _err(404, "grant.not_found", "grant not found")
        return {"status": "revoked", "subject": s, "object": o, "mode": m}

    @router.post("/v1/memory-access/agent-scopes")
    def create_agent_scope(req: AgentScopeBody, act=Depends(any_actor)):
        who = _n(req.owner) or act.user_id
        if who != act.user_id and not act.is_admin:
            raise _err(403, "agent.owner_admin_only",
                       "only an administrator can create agent scopes for someone else")
        reg = get_registry()
        try:
            sid, create = own.plan_agent_scope(reg, who, req.scope_id)
        except own.AgentScopeError as e:
            raise _err(e.status, e.code, str(e))
        if not create:
            raise _err(409, "agent.exists", f"agent scope '{sid}' already exists")
        disp = (req.display_name or "").strip()[:80] or \
            f"{(reg.get('users') or {}).get(who, {}).get('display_name') or who} — agents"
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                _create_agent_scope(cur, sid, who, disp)
            conn.commit()
        finally:
            conn.close()
        refresh()
        return {"status": "created", "scope": sid, "owner": who}

    @router.patch("/v1/memory-access/agent-scopes/{scope_id}")
    def set_agent_owner(scope_id: str, req: AgentScopePatch, act=Depends(admin_only)):
        reg = get_registry()
        users = reg.get("users") or {}
        sid, who = _n(scope_id), _n(req.owner_id)
        if own.is_space_scope(reg, sid):
            raise _err(422, "agent.space_scope", f"'{sid}' belongs to a work space")
        if _n((users.get(sid) or {}).get("kind")) != own.KIND_AGENT:
            raise _err(404, "agent.not_agent_scope", f"'{sid}' is not an agent scope")
        wd = users.get(who) or {}
        if not wd.get("active") or _n(wd.get("kind")) != own.KIND_HUMAN:
            raise _err(422, "agent.owner_not_human", "the owner must be an active person")
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("UPDATE brain_users SET owner_id=%s WHERE user_id=%s AND kind='agent'",
                            (who, sid))
            conn.commit()
        finally:
            conn.close()
        refresh()
        return {"status": "updated", "scope": sid, "owner": who}

    return router
