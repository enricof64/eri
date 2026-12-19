# SPDX-License-Identifier: MPL-2.0
"""MCP bearer tokens: issue, list, revoke, verify (/v1/mcp-tokens)."""

import hashlib
import memory_access
import os
import rest_auth
import re
import secrets
import time
import spaces as _spaces_api
from brain_core.auth.deps import require_actor as any_actor
from brain_core.scopes import ownership as _own
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from typing import List, Optional
from .store import get_pg_conn
from .identity import (
    _actor_dict,
    _memberships,
    _refresh_registry,
    _token_scopes,
    _token_writable,
    default_user,
    known_users,
    merge_scopes,
    registry,
)

router = APIRouter()

_mcp_tokens_ready = False

def _ensure_mcp_tokens_table():
    global _mcp_tokens_ready
    if _mcp_tokens_ready: return
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS mcp_tokens (
                    id           SERIAL PRIMARY KEY,
                    name         TEXT NOT NULL UNIQUE,
                    token_hash   TEXT NOT NULL UNIQUE,
                    token_prefix TEXT NOT NULL,
                    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
                    last_used_at TIMESTAMPTZ
                )""")
            cur.execute("ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS "
                        "user_scope TEXT NOT NULL DEFAULT 'all'")
            cur.execute("ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS "
                        "expires_at TIMESTAMPTZ")
            # Who issued the token: without this a non-administrator user
            # cannot see or revoke their own, and would see all of them.
            cur.execute("ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS "
                        "created_by TEXT NOT NULL DEFAULT ''")
        _mcp_tokens_ready = True
    finally:
        conn.close()

SERVICE_TOKEN_NAME = "internal-services"


def _register_named(name: str, token: str, mode: str, label: str, any_mode: bool = False) -> str:
    """Shared body of the two registrations: row `name`, scope `all`, no expiry, only the SHA-256 stored.
    Idempotent and never destructive (same hash or same name = left alone)."""
    import logging
    log = logging.getLogger("eri-brain-api.service-token")
    if (mode.strip().lower() != "enforce" and not any_mode) or not token.strip():
        return "skipped"
    h = hashlib.sha256(token.strip().encode()).hexdigest()
    try:
        _ensure_mcp_tokens_table()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT 1 FROM mcp_tokens WHERE token_hash=%s", (h,))
                if cur.fetchone():
                    return "present"
                cur.execute("SELECT 1 FROM mcp_tokens WHERE name=%s", (name,))
                if cur.fetchone():
                    log.warning("the token named %s is not %s: left untouched (docs/operate/hardening.md).",
                                name, label)
                    return "name-taken"
                cur.execute(
                    "INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, expires_at, created_by) "
                    "VALUES (%s,%s,%s,'all',NULL,'system') ON CONFLICT DO NOTHING",
                    (name, h, token.strip()[:8]))
            log.warning("registered %s as the token %s.", label, name)
            return "registered"
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - never stop the API from starting
        log.warning("could not register %s: %s", label, type(e).__name__)
        return "error"


READONLY_SERVICE_TOKEN_NAME = "internal-services-ro"


def register_readonly_service_token(token: str = None, mode: str = None) -> str:
    """Stage 1 of docs/dev/service-token-narrowing.md. BRAIN_REST_TOKEN_RO (optional) is a second credential of
    scope `all` that the REST front door (shared/rest_auth.py) holds to reads: it must still be a registered row
    to pass the front door in `enforce`. It is NOT in BRAIN_SERVICE_TOKEN_NAMES, so `/v1/internal/*` stays closed
    to it. A value equal to BRAIN_REST_TOKEN, or without the `sbmcp_` prefix, is refused.
    Returns: registered | present | name-taken | skipped | refused | error (skipped = unset)."""
    if mode is None:
        mode = os.getenv("REST_AUTH_MODE") or "enforce"
    token = (os.getenv("BRAIN_REST_TOKEN_RO") if token is None else token) or ""
    full = (os.getenv("BRAIN_REST_TOKEN") or "").strip()
    if token.strip() and full and token.strip() == full:
        return "refused"
    if token.strip() and not token.strip().startswith("sbmcp_"):
        # Only an `sbmcp_` token is resolved to an actor by the verify route; a bare hex value would pass the
        # front door and then be "not authenticated" on every route that asks who is calling.
        return "refused"
    # any mode: an `sbmcp_` token is resolved to an actor through its row, so without the row every read would be
    # "MCP token invalid" in `log` and `off` too (the bare-hex service token is the one that needs no row)
    return _register_named(READONLY_SERVICE_TOKEN_NAME, token, mode, "BRAIN_REST_TOKEN_RO", any_mode=True)


def register_service_token(rest_token: str = None, mode: str = None) -> str:
    """SPEC §788: with REST auth `enforce` the stack's own bearer (BRAIN_REST_TOKEN) must be a row of
    mcp_tokens, or the containers lock each other out. Register it at start-up: name `internal-services`,
    scope `all`, no expiry, only the SHA-256 stored.

    Idempotent and never destructive: a row with the same hash or the same name is left alone (an
    operator-minted `internal-services` token that differs from BRAIN_REST_TOKEN is reported, not replaced).
    Only in `enforce` (log/off do not need it, so an explicit `log` install is not touched).
    Returns: registered | present | name-taken | skipped | error."""
    import logging
    log = logging.getLogger("eri-brain-api.service-token")
    if mode is None:
        mode = os.getenv("REST_AUTH_MODE") or "enforce"
    token = (os.getenv("BRAIN_REST_TOKEN") if rest_token is None else rest_token) or ""
    if mode.strip().lower() != "enforce" or not token.strip():
        return "skipped"
    h = hashlib.sha256(token.strip().encode()).hexdigest()
    try:
        _ensure_mcp_tokens_table()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT 1 FROM mcp_tokens WHERE token_hash=%s", (h,))
                if cur.fetchone():
                    return "present"
                cur.execute("SELECT 1 FROM mcp_tokens WHERE name=%s", (SERVICE_TOKEN_NAME,))
                if cur.fetchone():
                    log.warning("REST auth is enforced but the token named %s is not BRAIN_REST_TOKEN: left "
                                "untouched. If the containers answer 401 to each other, rotate it "
                                "(docs/operate/hardening.md).", SERVICE_TOKEN_NAME)
                    return "name-taken"
                cur.execute(
                    "INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, expires_at, created_by) "
                    "VALUES (%s,%s,%s,'all',NULL,'system') ON CONFLICT DO NOTHING",
                    (SERVICE_TOKEN_NAME, h, token.strip()[:8]))
            log.warning("REST_AUTH_MODE is enforce (the default since SPEC §788): registered BRAIN_REST_TOKEN as "
                        "the token %s. Clients without a bearer token now get 401; an explicit "
                        "REST_AUTH_MODE=log in .env keeps the old behaviour.", SERVICE_TOKEN_NAME)
            return "registered"
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - never stop the API from starting
        log.warning("could not register the service token: %s", type(e).__name__)
        return "error"


TOKEN_MAX_DAYS = 36500     # 100 years: beyond this the SQL interval overflows


class TokenCreateRequest(BaseModel):
    name: str
    # "@me" = the issuer + their shared groups. 'all' must be asked for
    # explicitly (and only an administrator may): it was the default until
    # 2026-10-11, and nine personal clients ended up seeing every user.
    user_scope: str = "@me"
    expires_days: Optional[int] = 90
    # «Collega un agente»: with `agent` (the client: claude-code, pi, hermes,
    # agentmemory…) the token is bound to ONE agent scope of its owner —
    # `agent_scope`, default `<owner>-agents`, created on first use — and
    # `user_scope` is ignored. `owner` lets an administrator connect an agent
    # for someone else. See memory_access.agent_token_scope().
    agent: Optional[str] = None
    agent_scope: Optional[str] = None
    owner: Optional[str] = None
    # Token bound to ONE work space (SPEC §50): it sees and writes only the
    # scopes of that space, as long as its issuer remains a member. Default:
    # the request's active space (X-Brain-Space), if it is a work one.
    space_id: Optional[str] = None
    # SPEC §65: with `space_id`, bind the token to ONE project of that space
    # and/or narrow it to some capabilities (brain_core.auth.capabilities).
    project_id: Optional[str] = None
    capabilities: Optional[List[str]] = None

class TokenVerifyRequest(BaseModel):
    token_hash: str

@router.post("/v1/mcp-tokens/")
def create_mcp_token(req: TokenCreateRequest, act = Depends(any_actor)):
    """An MCP client cannot receive more than its issuer has.

    Only an administrator can issue a token with scope 'all', i.e. an
    assistant that sees everyone's memories. Anyone else can only issue them
    for themselves and for the shared groups they belong to (typically 'family')."""
    _ensure_mcp_tokens_table()
    name = req.name.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,63}", name):
        raise HTTPException(422, "name: 2-64 chars, lowercase letters/digits/._-")
    scope = (req.user_scope or "@me").strip().lower()
    issuer = act.user_id
    space_id = (req.space_id or "").strip() or (act.space.id if act.space is not None else "")
    if act.bound_space:
        raise HTTPException(403, "a space token cannot mint other tokens",
                            headers={"X-Error-Code": "token.bound_cannot_mint"})
    project_id = (req.project_id or "").strip()
    caps = None
    capture_only = False
    if project_id or req.capabilities is not None:
        from brain_core.auth import capabilities as _caps0
        try:
            cleaned = _caps0.clean(req.capabilities) if req.capabilities is not None else None
        except ValueError:
            cleaned = None
        has_capture = bool(cleaned) and "code.capture" in cleaned
        wants_capture = has_capture and cleaned == _caps0.UNBOUND_OK
        if has_capture and (space_id or project_id or cleaned != _caps0.UNBOUND_OK):
            raise HTTPException(422, "code.capture stands alone: a capture token is personal (no work space, no project) "
                                     "and carries no other capability (clear the X-Brain-Space header and space_id)",
                                headers={"X-Error-Code": "token.capture_personal"})
        if wants_capture and getattr(rest_auth, "MODE", "") != "enforce":
            raise HTTPException(409, "capture tokens need REST_AUTH_MODE=enforce on this server",
                                headers={"X-Error-Code": "token.capture_needs_enforce"})
        capture_only = wants_capture and not space_id and not project_id
        if not space_id and not capture_only:
            raise HTTPException(422, "project_id and capabilities need a space token (space_id)",
                                headers={"X-Error-Code": "token.binding_needs_space"})
        from brain_core.auth import capabilities as _caps
        try:
            caps = _caps.clean(req.capabilities)
        except ValueError as e:
            raise HTTPException(422, str(e), headers={"X-Error-Code": "token.bad_capabilities"})
    if capture_only:
        # SPEC §810: a capture token belongs to ONE person (the issuer), never
        # to their groups or to 'all', and is not an agent token.
        if req.agent or req.agent_scope or (req.user_scope or "@me").strip().lower() not in ("@me", "", act.user_id):
            raise HTTPException(422, "a capture token takes no user_scope or agent",
                                headers={"X-Error-Code": "token.capture_exclusive"})
        scope = act.user_id
        if req.expires_days is None or req.expires_days <= 0:
            req.expires_days = 90
        if req.expires_days > 365:
            raise HTTPException(422, "a capture token lasts at most 365 days",
                                headers={"X-Error-Code": "token.capture_expiry"})
    elif space_id:
        scope = _space_token_scope(act, space_id, req, project_id)
    elif req.agent or req.agent_scope:
        # An agent's token: a single agent scope of the owner, never 'all'.
        bound = memory_access.agent_token_scope(
            act, registry(), get_pg_conn, _refresh_registry,
            requested=req.agent_scope, owner=req.owner)
        scope, issuer = bound["scope"], bound["owner"]
    elif scope == "@me":
        # The caller and their shared groups, computed HERE: the dashboard's
        # phone tokens (Collega l'app) no longer depend on what the page
        # believes the memberships are.
        scope = "+".join([act.user_id] + _memberships(act.user_id))
    parts = [p for p in scope.split("+") if p]
    if space_id:
        pass        # validated by _space_token_scope against the membership
    elif scope != "all" and (not parts or any(p not in known_users() for p in parts)):
        raise HTTPException(422, f"user_scope must be 'all' or +-joined registered users ({', '.join(sorted(known_users()))})")
    if not act.is_admin and not (req.agent or req.agent_scope) and not space_id:
        allowed = (set(merge_scopes(act.user_id)) | set(_memberships(act.user_id))
                   | set(_own.owned_agents(registry(), act.user_id)))
        if scope == "all":
            raise HTTPException(403, "only an administrator can create a token scoped to all users",
                                headers={"X-Error-Code": "token.all_users_admin_only"})
        outside = sorted(set(parts) - allowed)
        if outside:
            raise HTTPException(403, "you can only create tokens for yourself and your shared groups "
                                     f"({'+'.join(sorted(allowed))}); not allowed: {', '.join(outside)}",
                                headers={"X-Error-Code": "token.scope_not_allowed"})
    if req.expires_days and req.expires_days > TOKEN_MAX_DAYS:
        # `(N || ' days')::interval` overflows for a huge N: that was a 500 from the database
        raise HTTPException(422, f"expires_days must be at most {TOKEN_MAX_DAYS} (or 0 for a token that never expires)",
                            headers={"X-Error-Code": "token.expiry_too_long"})
    token = "sbmcp_" + secrets.token_hex(24)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    prefix = token[:14]
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM mcp_tokens WHERE name=%s", (name,))
            if cur.fetchone():
                raise HTTPException(409, f"a token named '{name}' already exists — revoke it first")
            try:
                tid, created, expires_at = _insert_token(
                    cur, req, name, token_hash, prefix, scope, issuer, capture_only, caps, space_id, project_id)
            except HTTPException:
                raise
            except Exception as e:
                if getattr(e, "pgcode", None) == "23505":      # unique_violation: two requests, one name
                    raise HTTPException(409, f"a token named '{name}' already exists — revoke it first") from None
                raise
    finally:
        conn.close()
    extra = {"space_id": space_id} if space_id else {}
    if project_id:
        extra["project_id"] = project_id
    if caps is not None:
        extra["capabilities"] = sorted(caps)
    return {"id": tid, "name": name, "token": token, "token_prefix": prefix, **extra,
            "user_scope": scope, "created_at": created.isoformat(),
            "expires_at": expires_at.isoformat() if expires_at else None,
            "note": "store this token now — it will never be shown again"}


def _insert_token(cur, req, name, token_hash, prefix, scope, issuer, capture_only, caps, space_id, project_id):
    """The INSERT of create_mcp_token, whichever shape the token has: (id, created_at, expires_at)."""
    if capture_only:
        days = str(req.expires_days)       # validated above: 1..365, default 90, never forever
        cur.execute(_spaces_api.TOKEN_INSERT_CAPS_SQL,
                    (name, token_hash, prefix, scope, issuer, days, days, sorted(caps)))
    elif space_id and (project_id or caps is not None):
        # SPEC §65: the 0009 columns, only for a narrowed space token
        days = str(req.expires_days) if req.expires_days and req.expires_days > 0 else None
        cur.execute(_spaces_api.TOKEN_INSERT_BOUND_SQL,
                    (name, token_hash, prefix, scope, issuer, days, days, space_id,
                     project_id or None, sorted(caps) if caps is not None else None))
    elif space_id:
        # The column exists only with 0006: it is inside this branch, so
        # normal tokens stay written exactly as before.
        days = str(req.expires_days) if req.expires_days and req.expires_days > 0 else None
        cur.execute(_spaces_api.TOKEN_INSERT_SPACE_SQL,
                    (name, token_hash, prefix, scope, issuer, days, days, space_id))
    elif req.expires_days and req.expires_days > 0:
        cur.execute(
            "INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by, expires_at) "
            "VALUES (%s,%s,%s,%s,%s, now() + (%s || ' days')::interval) RETURNING id, created_at, expires_at",
            (name, token_hash, prefix, scope, issuer, str(req.expires_days)))
    else:
        cur.execute(
            "INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by) "
            "VALUES (%s,%s,%s,%s,%s) RETURNING id, created_at, expires_at",
            (name, token_hash, prefix, scope, issuer))
    return cur.fetchone()


def _space_token_scope(act, space_id: str, req: "TokenCreateRequest", project_id: str = "") -> str:
    """user_scope of a token bound to `space_id`: the space's readable scopes
    for the issuer's membership (rest_auth reads this string; the actor is
    re-derived from the membership at every request)."""
    if req.agent or req.agent_scope or (req.user_scope or "@me").strip().lower() not in ("@me", ""):
        raise HTTPException(422, "space_id cannot be combined with agent or user_scope",
                            headers={"X-Error-Code": "token.space_exclusive"})
    sp_ = _spaces_api.sp
    if not sp_.spaces_enabled(os.environ):
        raise HTTPException(404, "spaces are not enabled on this server",
                            headers={"X-Error-Code": "spaces.disabled"})
    try:
        active = sp_.resolve_active_space(registry(), person=act.user_id, requested=space_id,
                                          enabled=sp_.spaces_enabled(os.environ))
    except sp_.SpaceError as e:
        raise HTTPException(e.status, str(e), headers={"X-Error-Code": e.code})
    if active is None:
        raise HTTPException(422, "space_id must be a work space",
                            headers={"X-Error-Code": "token.space_personal"})
    if project_id:
        # SPEC §65: one project the issuer can read (a project-scoped member
        # may mint for one of their projects)
        try:
            active = sp_.resolve_active_space(registry(), person=act.user_id, requested=space_id,
                                              enabled=True, bound_project=project_id)
        except sp_.SpaceError:
            raise HTTPException(404, "project not found", headers={"X-Error-Code": "project.not_found"})
    elif active.context.project_filter is not None:
        raise HTTPException(422, "project-scoped members cannot mint space tokens yet",
                            headers={"X-Error-Code": "space.project_scoped"})
    if not active.readable:
        raise HTTPException(403, "nothing readable in this space for you",
                            headers={"X-Error-Code": "space.forbidden"})
    return "+".join(active.readable)

@router.get("/v1/mcp-tokens/")
def list_mcp_tokens(act = Depends(any_actor)):
    """The administrator sees all tokens; anyone else only those they
    issued. Tokens created before created_by was introduced have no
    issuer and remain visible only to the administrator."""
    _ensure_mcp_tokens_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cols = ("id, name, token_prefix, created_at, last_used_at, user_scope, "
                    "expires_at, created_by")
            where, args = ("", ()) if act.is_admin else ("WHERE created_by=%s ", (act.user_id,))
            try:
                cur.execute(f"SELECT {cols}, space_id, project_id, capabilities FROM mcp_tokens "
                            f"{where}ORDER BY created_at", args)
            except Exception:
                conn.rollback()     # schema without 0009
                try:
                    cur.execute(f"SELECT {cols}, space_id FROM mcp_tokens {where}ORDER BY created_at", args)
                except Exception:
                    conn.rollback()     # schema without 0006: no space column
                    cur.execute(f"SELECT {cols} FROM mcp_tokens {where}ORDER BY created_at", args)
            rows = cur.fetchall()
    finally:
        conn.close()
    return {"tokens": [
        {"id": r[0], "name": r[1], "token_prefix": r[2],
         "created_at": r[3].isoformat() if r[3] else None,
         "last_used_at": r[4].isoformat() if r[4] else None,
         "user_scope": r[5],
         "expires_at": r[6].isoformat() if r[6] else None,
         "created_by": r[7] or "",
         # additive, only for space tokens: the others keep their shape
         **({"space_id": r[8]} if len(r) > 8 and r[8] else {}),
         # SPEC §65, additive: only on narrowed space tokens
         **({"project_id": r[9]} if len(r) > 9 and r[9] else {}),
         **({"capabilities": sorted(r[10])} if len(r) > 10 and r[10] is not None else {})}
        for r in rows], "actor": _actor_dict(act)}

@router.get("/v1/mcp-tokens/owned/{user_id}")
def owned_mcp_tokens(user_id: str, act = Depends(any_actor)):
    """The tokens that belong to `user_id`: issued by them, or an
    `app-<user>-…` phone token scoped to them (issued for them by an
    administrator). Names and ids only, never hashes.

    For brain-assist (service token), which lets a person choose which of
    their phones may ask for / approve server actions and must check that
    the phone is really theirs. Also the person themselves and the admin."""
    uid = (user_id or "").strip().lower()
    if not (act.is_admin or act.via == "service-token" or act.is_self(uid)):
        raise HTTPException(403, "you can only list your own tokens",
                            headers={"X-Error-Code": "token.not_owner"})
    _ensure_mcp_tokens_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT id, name, user_scope, created_by, expires_at FROM mcp_tokens "
                        "WHERE (expires_at IS NULL OR expires_at > now()) AND (created_by=%s "
                        "OR (name LIKE %s AND split_part(user_scope, '+', 1)=%s)) ORDER BY created_at",
                        (uid, "app-" + uid.replace("%", "").replace("_", r"\_") + "-%", uid))
            rows = cur.fetchall()
    finally:
        conn.close()
    return {"user_id": uid, "tokens": [
        {"id": r[0], "name": r[1], "user_scope": r[2], "created_by": r[3] or "",
         "expires_at": r[4].isoformat() if r[4] else None} for r in rows]}

@router.delete("/v1/mcp-tokens/{token_id}")
def revoke_mcp_token(token_id: int, act = Depends(any_actor)):
    if not act.is_admin:
        _ensure_mcp_tokens_table()
        _c = get_pg_conn()
        try:
            with _c.cursor() as _cur:
                _cur.execute("SELECT created_by FROM mcp_tokens WHERE id=%s", (token_id,))
                _r = _cur.fetchone()
        finally:
            _c.close()
        if not _r or _r[0] != act.user_id:
            raise HTTPException(403, "you can only revoke tokens you created",
                                headers={"X-Error-Code": "token.not_owner"})
    _ensure_mcp_tokens_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM mcp_tokens WHERE id=%s RETURNING name", (token_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "token not found")
    return {"revoked": row[0]}

_HASH_RE = re.compile(r"[0-9a-f]{64}")
_verify_fail = rest_auth.FailureWindow(int(os.getenv("VERIFY_FAIL_LIMIT", "120") or 120))
_verify_neg: "dict" = rest_auth.OrderedDict()      # hash -> expiry of a recent denial (bounded, short)
_verify_gate = rest_auth.threading.BoundedSemaphore(rest_auth.MAX_DB_VERIFY)
_INVALID = {"valid": False, "name": None, "user_scope": None}


@router.post("/v1/mcp-tokens/verify")
def verify_mcp_token_http(req: TokenVerifyRequest, request: Request):
    """Public (the MCP verifiers call it before any auth exists), so it is hardened against floods:
    a malformed hash never reaches the database, a recent denial is answered from memory, concurrent
    lookups are capped, and a peer that keeps submitting unknown hashes gets 429."""
    h = (req.token_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(h):
        return dict(_INVALID)
    now = time.time()
    exp = _verify_neg.get(h)
    if exp and exp > now:
        return dict(_INVALID)
    peer = request.client.host if request.client else "?"
    if _verify_fail.tripped(peer, now):
        raise HTTPException(429, "too many invalid tokens", headers={"Retry-After": "30"})
    out = verify_mcp_token(TokenVerifyRequest(token_hash=h))
    if not out.get("valid"):
        rest_auth._bounded_put(_verify_neg, h, now + rest_auth.NEG_TTL, rest_auth.NEG_CACHE_MAX)
        _verify_fail.note(peer, now)
    return out


def verify_mcp_token(req: TokenVerifyRequest):
    """In-process verdict for a hash (also used by the actor resolver); at most MAX_DB_VERIFY lookups at once."""
    if not _verify_gate.acquire(timeout=2.0):
        raise HTTPException(503, "token verification busy", headers={"Retry-After": "1"})
    try:
        return _verify_query(req)
    finally:
        _verify_gate.release()


def _verify_query(req: TokenVerifyRequest):
    _ensure_mcp_tokens_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            try:
                cur.execute(_spaces_api.TOKEN_VERIFY_BOUND_SQL, (req.token_hash,))
            except Exception:
                conn.rollback()     # schema without 0009: no project/capabilities
                try:
                    cur.execute(_spaces_api.TOKEN_VERIFY_SQL, (req.token_hash,))
                except Exception:
                    conn.rollback()     # schema without 0006: no space column
                    cur.execute(_spaces_api.TOKEN_VERIFY_LEGACY_SQL, (req.token_hash,))
            row = cur.fetchone()
    finally:
        conn.close()
    scope = (row[1] or "").strip().lower() if row else ""
    if not row or not scope:
        # Empty scope = malformed data, not a grant: invalid.
        return {"valid": False, "name": None, "user_scope": None}
    space_id = (row[2] or "") if len(row) > 2 else ""
    if space_id:
        # Token bound to a space: scopes are decided by membership NOW
        # (whoever was removed from the space also loses their tokens).
        owner = ((row[3] if len(row) > 3 else "") or "").strip().lower()
        project_id = ((row[4] if len(row) > 4 else "") or "").strip()
        caps = list(row[5]) if len(row) > 5 and row[5] is not None else None
        sp_ = _spaces_api.sp
        try:
            active = sp_.resolve_active_space(registry(), person=owner, bound=space_id,
                                              enabled=sp_.spaces_enabled(os.environ),
                                              bound_project=project_id)
        except sp_.SpaceError:
            active = None
        if active is None or not active.readable:
            return {"valid": False, "name": None, "user_scope": None}
        if not _own.is_active(registry(), owner):      # the person who issued it is gone: so is the token
            return {"valid": False, "name": None, "user_scope": None}
        narrowed = {**({"project_id": project_id} if project_id else {}),
                    **({"capabilities": sorted(caps)} if caps is not None else {})}
        return {"valid": True, "name": row[0], "user_scope": scope, **narrowed,
                "space_id": space_id, "created_by": owner,
                "allowed_scopes": list(active.readable),
                "writable_scopes": [w for w in active.writable if w in active.readable],
                "primary": owner, "person": owner}
    # SPEC §810: an unbound token may carry `code.capture`; it is returned so the
    # actor resolver and the REST middleware can confine it.
    ub_caps = ({"capabilities": sorted(row[5])} if len(row) > 5 and row[5] is not None else {})
    if "code.capture" in (ub_caps.get("capabilities") or []):
        # a capture token is its own person and nothing else: no group, no agent scope, no reader grant
        one = [p.strip().lower() for p in scope.split("+") if p.strip()][:1]
        if scope == "all" or not one or one[0] not in known_users():      # an unknown or deactivated person: no token
            return {"valid": False, "name": None, "user_scope": None}
        return {"valid": True, "name": row[0], "user_scope": one[0], "allowed_scopes": one,
                "writable_scopes": one, "primary": one[0], "person": one[0], **ub_caps}
    if scope == "all":
        # the installation's service / owner credential (only an administrator mints one): its person is the
        # registry primary, which is what `primary` has always meant for it
        return {"valid": True, "name": row[0], "user_scope": scope,
                "allowed_scopes": ["all"], "primary": default_user(), **ub_caps}
    # A token speaks for the person in the first part of its scope (an agent scope acts as its owner). If that
    # person was deactivated after the token was issued the token is dead: expanding the OTHER parts would
    # still hand out the shared group (`bob+family` -> `family`).
    first = next((p.strip().lower() for p in scope.split("+") if p.strip()), "")
    person = _own.token_person(registry(), first)
    if not person:
        return {"valid": False, "name": None, "user_scope": None}
    # expand each scope part with: its shared groups (family…) AND the
    # active agents that share a group with it — agent membership in a
    # group IS the admin's grant to that group's members
    allowed, writable = [], []
    for part in scope.split("+"):
        for s in _token_scopes(part.strip().lower()):
            if s and s not in allowed:
                allowed.append(s)
        for s in _token_writable(part.strip().lower()):
            if s and s not in writable:
                writable.append(s)
    if not allowed:
        return {"valid": False, "name": None, "user_scope": None}
    # `primary` is who the token IS, never the installation owner: the MCP servers' owner gates and personal
    # tools read it (audit 2026-12, C1). `writable_scopes` leaves out the `reader` grants; brain_core.auth uses
    # it for Actor.write_scopes and the MCP servers for every mutating tool.
    return {"valid": True, "name": row[0], "user_scope": scope,
            "allowed_scopes": allowed, "primary": person, "person": person,
            "writable_scopes": [w for w in writable if w in allowed], **ub_caps}
