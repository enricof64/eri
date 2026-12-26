# SPDX-License-Identifier: MPL-2.0
"""«Connect Microsoft» for ERI Mail: the person's own Outlook.com / Microsoft 365 accounts (roadmap M7).

Routes (all `/v1/users/{user_id}/microsoft...`, SELF ONLY, from the person's signed-in dashboard session): an
administrator, a service token, an MCP/agent token or the LAN admin token cannot link, list or change somebody's accounts.
Two ways in, one result: the browser flow (`connect` then `callback`, authorization code + PKCE) and the device code flow
(`device/start` then `device/poll`: the person types a short code at a Microsoft page, on any device).

Nothing here returns a token, a code, a device code, a verifier or a sealed value.
"""
import logging
import re
from typing import Any, Dict, List

from brain_core.auth.deps import require_actor
from fastapi import APIRouter, Body, Depends, HTTPException

from . import microsoft_api as mapi
from . import microsoft_store as mst
from .identity import _keyring, _lc, known_users
from brain_core import connector_crypto as _cc
from brain_core.auth.actor import VIA_OIDC

log = logging.getLogger("brain_api.microsoft")
router = APIRouter()


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _person(user_id: str, act) -> str:
    """The caller must BE `user_id`, through their own dashboard session."""
    uid = _lc(user_id)
    if act.via != VIA_OIDC:
        raise _err(403, "microsoft.web_only", "Microsoft accounts are managed from your own dashboard session")
    if act.user_id != uid or uid not in known_users():
        raise _err(403, "microsoft.self_only", "only the person themselves can manage their Microsoft accounts")
    return uid


def _ring():
    """The connector key, REQUIRED: a Microsoft refresh token is never stored in clear, whatever CONNECTOR_ENCRYPTION says."""
    try:
        ring = _keyring()
    except _cc.ConnectorCryptoError:
        ring = None
    if ring is None:
        raise _err(503, "microsoft.key_required", "this install has no usable connector key: Microsoft cannot be linked")
    return ring


def _fail(e: "mapi.MicrosoftError") -> HTTPException:
    return _err(e.status if e.status < 600 else 502, e.code, str(e))


def _view(acc: Dict[str, Any], ring) -> Dict[str, Any]:
    sec = mst.open_secrets(acc, ring)
    feats = mapi.features_in(acc["scopes"])
    return {"id": acc["id"], "email": sec.get("email_secret", ""), "features": feats, "can_send": "mail_send" in feats,
            "needs_reauth": acc["needs_reauth"], "reauth_reason": acc["reauth_reason"],
            "personal": acc["sub"].split(":", 1)[0].lower() == mapi.CONSUMERS_TENANT, "manage_url": mapi.manage_url(acc["sub"])}


def _asked(uid: str, body: Dict[str, Any]) -> "tuple[List[str], str, str]":
    """(features, account_id, login hint) of a connect / device start request, validated."""
    account_id = str(body.get("account_id") or "")
    asked = body.get("features")
    features = [str(f) for f in (asked or mapi.DEFAULT_FEATURES)]
    if not features or any(f not in mapi.FEATURES for f in features):
        raise _err(422, "microsoft.bad_feature", "unknown feature")
    hint = ""
    if account_id:
        acc = mst.account(uid, account_id)
        if not acc:
            raise _err(404, "microsoft.no_account", "no such Microsoft account")
        hint = mst.open_secrets(acc, _ring()).get("email_secret", "")
    else:
        if "mail_imap" not in features:
            raise _err(422, "microsoft.account_required", "sending is allowed on an account that already reads mail")
        if len(mst.accounts_of(uid)) >= mapi.MAX_ACCOUNTS_PER_PERSON:
            raise _err(422, "microsoft.account_limit", f"at most {mapi.MAX_ACCOUNTS_PER_PERSON} Microsoft accounts per person")
    return features, account_id, hint


@router.get("/v1/microsoft/setup")
def microsoft_setup(act=Depends(require_actor)):
    """Administrators: is Microsoft configured on this install, and the exact redirect URI to register in Azure. No secret, ever."""
    act.ensure_admin()
    return mapi.setup_state()


@router.get("/v1/users/{user_id}/microsoft")
def microsoft_status(user_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    st = mapi.setup_state()
    out: Dict[str, Any] = {"enabled": st["enabled"], "available": st["available"], "device_available": st["device_available"],
                           "code_available": st["code_available"], "features": sorted(mapi.FEATURES), "key_ready": True, "accounts": []}
    try:
        ring = _ring()
    except HTTPException:
        out["key_ready"] = False
        ring = None
    if ring is not None:
        out["accounts"] = [_view(a, ring) for a in mst.accounts_of(uid)]
    return out


@router.post("/v1/users/{user_id}/microsoft/connect")
def microsoft_connect(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """Where to send the browser: Microsoft's consent screen, with a single-use state bound to this person and a PKCE challenge."""
    uid = _person(user_id, act)
    _ring()
    if not mapi.setup_state()["code_available"]:
        raise _err(409, "microsoft.unavailable", "this install does not offer «Connect Microsoft» in the browser (use the code sign-in)")
    features, account_id, hint = _asked(uid, body)
    try:
        state, verifier, challenge = mapi.new_flow()
        url = mapi.authorize_url(state, challenge, features, hint)
    except mapi.MicrosoftError as e:
        raise _fail(e)
    if not mst.put_state(uid, state, "code", verifier, ",".join(features), account_id):
        raise _err(429, "microsoft.pending_limit", "too many sign-ins in progress: finish or wait a few minutes")
    return {"url": url, "state": state}


async def _finish(uid: str, ring, st: Dict[str, Any], tok: Dict[str, Any]) -> Dict[str, Any]:
    """Store what Microsoft granted (browser or device flow alike) and return the account view."""
    asked = [f for f in st["features"].split(",") if f in mapi.FEATURES]
    required = [f for f in asked if f not in mapi.OPTIONAL_FEATURES]
    existing = mst.account_by_sub(uid, tok["sub"])
    if st["account_id"] and (not existing or existing["id"] != st["account_id"]):
        raise _err(409, "microsoft.wrong_account", "you signed in with a different Microsoft account")
    if mapi.missing_scopes(tok["scope"], required):
        raise _err(409, "microsoft.scope_missing", "the mail permission was not granted: tick it on Microsoft's screen and try again")
    got = [f for f in asked if not mapi.missing_scopes(tok["scope"], [f])]
    if asked and not got:
        raise _err(409, "microsoft.write_not_granted", "Microsoft did not give ERI the extra permission: try again and accept it")
    old = mst.open_secrets(existing, ring) if existing else {}
    refresh = tok["refresh_token"] or old.get("refresh_token", "")
    if not refresh:
        raise _err(409, "microsoft.no_refresh_token", "Microsoft did not give lasting access: connect again and accept every permission")
    acc_id = existing["id"] if existing else mst.new_account_id()
    scopes = " ".join(sorted(set(tok["scope"].split()) | set((existing or {}).get("scopes", "").split())))
    mst.upsert_account(uid, acc_id, tok["sub"], mst.sealed_for(uid, acc_id, {"refresh_token": refresh, "email_secret": tok["email"] or old.get("email_secret", "")}, ring), scopes)
    mapi.forget_access(acc_id)
    log.info("microsoft: %s linked an account (%s)", uid, acc_id)
    return _view(mst.account(uid, acc_id), ring)


@router.post("/v1/users/{user_id}/microsoft/callback")
async def microsoft_callback(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """Microsoft sent the browser back with `code` and our `state` (or `error` and `error_description`)."""
    uid = _person(user_id, act)
    ring = _ring()
    state = str(body.get("state") or "")
    if not state.startswith(mapi.STATE_PREFIX) or len(state) > 200:
        raise _err(403, "microsoft.bad_state", "this sign-in is not yours or has expired: start again")
    st = mst.take_state(uid, state)
    if st is None:
        raise _err(403, "microsoft.bad_state", "this sign-in is not yours or has expired: start again")
    if body.get("error"):
        # consent denied, or a work tenant that wants an administrator (AADSTS65001...): say it in words, store nothing
        raise _fail(mapi.explain({"error": str(body.get("error"))[:80], "error_description": str(body.get("error_description") or "")[:600]}))
    code = str(body.get("code") or "")
    if not code or len(code) > 4096 or not re.fullmatch(r"[A-Za-z0-9._~/\-]+", code):
        raise _err(422, "microsoft.bad_code", "missing or malformed code")
    try:
        tok = await mapi.exchange_code(code, st["verifier"])
    except mapi.MicrosoftError as e:
        raise _fail(e)
    return await _finish(uid, ring, st, tok)


@router.post("/v1/users/{user_id}/microsoft/device/start")
async def microsoft_device_start(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """Device code sign-in: `{flow, user_code, verification_uri, expires_in, interval}`. The device code stays on the server."""
    uid = _person(user_id, act)
    ring = _ring()
    if not mapi.setup_state()["device_available"]:
        raise _err(409, "microsoft.unavailable", "this install does not offer «Connect Microsoft»")
    features, account_id, _hint = _asked(uid, body)
    try:
        d = await mapi.device_start(features)
    except mapi.MicrosoftError as e:
        raise _fail(e)
    flow = mst.new_flow_id()
    ok = mst.put_state(uid, flow, "device", "", ",".join(features), account_id, mst.seal_flow(uid, flow, d["device_code"], ring),
                       d["interval"], d["expires_in"])
    if not ok:
        raise _err(429, "microsoft.pending_limit", "too many sign-ins in progress: finish or wait a few minutes")
    return {"flow": flow, "user_code": d["user_code"], "verification_uri": d["verification_uri"],
            "expires_in": d["expires_in"], "interval": d["interval"]}


@router.post("/v1/users/{user_id}/microsoft/device/poll")
async def microsoft_device_poll(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """`{status: "pending", interval}` until the person finished, then the account. A call that comes earlier than Microsoft's
    interval is answered `pending` without asking Microsoft (so a fast browser cannot make us look abusive)."""
    uid = _person(user_id, act)
    ring = _ring()
    flow = str(body.get("flow") or "")
    if not flow.startswith("mf1.") or len(flow) > 200:
        raise _err(403, "microsoft.bad_state", "this sign-in is not yours or has expired: start again")
    st = mst.get_flow(uid, flow)
    if st is None:
        raise _err(403, "microsoft.bad_state", "this sign-in is not yours or has expired: start again")
    if st["wait_s"] > 0:
        return {"status": "pending", "interval": st["interval_s"]}
    device_code = mst.open_flow(uid, flow, st["sealed"], ring)
    if not device_code:
        mst.end_flow(uid, flow)
        raise _err(403, "microsoft.bad_state", "this sign-in is not yours or has expired: start again")
    try:
        tok = await mapi.device_poll(device_code)
    except mapi.Pending as p:
        iv = st["interval_s"] + (5 if p.slow else 0)
        mst.schedule_poll(uid, flow, iv)
        return {"status": "pending", "interval": iv}
    except mapi.MicrosoftError as e:
        mst.end_flow(uid, flow)
        raise _fail(e)
    mst.end_flow(uid, flow)
    return {"status": "linked", "account": await _finish(uid, ring, st, tok)}


@router.delete("/v1/users/{user_id}/microsoft/accounts/{account_id}")
def microsoft_disconnect(user_id: str, account_id: str, act=Depends(require_actor)):
    """Forget the account: the sealed tokens are deleted and the cached access token dropped. Microsoft has no revoke call for a
    user's refresh token, so `revoked` is always false and `manage_url` is where the person removes ERI's access themselves."""
    uid = _person(user_id, act)
    _ring()
    acc = mst.account(uid, account_id)
    if not acc:
        raise _err(404, "microsoft.no_account", "no such Microsoft account")
    mapi.forget_access(acc["id"])
    mst.delete_account(uid, acc["id"])
    log.info("microsoft: %s unlinked an account (%s)", uid, acc["id"])
    return {"status": "deleted", "revoked": False, "manage_url": mapi.manage_url(acc["sub"])}
