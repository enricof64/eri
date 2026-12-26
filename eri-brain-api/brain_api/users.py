# SPDX-License-Identifier: MPL-2.0
"""User registry administration (/v1/users) and the audit views."""

import re
from brain_core.auth.deps import (
    require_actor as any_actor,
    require_admin as admin_only,
    self_or_admin as self_or_admin_dep,
)
from brain_core.assistant_name import check_assistant_name as _check_aname
from brain_core.scopes import ownership as _own
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from .safelog import safe_trace
from .store import get_pg_conn
from .identity import _lc, require_service, _scope_resolver, _space_store, merge_scopes, norm_user, registry
from .audit import _audit, _audit_rows

router = APIRouter()

# ── User registry API ────────────────────────────────────────────────────────

class UserCreate(BaseModel):
    user_id: str
    display_name: str
    kind: str = "human"              # human | agent | shared
    emails: List[str] = []
    is_primary: bool = False
    persona_prompt: Optional[str] = None
    is_admin: bool = False
    memberships: List[str] = []      # shared user_ids this user belongs to
    owner_id: Optional[str] = None   # kind='agent' only: the person running it
    assistant_name: Optional[str] = None   # the name this person gives their assistant (None/'' = follow the instance)

class UserPatch(BaseModel):
    display_name: Optional[str] = None
    kind: Optional[str] = None
    emails: Optional[List[str]] = None
    is_primary: Optional[bool] = None
    persona_prompt: Optional[str] = None
    active: Optional[bool] = None
    is_admin: Optional[bool] = None
    memberships: Optional[List[str]] = None
    owner_id: Optional[str] = None   # kind='agent' only ('' clears)
    assistant_name: Optional[str] = None   # '' clears (follow the instance setting); validated like the self route

class AssistantNameIn(BaseModel):
    name: Optional[str] = None       # null clears: the person follows the instance setting again

def _clean_assistant_name(raw: Optional[str]) -> Optional[str]:
    """The validated name, or None for «follow the instance» (null or ''). 422 with a stable code otherwise:
    `assistant_name.<reason>` in the X-Error-Code header (reasons: brain_core.assistant_name.CODES)."""
    if raw is None or raw == "":
        return None
    clean, why = _check_aname(raw)
    if clean is None:
        raise HTTPException(422, f"not an acceptable assistant name ({why})",
                            headers={"X-Error-Code": f"assistant_name.{why}"})
    return clean

@router.get("/v1/users/")
def list_users(active: bool = False, act = Depends(any_actor)):
    """Who exists, as far as the requester can know.

    Isolation is the default: a person sees themselves, the groups they
    belong to and the agents granted to them — and of the others **never** the
    emails or memberships. Before, this route returned to anyone with
    a valid token the whole registry with the real addresses: on a home instance
    it is a nuisance, on a multi-user system it is a data leak.

    The exceptions are the administrator and the service token: the latter is
    the traffic between containers, and eri-brain-ingest needs the full list to
    distribute documents among users.
    """
    reg = registry(force=True)
    # The workspace rows (kind='work' and their agent scope) are
    # neither people nor groups: they are seen from /v1/spaces and /v1/admin/spaces.
    reg = {**reg, "users": {u: d for u, d in reg["users"].items()
                            if not _own.is_space_scope(reg, u)}}
    full = act.is_admin or act.via == "service-token"
    order = lambda kv: (not kv[1]["is_primary"],
                        {"human": 0, "shared": 1, "agent": 2}.get(kv[1]["kind"], 3), kv[0])
    if full:
        out = []
        for uid, d in sorted(reg["users"].items(), key=order):
            if active and not d["active"]:
                continue
            out.append({**d, "memberships": reg["groups"].get(uid, []),
                        "services": sorted(s for (u, s) in reg["services"] if u == uid)})
        return {"results": out, "primary": reg["primary"], "scoped": False}

    visible = {v["user_id"]: v for v in _scope_resolver.visible_users(act.user_id)}
    out = []
    for uid, d in sorted(reg["users"].items(), key=order):
        if uid not in visible or (active and not d["active"]):
            continue
        row = dict(visible[uid])
        if uid == act.user_id:      # of themselves one sees everything
            row = {**d, **row, "memberships": reg["groups"].get(uid, []),
                   "services": sorted(s for (u, s) in reg["services"] if u == uid)}
        out.append(row)
    return {"results": out, "primary": act.user_id, "scoped": True}

@router.get("/v1/internal/groups/{group}/members")
def group_members(group: str, act = Depends(require_service)):
    """The active people who are members of the shared account `group` (the `member` grants plus the legacy
    brain_user_groups), whoever asks: /v1/users/ shows memberships only per caller. Service credential only
    (container to container, like the other /v1/internal routes); brain-assist uses it to prove that EVERY person an agent is shared with is in the group a tool
    server moves to (SPEC 447)."""
    g = _lc(group)
    reg = registry()
    if (reg["users"].get(g) or {}).get("kind") != "shared":
        raise HTTPException(404, "not a shared account")
    members = sorted(u for u, d in reg["users"].items()
                     if d["kind"] == "human" and d["active"] and g in _scope_resolver.memberships(u))
    return {"group": g, "members": members}

@router.get("/v1/users/by-email/{email}")
def user_by_email(email: str, act = Depends(any_actor)):
    # Internal: brain_auth uses it in the MCP servers. Open to anyone it would be
    # an oracle that, given an email, returns its scopes.
    if not (act.is_admin or act.via == "service-token"):
        raise HTTPException(403, "internal route")
    e = email.strip().lower()
    reg = registry()
    for uid, d in reg["users"].items():
        if d["active"] and e in [x.lower() for x in d["emails"]]:
            # Same rule as an MCP token of that person: the GRANTS decide (self, groups, owned agents, `reader`
            # grants). Agents used to be added by co-membership in a legacy group, which kept a revoked
            # `reader` grant alive for web chat and for the MCP servers in OIDC mode (audit 2026-12, H3).
            scopes = _scope_resolver.readable_of(uid)
            writable = [w for w in _scope_resolver.writable_of(uid) if w in scopes]
            return {"user_id": uid, "scopes": scopes, "writable_scopes": writable, "kind": d["kind"]}
    return {"user_id": None, "scopes": []}

def _valid_uid(uid: str) -> str:
    uid = (uid or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{1,30}", uid):
        raise HTTPException(422, "user_id must be lowercase [a-z0-9_-], 2-31 chars")
    return uid

def _set_memberships(cur, uid: str, memberships: List[str]):
    cur.execute("DELETE FROM brain_user_groups WHERE user_id=%s", (uid,))
    cur.execute("DELETE FROM brain_scope_grants WHERE subject=%s AND mode='member'", (uid,))
    for sid in memberships:
        cur.execute("SELECT kind FROM brain_users WHERE user_id=%s", (sid,))
        row = cur.fetchone()
        if not row or row[0] != "shared":
            raise HTTPException(422, f"membership target '{sid}' is not a shared user")
        cur.execute("INSERT INTO brain_user_groups VALUES(%s,%s) ON CONFLICT DO NOTHING", (uid, sid))
        # Double write during the transition: reads now go through the
        # grants, so writing only the groups would make every change
        # made from the UI mute — the classic change that seems to have succeeded and does
        # nothing.
        cur.execute("INSERT INTO brain_scope_grants(subject,object,mode,granted_by) "
                    "VALUES(%s,%s,'member',%s) ON CONFLICT DO NOTHING",
                    (uid, sid, "api:set_memberships"))

def _check_agent_owner(kind: str, owner_id: Optional[str]) -> str:
    """An owner only makes sense on an agent scope, and must be an active person."""
    o = (owner_id or "").strip().lower()
    if not o:
        return ""
    if kind != "agent":
        raise HTTPException(422, "owner_id applies to kind='agent' only",
                            headers={"X-Error-Code": "agent.owner_on_non_agent"})
    d = registry()["users"].get(o) or {}
    if not d.get("active") or d.get("kind") != "human":
        raise HTTPException(422, f"owner '{o}' must be an active person",
                            headers={"X-Error-Code": "agent.owner_not_human"})
    return o

@router.post("/v1/users/")
def create_user(req: UserCreate, act = Depends(admin_only)):
    uid = _valid_uid(req.user_id)
    if req.kind not in ("human", "agent", "shared"):
        raise HTTPException(422, "kind must be human|agent|shared")
    owner = _check_agent_owner(req.kind, req.owner_id)
    aname = _clean_assistant_name(req.assistant_name)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if req.is_primary:
                cur.execute("UPDATE brain_users SET is_primary=false")
            cur.execute("INSERT INTO brain_users(user_id,display_name,kind,emails,is_primary,persona_prompt,is_admin) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(user_id) DO NOTHING RETURNING user_id",
                        (uid, req.display_name.strip(), req.kind,
                         [e.strip().lower() for e in req.emails], req.is_primary,
                         req.persona_prompt, req.is_admin))
            if not cur.fetchone():
                raise HTTPException(409, f"user '{uid}' already exists")
            if owner:
                cur.execute("UPDATE brain_users SET owner_id=%s WHERE user_id=%s", (owner, uid))
            if aname:
                cur.execute("UPDATE brain_users SET assistant_name=%s WHERE user_id=%s", (aname, uid))
            _set_memberships(cur, uid, req.memberships)
    finally:
        conn.close()
    if req.kind == "human":
        # Their personal space (SPEC §49); if the tables are missing it does not matter:
        # the id is computable and /v1/spaces shows it anyway.
        try:
            _space_store.ensure_personal(uid)
        except Exception:
            pass
    registry(force=True)
    _audit(act, uid, "user.create")
    return {"status": "created", "user_id": uid}

def _not_a_space_scope(uid: str) -> str:
    """The registry rows of work spaces are managed by /v1/spaces only."""
    if _own.is_space_scope(registry(), uid):
        raise HTTPException(404, f"user '{uid}' not found",
                            headers={"X-Error-Code": "user.not_found"})
    return uid

def _is_erased(uid: str) -> bool:
    """`erased:<id>` is left by POST /v1/admin/erase: the id must not come back (audit P-1)."""
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM brain_settings WHERE key = %s", ("erased:" + uid,))
            return cur.fetchone() is not None
    finally:
        conn.close()


@router.patch("/v1/users/{user_id}")
def patch_user(user_id: str, req: UserPatch, act = Depends(admin_only)):
    uid = norm_user(_not_a_space_scope(_lc(user_id)))
    if _is_erased(uid):
        # Reactivating it would let the next ingest index the person's sources again under the same id.
        raise HTTPException(409, f"user '{uid}' was erased and cannot be changed or reactivated",
                            headers={"X-Error-Code": "user.erased"})
    if req.active is False and uid == registry()["primary"] and not req.is_primary:
        # same rule as DELETE: many fallbacks use the primary, it must stay active
        raise HTTPException(422, "cannot deactivate the primary user",
                            headers={"X-Error-Code": "user.primary"})
    # Removing the last administrator would leave the installation with nobody
    # who can create another: the only way out is from the database.
    if req.is_admin is False or req.active is False:
        admins = {u for u, d in registry(force=True)["users"].items()
                  if d.get("is_admin") and d["active"]}
        if admins == {uid}:
            raise HTTPException(422, "cannot remove the last administrator",
                                headers={"X-Error-Code": "user.last_admin"})
    sets, vals = [], []
    for f in ("display_name", "kind", "persona_prompt", "active", "is_admin"):
        v = getattr(req, f)
        if v is not None:
            sets.append(f"{f}=%s"); vals.append(v)
    if req.emails is not None:
        sets.append("emails=%s"); vals.append([e.strip().lower() for e in req.emails])
    if req.owner_id is not None:
        kind = req.kind or (registry()["users"].get(uid) or {}).get("kind") or "human"
        sets.append("owner_id=%s"); vals.append(_check_agent_owner(kind, req.owner_id) or None)
    if req.assistant_name is not None:
        sets.append("assistant_name=%s"); vals.append(_clean_assistant_name(req.assistant_name))
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            if req.is_primary:
                cur.execute("UPDATE brain_users SET is_primary=false")
                sets.append("is_primary=true")
            if sets:
                cur.execute(f"UPDATE brain_users SET {', '.join(sets)} WHERE user_id=%s", (*vals, uid))
                if cur.rowcount == 0:
                    raise HTTPException(404, f"user '{uid}' not found")
            if req.memberships is not None:
                _set_memberships(cur, uid, req.memberships)
    finally:
        conn.close()
    registry(force=True)
    if req.active is False:
        # same end of access as DELETE: tokens, impersonation sessions, cached verdicts
        _scope_resolver.invalidate()
        _revoke_access_of(uid)
    _audit(act, uid, "user.update",
           fields=sorted(k for k, v in req.model_dump().items() if v is not None))
    return {"status": "updated", "user_id": uid}

def _revoke_access_of(uid: str) -> None:
    """Deactivating a person ends everything that still carries their name: their MCP tokens (and the ones
    they issued for a work space or for their agents, or with scope `all`), and the «configura come»
    sessions they run or are the target of. Verifiers also refuse the tokens of a deactivated person on their
    own; this removes the rows so a reactivation does not bring old credentials back to life."""
    owned_agents = _own.owned_agents(registry(), uid)
    from .tokens import _ensure_mcp_tokens_table      # lazy: tokens imports this package's identity first
    _ensure_mcp_tokens_table()
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(
                    "DELETE FROM mcp_tokens WHERE split_part(user_scope, '+', 1)=%s "
                    "OR (created_by=%s AND (user_scope='all' OR COALESCE(space_id,'')<>'' "
                    "OR split_part(user_scope, '+', 1) = ANY(%s)))",
                    (uid, uid, owned_agents))
            except Exception:
                conn.rollback()      # schema without the space column
                cur.execute(
                    "DELETE FROM mcp_tokens WHERE split_part(user_scope, '+', 1)=%s "
                    "OR (created_by=%s AND (user_scope='all' OR split_part(user_scope, '+', 1) = ANY(%s)))",
                    (uid, uid, owned_agents))
            conn.commit()    # the tokens are gone for good: the rollback below must not take them back
            try:
                import time as _t
                cur.execute("UPDATE brain_impersonation SET ended_at=%s, end_reason='user_deactivated' "
                            "WHERE ended_at IS NULL AND (admin=%s OR target=%s)", (_t.time(), uid, uid))
            except Exception:
                conn.rollback()      # the table exists only once a session was ever opened
        conn.commit()
    except Exception:
        # the verifiers refuse a deactivated person's tokens on their own: do not fail the deactivation
        import traceback
        print(safe_trace())
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        conn.close()
    from .identity import _MCP_VERDICTS
    _MCP_VERDICTS.clear()
    import rest_auth
    rest_auth._cache.clear()


@router.delete("/v1/users/{user_id}")
def delete_user(user_id: str, act = Depends(admin_only)):
    """Deactivate (soft): memories stay, the user just disappears from every loop.
    This NEVER deletes data. Erasing a person (GDPR art. 17) is a second, deliberate step:
    `POST /v1/admin/erase {"kind": "user", "id": "<id>"}` is a dry run that reports what would go; repeat it with
    `"confirm": "<id>"` to do it (brain_api/erase.py)."""
    uid = norm_user(_not_a_space_scope(_lc(user_id)))
    if uid == registry()["primary"]:
        raise HTTPException(422, "cannot deactivate the primary user")
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE brain_users SET active=false WHERE user_id=%s", (uid,))
            if cur.rowcount == 0:
                raise HTTPException(404, f"user '{uid}' not found")
        conn.commit()
    finally:
        conn.close()
    registry(force=True)
    _scope_resolver.invalidate()
    _revoke_access_of(uid)
    _audit(act, uid, "user.deactivate")
    return {"status": "deactivated", "user_id": uid}

def _store_assistant_name(user_id: str, raw: Optional[str], act) -> dict:
    uid = norm_user(_not_a_space_scope(_lc(user_id)))
    d = registry()["users"].get(uid)
    if not d:
        raise HTTPException(404, f"user '{uid}' not found", headers={"X-Error-Code": "user.not_found"})
    if d.get("kind") != "human":
        raise HTTPException(422, "only a person has an assistant name", headers={"X-Error-Code": "assistant_name.not_a_person"})
    if _is_erased(uid):
        raise HTTPException(409, f"user '{uid}' was erased and cannot be changed",
                            headers={"X-Error-Code": "user.erased"})
    name = _clean_assistant_name(raw)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE brain_users SET assistant_name=%s WHERE user_id=%s", (name, uid))
            if cur.rowcount == 0:
                raise HTTPException(404, f"user '{uid}' not found")
    finally:
        conn.close()
    registry(force=True)
    _audit(act, uid, "user.assistant_name", cleared=name is None)
    return {"user_id": uid, "assistant_name": name}

@router.put("/v1/users/{user_id}/assistant-name")
def set_assistant_name(user_id: str, req: AssistantNameIn, act = Depends(self_or_admin_dep())):
    """The name a person gives their assistant: the person themselves, or an administrator. `{"name": null}` clears it
    (the instance setting applies again). Invalid names are refused with 422 and `X-Error-Code: assistant_name.<reason>`."""
    return _store_assistant_name(user_id, req.name, act)

@router.put("/v1/internal/users/{user_id}/assistant-name")
def set_assistant_name_internal(user_id: str, req: AssistantNameIn, act = Depends(require_service)):
    """Same, for brain-assist: it has already authenticated the person (PUT /v1/me/assistant-name) and forwards with the
    service credential, which is not an administrator and cannot pass the self-or-admin check on someone's behalf."""
    return _store_assistant_name(user_id, req.name, act)

@router.get("/v1/internal/users/stamp")
def users_stamp(act = Depends(require_service)):
    """A fingerprint of what brain-assist caches from the registry (names, assistant names, activity), so it can notice a
    change made through any route (admin edit included) within seconds instead of waiting out its cache."""
    import hashlib
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, display_name, assistant_name, active FROM brain_users ORDER BY user_id")
            rows = cur.fetchall()
    finally:
        conn.close()
    h = hashlib.sha256(repr([tuple(r) for r in rows]).encode()).hexdigest()[:16]
    return {"stamp": h}

@router.get("/v1/users/{user_id}/audit")
def user_audit(user_id: str, limit: int = 100, act = Depends(self_or_admin_dep())):
    """What others (administrators) did on this person's configuration. The
    person sees their own; an administrator anyone's."""
    uid = norm_user(user_id)
    return {"user_id": uid,
            "events": _audit_rows("WHERE target=%s", (uid,), max(1, min(int(limit), 500)))}

@router.get("/v1/admin/audit")
def admin_audit(limit: int = 200, target: str = "", actor: str = "", act = Depends(admin_only)):
    """Every action taken on behalf of another user (administrators only)."""
    conds, args = [], []
    if target:
        conds.append("target=%s"); args.append(_lc(target))
    if actor:
        conds.append("actor=%s"); args.append(_lc(actor))
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    return {"events": _audit_rows(where, tuple(args), max(1, min(int(limit), 1000)))}
