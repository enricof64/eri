# SPDX-License-Identifier: MPL-2.0
"""ERI-held second factor: enrolment, step-up, policy (docs/dev/auth-second-factor.md). Every switch defaults OFF.

Person routes   GET  /v1/auth/2fa                    status (never a secret)
                POST /v1/auth/2fa/enrol/start        pending secret + otpauth URI (shown once, no-store)
                POST /v1/auth/2fa/enrol/confirm      {code} -> confirmed + recovery codes (shown once)
                POST /v1/auth/2fa/verify             {code} -> step-up marker (valid ERI_2FA_STEPUP_S, default 300)
                POST /v1/auth/2fa/recovery/regenerate {code}
                POST /v1/auth/2fa/disable            {code}; refused while the policy requires the person to have it
Admin routes    GET/PUT /v1/admin/auth/2fa-policy    {mode: off|admins|all, grace_days, trusted_amr}; PUT needs step-up
                POST /v1/admin/auth/2fa/{user}/disable   lost device; audited
Service route   POST /v1/internal/2fa/gate           brain-assist asks before minting a device token at sign-in

Logs and audit hold ids and event names only: never a code, a secret, a recovery code or an otpauth URI.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from brain_core import connector_crypto as cc
from brain_core.auth import admin_gate
from brain_core.auth import second_factor as sf
from brain_core.auth.deps import require_actor, require_admin
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .audit import _ensure_audit_table
from .identity import registry, require_service
from .store import get_pg_conn

log = logging.getLogger("eri-brain-api.2fa")
router = APIRouter()

H_AMR = "x-forwarded-amr"
H_AUTH_TIME = "x-forwarded-auth-time"
POLICY_KEY = "auth_2fa"
PENDING_TTL_S = 900


def stepup_s() -> int:
    try:
        return max(30, min(3600, int(os.getenv("ERI_2FA_STEPUP_S") or 300)))
    except ValueError:
        return 300


def _now() -> float:
    return time.time()


# ── storage (swappable in tests) ─────────────────────────────────────────────

class PgStore:
    def get(self, uid: str) -> Dict[str, Any]:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT state FROM user_second_factor WHERE user_id=%s", (uid,))
                r = cur.fetchone()
        finally:
            conn.close()
        v = r[0] if r else {}
        return json.loads(v) if isinstance(v, str) else dict(v or {})

    def put(self, uid: str, state: Dict[str, Any]) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO user_second_factor(user_id,state) VALUES(%s,%s) ON CONFLICT(user_id) "
                            "DO UPDATE SET state=EXCLUDED.state, updated_at=now()", (uid, json.dumps(state)))
        finally:
            conn.close()

    def drop(self, uid: str) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("DELETE FROM user_second_factor WHERE user_id=%s", (uid,))
        finally:
            conn.close()

    def get_policy(self) -> Dict[str, Any]:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT value FROM brain_settings WHERE key=%s", (POLICY_KEY,))
                r = cur.fetchone()
        finally:
            conn.close()
        v = r[0] if r else {}
        return json.loads(v) if isinstance(v, str) else dict(v or {})

    def put_policy(self, p: Dict[str, Any]) -> None:
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_settings(key,value) VALUES(%s,%s) "
                            "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()",
                            (POLICY_KEY, json.dumps(p)))
        finally:
            conn.close()


_store: Any = PgStore()


def set_store(s) -> None:
    global _store
    _store = s


def _ring() -> Optional[cc.Keyring]:
    return cc.load_keyring()


def audit(actor: str, target: str, event: str, **detail) -> None:
    """Ids and event names only (the caller never passes a value)."""
    try:
        _ensure_audit_table()
        conn = get_pg_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("INSERT INTO brain_admin_audit(actor,via,target,action,detail) VALUES(%s,%s,%s,%s,%s)",
                            ((actor or "?").lower(), "2fa", (target or "").lower(), event, json.dumps(detail, default=str)))
        finally:
            conn.close()
    except Exception:
        log.warning("2fa audit write failed event=%s", event)


# ── policy ───────────────────────────────────────────────────────────────────

def policy() -> Dict[str, Any]:
    """{mode, grace_days, since, trusted_amr}. `ERI_2FA_ENFORCE=0` forces `off` (break-glass); `ERI_REQUIRE_2FA` pins the mode."""
    stored = {}
    try:
        stored = _store.get_policy() or {}
    except Exception:
        log.warning("2fa policy unreadable: treated as off")
    mode = (os.getenv("ERI_REQUIRE_2FA") or "").strip().lower() or str(stored.get("mode") or "off")
    if mode not in ("off", "admins", "all") or (os.getenv("ERI_2FA_ENFORCE") or "").strip() == "0":
        mode = "off"
    amr = stored.get("trusted_amr") or sorted(sf.DEFAULT_TRUSTED_AMR)
    return {"mode": mode, "grace_days": int(stored.get("grace_days", 7) or 0), "since": float(stored.get("since") or 0),
            "trusted_amr": [str(a) for a in amr]}


admin_gate.set_policy_provider(lambda: policy()["mode"])


def in_grace(p: Dict[str, Any], now: float) -> bool:
    return p["grace_days"] > 0 and p["since"] > 0 and now < p["since"] + p["grace_days"] * 86400


def auth_time_from_headers(headers) -> Optional[float]:
    """The person's last authentication time (epoch seconds) from `X-Forwarded-Auth-Time`, or None.

    The header is NOT believed by default: nginx forwards client headers it does not name, and an identity proxy only
    overwrites it when the claim exists, so a client could send a fresh time and pass every step-up. It is read only when the
    operator states that the edge sets it from the verified token and strips the client's own: ERI_TRUST_AUTH_TIME_HEADER=1."""
    if (os.getenv("ERI_TRUST_AUTH_TIME_HEADER") or "").strip().lower() not in ("1", "true", "yes", "on"):
        return None
    try:
        return float(str((headers or {}).get(H_AUTH_TIME) or "").strip())
    except ValueError:
        return None


def _amr_from_headers(headers) -> List[str]:
    raw = str((headers or {}).get(H_AMR) or "")
    return [x.strip().strip('"\'') for x in raw.replace("[", "").replace("]", "").split(",") if x.strip()]


def idp_strong(act, headers, p: Dict[str, Any], now: float) -> bool:
    """The proxy-forwarded amr counts only on a request the resolver took as the proxy's (a person through OIDC)."""
    if getattr(act, "via", "") != "oidc":
        return False
    claims: Dict[str, Any] = {"amr": _amr_from_headers(headers)}
    at = auth_time_from_headers(headers)
    if at is not None:
        claims["auth_time"] = at
    return sf.idp_factor(claims, now, p["trusted_amr"], max_age_s=stepup_s() * 6) == "strong"


def _stepup_fresh(st: Dict[str, Any], now: float) -> bool:
    t = float(st.get("last_verified_at") or 0)
    return 0 <= now - t <= stepup_s()


def requirement(uid: str, is_admin: bool, p: Optional[Dict[str, Any]] = None) -> bool:
    p = p or policy()
    return sf.policy_requires(p["mode"], is_admin)


def check_gate(act, headers, now: Optional[float] = None) -> Optional[Dict[str, str]]:
    """None when the person may go on, else {code, reason}. In the grace period it only warns (returns None)."""
    now = _now() if now is None else now
    p = policy()
    if p["mode"] == "off" or getattr(act, "via", "") != "oidc" or not requirement(act.user_id, act.is_admin, p):
        return None
    if idp_strong(act, headers, p, now):
        return None
    st = _store.get(act.user_id)
    if st.get("confirmed") and _stepup_fresh(st, now):
        return None
    if in_grace(p, now):
        log.warning("2fa required for user=%s: allowed in the grace period", act.user_id)
        return None
    return {"code": "2fa.code_required" if st.get("confirmed") else "2fa.enrol_required",
            "reason": "enrolled" if st.get("confirmed") else "not_enrolled"}


def raise_if_gated(act, request: Optional[Request]) -> None:
    hdrs = {k.lower(): v for k, v in (request.headers.items() if request else [])}
    g = check_gate(act, hdrs)
    if g:
        raise HTTPException(403, "a second factor is required: " + g["reason"].replace("_", " "),
                            headers={"X-Error-Code": g["code"]})


# ── person routes ────────────────────────────────────────────────────────────

class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)


def _nostore(body: Dict[str, Any], status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _person(act):
    if act.via not in ("oidc", "mcp-token", "admin-token") or not act.user_id:
        raise HTTPException(403, "a person is needed")
    return act.user_id


def _status(act, headers) -> Dict[str, Any]:
    p = policy()
    st = _store.get(act.user_id)
    now = _now()
    return {"enrolled": bool(st.get("confirmed")), "pending": bool(st.get("pending_sealed")),
            "recovery_left": len(st.get("recovery_hashes") or []), "policy": p["mode"],
            "required": requirement(act.user_id, act.is_admin, p), "in_grace": in_grace(p, now),
            "idp_strong": idp_strong(act, headers, p, now), "step_up_fresh": _stepup_fresh(st, now),
            "locked": sf.lock_state(st.get("failures") or [], now, float(st.get("locked_until") or 0))[0]}


@router.get("/v1/auth/2fa")
def status(request: Request, act=Depends(require_actor)):
    return _nostore(_status(act, {k.lower(): v for k, v in request.headers.items()}))


@router.post("/v1/auth/2fa/enrol/start")
def enrol_start(act=Depends(require_actor)):
    uid = _person(act)
    st = _store.get(uid)
    if st.get("confirmed"):
        raise HTTPException(409, "already enrolled: disable it first", headers={"X-Error-Code": "2fa.already_enrolled"})
    ring = _ring()
    if ring is None:
        raise HTTPException(503, "no connector key is configured: second-factor enrolment is unavailable",
                            headers={"X-Error-Code": "2fa.no_key"})
    secret = sf.new_secret()
    st.update(pending_sealed=sf.seal_secret(secret, uid, ring), pending_at=_now())
    _store.put(uid, st)
    audit(uid, uid, "2fa.enrol_started")
    return _nostore({"otpauth_uri": sf.otpauth_uri(secret, uid), "secret": sf.b32(secret), "expires_in": PENDING_TTL_S})


def _fail(reason: str, st: Dict[str, Any], uid: str) -> None:
    if reason == "locked":
        wait = max(1, int(float(st.get("locked_until") or 0) - _now()))
        raise HTTPException(429, "too many wrong codes: wait", headers={"X-Error-Code": "2fa.locked", "Retry-After": str(wait)})
    if reason == "not_enrolled":
        raise HTTPException(409, "not enrolled", headers={"X-Error-Code": "2fa.not_enrolled"})
    raise HTTPException(403, "wrong code", headers={"X-Error-Code": "2fa.bad_code"})


def _verify_and_save(uid: str, code: str) -> Dict[str, Any]:
    st = _store.get(uid)
    ok, new, reason = sf.verify(st, code, _now(), _ring(), uid)
    if not ok:
        _store.put(uid, new)
        audit(uid, uid, "2fa.locked" if reason == "locked" else "2fa.code_bad")
        _fail(reason, new, uid)
    new["last_verified_at"] = _now()
    _store.put(uid, new)
    audit(uid, uid, "2fa.code_ok")
    return new


@router.post("/v1/auth/2fa/enrol/confirm")
def enrol_confirm(body: CodeIn, act=Depends(require_actor)):
    uid = _person(act)
    st = _store.get(uid)
    if not st.get("pending_sealed") or _now() - float(st.get("pending_at") or 0) > PENDING_TTL_S:
        raise HTTPException(409, "start the enrolment again", headers={"X-Error-Code": "2fa.no_pending"})
    locked, _ = sf.lock_state(st.get("failures") or [], _now(), float(st.get("locked_until") or 0))
    if locked:
        _fail("locked", st, uid)
    secret = sf.unseal_secret(st["pending_sealed"], uid, _ring())
    c = sf.check_totp(secret, body.code, _now(), int(st.get("last_counter", -1)))
    if c is None:
        st["failures"], st["locked_until"] = sf.register_failure(st.get("failures") or [], _now())
        _store.put(uid, st)
        audit(uid, uid, "2fa.code_bad")
        _fail("bad_code", st, uid)
    codes, hashes = sf.new_recovery_codes()
    st.update(confirmed=True, totp_secret_sealed=st.pop("pending_sealed"), last_counter=c, recovery_hashes=hashes,
              failures=[], locked_until=0.0, enrolled_at=_now(), last_verified_at=_now())
    st.pop("pending_at", None)
    _store.put(uid, st)
    audit(uid, uid, "2fa.enrol_confirmed")
    return _nostore({"enrolled": True, "recovery_codes": codes})


@router.post("/v1/auth/2fa/verify")
def verify(body: CodeIn, act=Depends(require_actor)):
    uid = _person(act)
    _verify_and_save(uid, body.code)
    audit(uid, uid, "2fa.step_up")
    return _nostore({"ok": True, "valid_for_s": stepup_s()})


@router.post("/v1/auth/2fa/recovery/regenerate")
def regenerate(body: CodeIn, act=Depends(require_actor)):
    uid = _person(act)
    st = _verify_and_save(uid, body.code)
    codes, hashes = sf.new_recovery_codes()
    st["recovery_hashes"] = hashes
    _store.put(uid, st)
    audit(uid, uid, "2fa.recovery_regenerated")
    return _nostore({"recovery_codes": codes})


@router.post("/v1/auth/2fa/disable")
def disable(body: CodeIn, act=Depends(require_actor)):
    uid = _person(act)
    if requirement(uid, act.is_admin) and not in_grace(policy(), _now()):
        raise HTTPException(409, "the policy requires a second factor for you", headers={"X-Error-Code": "2fa.required"})
    _verify_and_save(uid, body.code)
    _store.drop(uid)
    audit(uid, uid, "2fa.disabled")
    return _nostore({"enrolled": False})


# ── admin routes ─────────────────────────────────────────────────────────────

class PolicyIn(BaseModel):
    mode: str = Field(pattern="^(off|admins|all)$")
    grace_days: int = Field(default=7, ge=0, le=90)
    trusted_amr: Optional[List[str]] = Field(default=None, max_length=20)


@router.get("/v1/admin/auth/2fa-policy")
def get_policy(act=Depends(require_admin)):
    p = policy()
    p["pinned_by_env"] = bool((os.getenv("ERI_REQUIRE_2FA") or "").strip()) or (os.getenv("ERI_2FA_ENFORCE") or "").strip() == "0"
    return _nostore(p)


@router.put("/v1/admin/auth/2fa-policy")
def put_policy(body: PolicyIn, request: Request, act=Depends(require_admin)):
    cur = policy()
    new_on = body.mode != "off"
    if new_on:
        # safety rails: the acting administrator must already satisfy it (no self lock-out), and the key must exist
        if _ring() is None:
            raise HTTPException(409, "no connector key is configured", headers={"X-Error-Code": "2fa.no_key"})
        probe = {"mode": body.mode, **{k: cur[k] for k in ("grace_days", "since", "trusted_amr")}}
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        st = _store.get(act.user_id)
        ok = idp_strong(act, hdrs, probe, _now()) or (st.get("confirmed") and _stepup_fresh(st, _now()))
        if not ok:
            raise HTTPException(409, "enrol your own second factor and verify it first, so the policy cannot lock you out",
                                headers={"X-Error-Code": "2fa.admin_must_satisfy"})
    elif cur["mode"] != "off":
        # turning it off is itself sensitive: a recent strong proof, unless the break-glass env is the one acting
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        st = _store.get(act.user_id)
        if not (idp_strong(act, hdrs, cur, _now()) or (st.get("confirmed") and _stepup_fresh(st, _now()))):
            raise HTTPException(403, "a recent second-factor verification is needed", headers={"X-Error-Code": "2fa.code_required"})
    stored = _store.get_policy() or {}
    new = {"mode": body.mode, "grace_days": body.grace_days,
           "since": _now() if (new_on and (stored.get("mode") or "off") == "off") else float(stored.get("since") or 0),
           "trusted_amr": body.trusted_amr or stored.get("trusted_amr") or sorted(sf.DEFAULT_TRUSTED_AMR),
           "updated_by": act.user_id}
    _store.put_policy(new)
    audit(act.user_id, "instance", "2fa.policy_changed", old=cur["mode"], new=body.mode, grace_days=body.grace_days)
    return _nostore(policy())


@router.post("/v1/admin/auth/2fa/{user_id}/disable")
def admin_disable(user_id: str, request: Request, act=Depends(require_admin)):
    uid = (user_id or "").strip().lower()
    if uid not in (registry().get("users") or {}):
        raise HTTPException(404, "unknown user")
    p = policy()
    if p["mode"] != "off":
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        st = _store.get(act.user_id)
        if not (idp_strong(act, hdrs, p, _now()) or (st.get("confirmed") and _stepup_fresh(st, _now()))):
            raise HTTPException(403, "a recent second-factor verification is needed", headers={"X-Error-Code": "2fa.code_required"})
    _store.drop(uid)
    audit(act.user_id, uid, "2fa.disabled", by="admin")
    return _nostore({"user_id": uid, "enrolled": False})


# ── service route (sign-in of apps and CLI) ──────────────────────────────────

class GateIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    idp_strong: bool = False
    code: Optional[str] = Field(default=None, max_length=32)


@router.post("/v1/internal/2fa/gate")
def gate(body: GateIn, act=Depends(require_service)):
    """brain-assist asks before minting a device token. {allowed, reason, enrolled}: it never answers with a secret."""
    uid = body.user_id.strip().lower()
    user = (registry().get("users") or {}).get(uid) or {}
    p = policy()
    now = _now()
    st = _store.get(uid)
    enrolled = bool(st.get("confirmed"))
    if p["mode"] == "off" or not sf.policy_requires(p["mode"], bool(user.get("is_admin"))):
        return {"allowed": True, "reason": "not_required", "enrolled": enrolled}
    if body.idp_strong:
        return {"allowed": True, "reason": "idp_factor", "enrolled": enrolled}
    if body.code and enrolled:
        ok, new, reason = sf.verify(st, body.code, now, _ring(), uid)
        _store.put(uid, new)
        audit(uid, uid, "2fa.code_ok" if ok else ("2fa.locked" if reason == "locked" else "2fa.code_bad"))
        if ok:
            return {"allowed": True, "reason": "code", "enrolled": True}
        return {"allowed": False, "reason": reason, "enrolled": True}
    if in_grace(p, now):
        return {"allowed": True, "reason": "grace", "enrolled": enrolled}
    return {"allowed": False, "reason": "code_required" if enrolled else "enrol_required", "enrolled": enrolled}
