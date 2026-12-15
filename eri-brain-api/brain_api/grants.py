# SPDX-License-Identifier: MPL-2.0
"""Memory grants and the caller's identity (/v1/users/{user_id}/grants, /v1/me)."""

import os
import spaces as _spaces_api
from brain_core.auth.deps import (
    require_actor as any_actor,
    require_admin as admin_only,
    self_or_admin as self_or_admin_dep,
)
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from .store import get_pg_conn
from .identity import (
    _actor_dict,
    _memberships,
    _scope_resolver,
    _token_scopes,
    known_users,
    norm_user,
    registry,
)
from .audit import _audit

router = APIRouter()

# ── MCP per-client tokens ────────────────────────────────────────────────────
# Show-once bearer tokens for the eri-brain-mcp endpoint. Only the SHA-256 hash is
# stored; the plaintext exists once, in the POST / response. eri-brain-mcp verifies
# by sending the hash to /v1/mcp-tokens/verify (plaintext never leaves it).
BRAIN_ADMIN_TOKEN = os.getenv("BRAIN_ADMIN_TOKEN", "")

# ── Who is calling ────────────────────────────────────────────────────────
# Two ways to authenticate, and the order matters:
#
#   1. OIDC identity. oauth2-proxy (brain-auth) verifies the session and passes
#      X-Forwarded-Email; if that address is in brain_users.emails,
#      the actor is that person, administrator only if they really are.
#   2. Admin token. No identity but a valid X-Admin-Token:
#      full administrator. This is the case of a deployment on a trusted LAN, where the
#      proxy injects the token and there is no OIDC in front.
#
# Identity wins over the token because it is more specific: behind authentication the
# proxy injects the service token anyway, and if that won every connected
# user would appear as administrator.
# Authorization has been moved to brain_core.auth (see configure() above):
# the actor resolver, the trust in X-Forwarded-Email and the self/admin rules
# live there, in one place and covered by tests. The functions that
# used to be here — actor(), require_admin(), require_self_or_admin(), _check_admin()
# — were removed instead of left inert: a dead authorization helper
# is an invitation to reuse it believing it is active.

# ── Visibility grants ────────────────────────────────────────────────
# A single table expresses everything: group membership ('member') and
# read permission ('reader', with which an AI agent becomes visible to one
# person and not to another). The administrator composes them; the user sees only
# their own, to know what is granted to them and by whom.

class GrantRequest(BaseModel):
    object: str = Field(min_length=2, max_length=63)
    mode: str = "reader"          # member | reader

@router.get("/v1/users/{user_id}/grants")
def list_grants(user_id: str, act = Depends(self_or_admin_dep())):
    uid = norm_user(user_id)
    out = _scope_resolver.grants_of(uid)
    return {"user_id": uid,
            "grants": out,
            "scopes": _token_scopes(uid),
            "actor": _actor_dict(act)}

@router.post("/v1/users/{user_id}/grants")
def add_grant(user_id: str, req: GrantRequest, act = Depends(admin_only)):
    """Granting visibility is an administrative decision: a user cannot
    give themselves access to another's data."""
    uid = norm_user(user_id)
    obj = norm_user(req.object)
    mode = (req.mode or "reader").strip().lower()
    if mode not in ("member", "reader"):
        raise HTTPException(422, "mode must be 'member' or 'reader'",
                            headers={"X-Error-Code": "grant.bad_mode"})
    if uid == obj:
        raise HTTPException(422, "a user always sees themselves: redundant grant",
                            headers={"X-Error-Code": "grant.self"})
    for u in (uid, obj):
        if u not in known_users():
            raise HTTPException(404, f"user '{u}' does not exist or is deactivated",
                                headers={"X-Error-Code": "grant.unknown_user"})
    if mode == "member" and registry()["users"].get(obj, {}).get("kind") != "shared":
        raise HTTPException(422, f"'{obj}' is not a shared group: use mode='reader'",
                            headers={"X-Error-Code": "grant.not_shared"})
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            # DO NOTHING, not DO UPDATE: `granted_by` is an audit field and
            # re-granting a visibility that already exists must not rewrite its
            # origin. With the upsert, a simple re-click erased the trace
            # of who had really granted it — turning an idempotent operation
            # into a silent loss of provenance.
            cur.execute("INSERT INTO brain_scope_grants(subject,object,mode,granted_by) "
                        "VALUES(%s,%s,%s,%s) ON CONFLICT (subject,object,mode) DO NOTHING",
                        (uid, obj, mode, f"api:{act.user_id}"))
            if mode == "member":     # double write while the old table exists
                cur.execute("INSERT INTO brain_user_groups VALUES(%s,%s) ON CONFLICT DO NOTHING",
                            (uid, obj))
        conn.commit()
    finally:
        conn.close()
    registry(force=True); _scope_resolver.invalidate()
    # both sides: who gains access, and whose data becomes readable
    _audit(act, uid, "grant.add", subject=uid, object=obj, mode=mode)
    _audit(act, obj, "grant.add", subject=uid, object=obj, mode=mode)
    return {"status": "granted", "subject": uid, "object": obj, "mode": mode}

@router.delete("/v1/users/{user_id}/grants/{object_id}")
def revoke_grant(user_id: str, object_id: str, mode: str = "reader", act = Depends(admin_only)):
    uid, obj = norm_user(user_id), norm_user(object_id)
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM brain_scope_grants WHERE subject=%s AND object=%s AND mode=%s",
                        (uid, obj, mode))
            removed = cur.rowcount
            if mode == "member":
                cur.execute("DELETE FROM brain_user_groups WHERE user_id=%s AND shared_id=%s", (uid, obj))
        conn.commit()
    finally:
        conn.close()
    registry(force=True); _scope_resolver.invalidate()
    if not removed:
        raise HTTPException(404, "grant not found",
                            headers={"X-Error-Code": "grant.not_found"})
    _audit(act, uid, "grant.revoke", subject=uid, object=obj, mode=mode)
    _audit(act, obj, "grant.revoke", subject=uid, object=obj, mode=mode)
    return {"status": "revoked", "subject": uid, "object": obj, "mode": mode}

@router.get("/v1/me")
def whoami(act = Depends(any_actor)):
    """Identity of the current user — the dashboard builds self-service
    on it: whoever is not an administrator sees and edits only their own
    links."""
    if getattr(act, "capabilities", None):
        # a token narrowed to some capabilities (code.capture): identity only, no registry, memberships or spaces
        return {"user_id": act.user_id, "via": act.via, "capabilities": sorted(act.capabilities)}
    from .mounts import _spaces_router  # lazy: mounts is loaded after this module
    d = registry()["users"].get(act.user_id, {})
    memberships = _memberships(act.user_id)
    return {**_actor_dict(act),
            "display_name": d.get("display_name", act.user_id),
            "kind": d.get("kind", "human"),
            "memberships": memberships,
            # what `user_scope: "@me"` resolves to when this user issues a token
            "app_scope": "+".join([act.user_id] + memberships),
            # Additive (SPEC §49, §50): with SPACES_ENABLED off, the personal
            # space only; `space` (in _actor_dict) only inside a work space.
            "spaces": _spaces_router.my_spaces(act),
            "default_space": _spaces_api.sp.personal_space_id(act.user_id)}
