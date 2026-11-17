"""«Connect Google»: the person's own Google accounts, and which calendars to mirror.

Routes (all `/v1/users/{user_id}/google...`, SELF ONLY, from the person's signed-in
dashboard session): an administrator, a service token, an MCP/agent token or the LAN
admin token cannot link, list or change somebody's Google accounts. The e-mail of an
account is therefore shown to its owner and to nobody else.

Nothing here returns a token, a code, a verifier or a sealed value.
"""
import logging
import os
import re
from typing import Any, Dict, List, Optional

from brain_core.auth.actor import VIA_OIDC
from brain_core.auth.deps import require_actor
from fastapi import APIRouter, Body, Depends, HTTPException, Query

from . import google_api as gapi
from . import google_store as gst
from .identity import _keyring, _lc, known_users
from brain_core import connector_crypto as _cc

log = logging.getLogger("mem0api.google")
router = APIRouter()

_NAME_BAD = re.compile(r"[\x00-\x1f\x7f<>\"\\/]")
MIRROR_PREFIX = "Google – "


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _person(user_id: str, act) -> str:
    """The caller must BE `user_id`, through their own dashboard session."""
    uid = _lc(user_id)
    if act.via != VIA_OIDC:
        raise _err(403, "google.web_only", "Google accounts are managed from your own dashboard session")
    if act.user_id != uid or uid not in known_users():
        raise _err(403, "google.self_only", "only the person themselves can manage their Google accounts")
    return uid


def _ring():
    """The connector key, REQUIRED: a Google refresh token is never stored in clear,
    whatever CONNECTOR_ENCRYPTION says."""
    try:
        ring = _keyring()
    except _cc.ConnectorCryptoError:
        ring = None
    if ring is None:
        raise _err(503, "google.key_required", "this install has no usable connector key: Google cannot be linked")
    return ring


def mirror_name(name: str, fallback: str) -> str:
    """The Nextcloud calendar's display name: always «Google – <name>»."""
    n = _NAME_BAD.sub("", (name or "").strip())
    if n.startswith(MIRROR_PREFIX.strip()):
        n = n[len(MIRROR_PREFIX.strip()):].lstrip(" -–—")
    n = (n or _NAME_BAD.sub("", fallback).strip() or "calendar")[:80]
    return MIRROR_PREFIX + n


def _view(uid: str, acc: Dict[str, Any], ring) -> Dict[str, Any]:
    sec = gst.open_secrets(acc, ring)
    cals = gst.calendars_of(uid, acc["id"])
    for c in cals:
        c["name"] = mirror_name(c["nc_name"], c["summary"])
    return {"id": acc["id"], "email": sec.get("email_secret", ""), "features": gst.features_of(acc["id"]),
            "scopes": acc["scopes"].split(), "needs_reauth": acc["needs_reauth"],
            "reauth_reason": acc["reauth_reason"], "calendars": cals}


@router.get("/v1/google/setup")
def google_setup(act=Depends(require_actor)):
    """Administrators: is Google configured on this install, and the exact redirect URI
    to register in Google Cloud. No secret, ever."""
    act.ensure_admin()
    from .tasks import _assist_internal_token
    return {**gapi.setup_state(), "notify_ready": bool(_assist_internal_token()),
            "sync_enabled": os.getenv("GOOGLE_SYNC", "1") != "0"}


@router.get("/v1/users/{user_id}/google")
def google_status(user_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    out: Dict[str, Any] = {"available": gapi.available(), "features": sorted(gapi.FEATURES),
                           "key_ready": True, "accounts": []}
    try:
        ring = _ring()
    except HTTPException:
        out["key_ready"] = False
        ring = None
    if ring is not None:
        out["accounts"] = [_view(uid, a, ring) for a in gst.accounts_of(uid)]
    return out


@router.post("/v1/users/{user_id}/google/connect")
def google_connect(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """Where to send the browser: Google's consent screen, with a single-use state bound
    to this person and a PKCE challenge. `account_id` asks for MORE access on an account
    already linked (incremental authorization)."""
    uid = _person(user_id, act)
    _ring()
    if not gapi.available():
        raise _err(409, "google.unavailable", "this install does not offer «Connect Google»")
    features = [str(f) for f in (body.get("features") or ["calendar_mirror"])]
    if not features or any(f not in gapi.FEATURES for f in features):
        raise _err(422, "google.bad_feature", "unknown feature")
    account_id, hint = str(body.get("account_id") or ""), ""
    if account_id:
        acc = gst.account(uid, account_id)
        if not acc:
            raise _err(404, "google.no_account", "no such Google account")
        hint = gst.open_secrets(acc, _ring()).get("email_secret", "")
    else:
        if len(gst.accounts_of(uid)) >= gst.MAX_ACCOUNTS_PER_PERSON:
            raise _err(422, "google.account_limit", f"at most {gst.MAX_ACCOUNTS_PER_PERSON} Google accounts per person")
    state, verifier, challenge = gapi.new_flow()
    if not gst.put_state(uid, state, verifier, ",".join(features), account_id):
        raise _err(429, "google.pending_limit", "too many sign-ins in progress: finish or wait a few minutes")
    return {"url": gapi.authorize_url(state, challenge, features, hint), "state": state}


@router.post("/v1/users/{user_id}/google/callback")
async def google_callback(user_id: str, body: Dict[str, Any] = Body(default={}), act=Depends(require_actor)):
    """Google sent the browser back with `code` and our `state` (or `error`)."""
    uid = _person(user_id, act)
    ring = _ring()
    state = str(body.get("state") or "")
    if not state.startswith(gapi.STATE_PREFIX) or len(state) > 200:
        raise _err(403, "google.bad_state", "this sign-in is not yours or has expired: start again")
    st = gst.take_state(uid, state)
    if st is None:
        raise _err(403, "google.bad_state", "this sign-in is not yours or has expired: start again")
    if body.get("error"):
        # consent denied (access_denied) or any provider error: nothing is stored
        raise _err(409, "google.denied", "Google access was not granted")
    code = str(body.get("code") or "")
    if not code or len(code) > 512 or not re.fullmatch(r"[A-Za-z0-9._~/\-]+", code):
        raise _err(422, "google.bad_code", "missing or malformed code")
    features = [f for f in st["features"].split(",") if f in gapi.FEATURES]
    try:
        tok = await gapi.exchange_code(code, st["verifier"])
    except gapi.GoogleError as e:
        raise _err(e.status if e.status < 600 else 502, e.code, str(e))
    # Scope downgrade: with granular consent the person may untick what we need.
    missing = gapi.missing_scopes(tok["scope"], features)
    if missing:
        await _drop_unused_grant(tok)
        raise _err(409, "google.scope_missing", "the access we need was not granted: tick every box and try again")
    existing = gst.account_by_sub(uid, tok["sub"])
    if st["account_id"] and (not existing or existing["id"] != st["account_id"]):
        # asked for more access on account A but signed in as B
        await _drop_unused_grant(tok)
        raise _err(409, "google.wrong_account", "you signed in with a different Google account")
    old_refresh = gst.open_secrets(existing, ring).get("refresh_token", "") if existing else ""
    refresh = tok["refresh_token"] or old_refresh          # re-consent may not return a new one
    if not refresh:
        await _drop_unused_grant(tok)
        raise _err(409, "google.no_refresh_token",
                   "Google did not give lasting access: remove this app in your Google account's third-party access and connect again")
    # A re-consent returns a NEW refresh token: the old one is simply replaced. It is never
    # revoked: Google's revoke ends the whole grant, which would kill the token just saved.
    acc_id = existing["id"] if existing else gst.new_account_id()
    scopes = " ".join(sorted(set(tok["scope"].split()) | set((existing or {}).get("scopes", "").split())))
    gst.upsert_account(uid, acc_id, tok["sub"],
                       gst.sealed_for(uid, acc_id, {"refresh_token": refresh, "email_secret": tok["email"]}, ring),
                       scopes, features)
    gapi.forget_access(acc_id)
    try:
        cals = await gapi.list_calendars(acc_id, refresh)
        gst.merge_calendars(uid, acc_id, cals)
    except gapi.GoogleError as e:
        log.warning("google: calendar list failed for a new account (%s)", e.code)
    log.info("google: %s linked an account (%s)", uid, acc_id)
    return _view(uid, gst.account(uid, acc_id), ring)


async def _drop_unused_grant(tok: Dict[str, Any]) -> None:
    """A sign-in we are refusing: end its grant at Google ONLY when nobody holds that Google
    account. Otherwise (a re-consent that unticked a box, a second person linking the same
    account) revoking would destroy a working connection."""
    if not gst.sub_in_use(tok["sub"]):
        await gapi.revoke(tok["refresh_token"] or tok["access_token"])


def _own_account(uid: str, account_id: str) -> Dict[str, Any]:
    acc = gst.account(uid, account_id)
    if not acc:
        raise _err(404, "google.no_account", "no such Google account")
    return acc


@router.post("/v1/users/{user_id}/google/accounts/{account_id}/calendars/refresh")
async def google_refresh_calendars(user_id: str, account_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    refresh = gst.open_secrets(acc, ring).get("refresh_token", "")
    if not refresh:
        raise _err(409, "google.needs_reauth", "reconnect this account")
    try:
        gst.merge_calendars(uid, acc["id"], await gapi.list_calendars(acc["id"], refresh))
    except gapi.NeedsReauth as e:
        gst.set_reauth(uid, acc["id"], e.reason)
        raise _err(409, "google.needs_reauth", "reconnect this account")
    except gapi.GoogleError as e:
        raise _err(502 if e.status >= 500 else e.status, e.code, str(e))
    return _view(uid, gst.account(uid, acc["id"]), ring)


@router.put("/v1/users/{user_id}/google/accounts/{account_id}/calendars")
def google_set_calendars(user_id: str, account_id: str, body: Dict[str, Any] = Body(default={}),
                         act=Depends(require_actor)):
    """{calendars: [{id, selected, name?}]}. The target is always a calendar the mirror
    CREATES (named «Google – <name>»): an existing Nextcloud calendar cannot be chosen."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    items = body.get("calendars")
    if not isinstance(items, list) or len(items) > 200:
        raise _err(422, "google.bad_body", "calendars: a list is expected")
    known = {c["id"] for c in gst.calendars_of(uid, acc["id"])}
    for it in items:
        cid = str((it or {}).get("id") or "")
        if cid not in known:
            raise _err(404, "google.no_calendar", "unknown calendar")
        name: Optional[str] = None
        if it.get("name") is not None:
            name = mirror_name(str(it["name"]), "")[len(MIRROR_PREFIX):]
        gst.select_calendar(uid, acc["id"], cid, bool(it.get("selected")), name)
    return _view(uid, gst.account(uid, acc["id"]), ring)


@router.post("/v1/users/{user_id}/google/accounts/{account_id}/sync")
def google_sync_now(user_id: str, account_id: str, act=Depends(require_actor)):
    uid = _person(user_id, act)
    acc = _own_account(uid, account_id)
    if acc["needs_reauth"]:
        raise _err(409, "google.needs_reauth", "reconnect this account first")
    return {"queued": gst.request_sync(uid, acc["id"])}


@router.delete("/v1/users/{user_id}/google/accounts/{account_id}")
async def google_disconnect(user_id: str, account_id: str,
                            mirrors: str = Query("keep", pattern="^(keep|remove)$"),
                            act=Depends(require_actor)):
    """Revoke the grant at Google (POST body) and delete the tokens. `mirrors=keep`
    leaves the Nextcloud calendars as ordinary calendars; `remove` deletes the ones the
    mirror created (never any other)."""
    uid = _person(user_id, act)
    ring = _ring()
    acc = _own_account(uid, account_id)
    refresh = gst.open_secrets(acc, ring).get("refresh_token", "")
    # The grant is shared by everybody who linked this same Google account: revoke only when
    # this is the last holder; otherwise just forget our copy (and say nothing about why).
    shared = gst.sub_in_use(acc["sub"], acc["id"])
    revoked = False if shared else (await gapi.revoke(refresh) if refresh else False)
    gapi.forget_access(acc["id"])
    gst.delete_account(uid, acc["id"], keep_mirrors=(mirrors == "keep"))
    log.info("google: %s unlinked an account (%s), revoked=%s", uid, acc["id"], revoked)
    return {"status": "deleted", "revoked": revoked, "mirrors": mirrors}
