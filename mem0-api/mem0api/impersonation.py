# SPDX-License-Identifier: AGPL-3.0-only
"""«Configura come <persona>»: the administrator's recorded session on a profile.

The explicit, server-side evolution of the old «Gestisci utenti» panel: nothing
is read or audited until an administrator starts a session; while it lasts the
dashboard works as that person (never as an administrator), a banner says so on
every page, every change is recorded, the person sees it in her activity log,
and the hard limits of brain_core.auth.impersonation apply. SPEC 321.
"""

from typing import Optional

from brain_core.auth import deps as auth_deps
from brain_core.auth import impersonation as imp
from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from .audit import _audit_raw
from .identity import _lc, registry
from .store import get_pg_conn

router = APIRouter()
_ready = False


def _ensure():
    global _ready
    if _ready:
        return
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(imp.DDL)
        conn.commit()
    finally:
        conn.close()
    _ready = True


def verify(token: str, admin: str):
    """The resolver's verifier (also used by eri-rag-api through the same table)."""
    _ensure()
    conn = get_pg_conn()
    try:
        return imp.verify_session(conn, token, admin)
    finally:
        conn.close()


def _hook(act, method: str, path: str, code: Optional[str]) -> None:
    """One audit row per mutation made inside a session, one per refusal. Reads
    of her settings are audited by services.py (`view`, once per 10 minutes)."""
    if code:
        _audit_raw(act.impersonator, act.user_id, "impersonation.denied",
                   {"session": act.imp_session, "method": method, "path": path, "code": code})
    elif imp.is_sensitive(method, path):
        _audit_raw(act.impersonator, act.user_id, "impersonation.action",
                   {"session": act.imp_session, "method": method, "path": path})


auth_deps.set_impersonation_hook(_hook)


class StartReq(BaseModel):
    user_id: str
    confirm: bool = False


def _cookie(resp: Response, token: str, max_age: int) -> None:
    resp.set_cookie(imp.COOKIE_NAME, token, max_age=max_age, path="/", httponly=True,
                    secure=True, samesite="strict")


@router.post("/v1/impersonation/start")
def start(req: StartReq, response: Response, request: Request, act=Depends(any_actor)):
    if act.impersonator:
        raise HTTPException(409, imp.refusal("impersonation.nested"),
                            headers={"X-Error-Code": "impersonation.nested"})
    # Only an administrator signed in through OIDC: never a token (service, MCP,
    # admin token), whose "person" is nobody in particular.
    if act.via != "oidc" or not act.is_admin:
        raise HTTPException(403, "administrator privileges required (signed-in session)")
    uid = _lc(req.user_id)
    reg = registry(force=True)
    d = (reg["users"].get(uid) or {})
    if not d or not d.get("active") or d.get("kind") != "human" or uid == act.user_id:
        raise HTTPException(422, "you can only enter as another active person",
                            headers={"X-Error-Code": "impersonation.bad_target"})
    if d.get("is_admin") and not req.confirm:
        raise HTTPException(409, "the person is an administrator: confirm to continue",
                            headers={"X-Error-Code": "impersonation.confirm_admin"})
    _ensure()
    import time
    now = time.time()
    token = imp.new_token()
    sid = imp.hash_token(token + str(now))[:24]
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            # one session per administrator: a new one closes the old
            cur.execute("SELECT id, target FROM brain_impersonation WHERE admin=%s AND ended_at IS NULL",
                        (act.user_id,))
            for old_id, old_target in cur.fetchall():
                cur.execute("UPDATE brain_impersonation SET ended_at=%s, end_reason='replaced' WHERE id=%s",
                            (now, old_id))
                imp._audit_insert(cur, act.user_id, old_target, "impersonation.end",
                                  {"session": old_id, "reason": "replaced"})
            cur.execute("INSERT INTO brain_impersonation(id,token_hash,admin,target,started_at,last_seen,hard_expires_at) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s)",
                        (sid, imp.hash_token(token), act.user_id, uid, now, now, now + imp.HARD_CAP_S))
            imp._audit_insert(cur, act.user_id, uid, "impersonation.start",
                              {"session": sid, "idle_s": imp.IDLE_TTL_S, "cap_s": imp.HARD_CAP_S,
                               "admin_target": bool(d.get("is_admin"))})
        conn.commit()
    finally:
        conn.close()
    _cookie(response, token, imp.HARD_CAP_S)
    return {"active": True, "session_id": sid, "target": uid, "display_name": d.get("display_name") or uid,
            "idle_ttl_s": imp.IDLE_TTL_S, "hard_expires_at": now + imp.HARD_CAP_S}


@router.get("/v1/impersonation/status")
def status(response: Response, request: Request, act=Depends(any_actor)):
    if act.impersonator:
        _ensure()
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT started_at, last_seen, hard_expires_at FROM brain_impersonation WHERE id=%s",
                            (act.imp_session,))
                row = cur.fetchone()
        finally:
            conn.close()
        d = registry()["users"].get(act.user_id) or {}
        return {"active": True, "session_id": act.imp_session, "target": act.user_id,
                "display_name": d.get("display_name") or act.user_id, "admin": act.impersonator,
                "idle_expires_at": (row[1] + imp.IDLE_TTL_S) if row else None,
                "hard_expires_at": row[2] if row else None}
    if request.headers.get("x-brain-impersonation"):
        response.delete_cookie(imp.COOKIE_NAME, path="/")     # stale cookie of an ended session
    return {"active": False}


@router.post("/v1/impersonation/end")
def end(response: Response, request: Request, act=Depends(any_actor)):
    response.delete_cookie(imp.COOKIE_NAME, path="/")
    if not act.impersonator:
        return {"active": False}
    import time
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("UPDATE brain_impersonation SET ended_at=%s, end_reason='exit' "
                        "WHERE id=%s AND ended_at IS NULL RETURNING started_at", (time.time(), act.imp_session))
            row = cur.fetchone()
            if row:
                imp._audit_insert(cur, act.impersonator, act.user_id, "impersonation.end",
                                  {"session": act.imp_session, "reason": "exit",
                                   "seconds": int(time.time() - row[0])})
        conn.commit()
    finally:
        conn.close()
    return {"active": False}
