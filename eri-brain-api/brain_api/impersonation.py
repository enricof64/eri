# SPDX-License-Identifier: MPL-2.0
"""«Configura come <persona>»: the administrator's recorded session on a profile.

The explicit, server-side evolution of the old «Gestisci utenti» panel: nothing
is read or audited until an administrator starts a session; while it lasts the
dashboard works as that person (never as an administrator), a banner says so on
every page, every change is recorded, the person sees it in her activity log,
and the hard limits of brain_core.auth.impersonation apply. SPEC 321.
"""

import threading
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


# Sessions the administrator ended while the session store was DOWN: `/end` could clear her cookie but not close the
# row. token hash -> the administrator who ended it. In memory only (a restarted process falls back to the idle /
# hard-cap TTL of the row). A token in here is never accepted again by this process, and the row is closed (with its
# end audit row) as soon as the store answers: on the next `/end`, or the next time anybody presents any session.
_pending_end: dict = {}
_PENDING_MAX = 256
_RETRY_S = 10.0                     # how often a pending revocation is retried while the store is still down
_retry_lock = threading.Lock()
_retry_running = False


def _schedule_flush() -> None:
    """Retry `_flush_pending_end` in the background until nothing is pending, so the row is closed shortly after the
    store returns even if nobody presents a session to THIS process meanwhile (eri-rag-api verifies the same table)."""
    global _retry_running
    with _retry_lock:
        if _retry_running or not _pending_end:
            return
        _retry_running = True
    t = threading.Timer(_RETRY_S, _retry_tick)
    t.daemon = True
    t.start()


def _retry_tick() -> None:
    global _retry_running
    _flush_pending_end()
    with _retry_lock:
        _retry_running = False
    _schedule_flush()


def _flush_pending_end() -> None:
    """Close the rows of the sessions in `_pending_end`; whatever the store still refuses stays pending."""
    if not _pending_end:
        return
    import time
    conn = None
    try:
        conn = get_pg_conn()
        for h, admin in list(_pending_end.items()):
            with conn, conn.cursor() as cur:
                cur.execute("SELECT id, admin, target, last_seen, hard_expires_at, ended_at, started_at "
                            "FROM brain_impersonation WHERE token_hash=%s", (h,))
                row = cur.fetchone()
                if row and row[5] is None and (row[1] or "") == admin:
                    sid, _adm, target, _ls, _hard, _ended, started = row
                    now = time.time()
                    cur.execute("UPDATE brain_impersonation SET ended_at=%s, end_reason='exit' "
                                "WHERE id=%s AND ended_at IS NULL RETURNING started_at", (now, sid))
                    if cur.fetchone():
                        imp._audit_insert(cur, admin, target, "impersonation.end",
                                          {"session": sid, "reason": "exit", "seconds": int(now - started),
                                           "closed_after_store_outage": True})
            conn.commit()
            _pending_end.pop(h, None)        # closed, or no such live row: nothing left to revoke
    except Exception:
        pass                                  # the store is still down: try again at the next opportunity
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def verify(token: str, admin: str):
    """The resolver's verifier (also used by eri-rag-api through the same table)."""
    if imp.hash_token(token) in _pending_end:
        _flush_pending_end()
        return None                           # ended during an outage: dead, whatever the row still says
    _ensure()
    conn = get_pg_conn()
    try:
        out = imp.verify_session(conn, token, admin)
    finally:
        conn.close()
    if _pending_end:
        _flush_pending_end()
    return out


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
        # No live session was resolved. Either there never was one, or the session store was down and the resolver
        # kept the real administrator so she could get here: then the row is still open and the token must not come
        # back to life when the store does. Remember it, and close the row now if the store already answers.
        tok = (request.headers.get("x-brain-impersonation") or "").strip()
        if tok and act.via == "oidc" and act.is_admin:
            while len(_pending_end) >= _PENDING_MAX:
                _pending_end.pop(next(iter(_pending_end)), None)       # the oldest: never refuse to remember the newest
            _pending_end[imp.hash_token(tok)] = act.user_id
        _flush_pending_end()
        _schedule_flush()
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
