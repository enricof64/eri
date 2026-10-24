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
# Show-once bearer tokens for the mem0-mcp endpoint. Only the SHA-256 hash is
# stored; the plaintext exists once, in the POST / response. mem0-mcp verifies
# by sending the hash to /v1/mcp-tokens/verify (plaintext never leaves it).
BRAIN_ADMIN_TOKEN = os.getenv("BRAIN_ADMIN_TOKEN", "")

# ── Chi sta chiamando ────────────────────────────────────────────────────────
# Due modi di autenticarsi, e l'ordine conta:
#
#   1. Identità OIDC. oauth2-proxy (brain-auth) verifica la sessione e passa
#      X-Forwarded-Email; se quell'indirizzo risulta in brain_users.emails,
#      l'attore è quella persona, amministratore solo se lo è davvero.
#   2. Token di amministrazione. Nessuna identità ma X-Admin-Token valido:
#      amministratore pieno. È il caso di un deployment su LAN fidata, dove il
#      proxy inietta il token e non c'è OIDC davanti.
#
# L'identità vince sul token perché è più specifica: dietro autenticazione il
# proxy inietta comunque il token di servizio, e se vincesse quello ogni utente
# connesso risulterebbe amministratore.
# L'autorizzazione è passata a brain_core.auth (vedi configure() più in alto):
# il risolutore dell'attore, la fiducia in X-Forwarded-Email e le regole
# self/admin vivono lì, in un posto solo e coperti da test. Le funzioni che
# stavano qui — actor(), require_admin(), require_self_or_admin(), _check_admin()
# — sono state rimosse invece di lasciate inerti: un helper di autorizzazione
# morto è un invito a riusarlo credendolo attivo.

# ── Concessioni di visibilità ────────────────────────────────────────────────
# Una sola tabella esprime tutto: appartenenza a un gruppo ('member') e
# permesso di lettura ('reader', con cui un agente AI diventa visibile a una
# persona e non a un'altra). L'amministratore le compone; l'utente vede solo
# le proprie, per sapere cosa gli è concesso e da chi.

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
    """Concedere visibilità è una decisione amministrativa: un utente non può
    darsi da solo accesso ai dati di un altro."""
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
            # DO NOTHING, non DO UPDATE: `granted_by` è un campo di audit e
            # ri-concedere una visibilità che esiste già non deve riscriverne
            # l'origine. Con l'upsert, un semplice ri-clic cancellava la traccia
            # di chi l'aveva concessa davvero — trasformando un'operazione
            # idempotente in una perdita silenziosa di provenienza.
            cur.execute("INSERT INTO brain_scope_grants(subject,object,mode,granted_by) "
                        "VALUES(%s,%s,%s,%s) ON CONFLICT (subject,object,mode) DO NOTHING",
                        (uid, obj, mode, f"api:{act.user_id}"))
            if mode == "member":     # scrittura doppia finché la vecchia tabella esiste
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
    """Identità dell'utente corrente — la dashboard ci costruisce sopra il
    self-service: chi non è amministratore vede e modifica solo i propri
    collegamenti."""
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
