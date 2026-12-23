# SPDX-License-Identifier: MPL-2.0
"""«Read my Gmail», the server side (SPEC §824): who has it, and a short-lived access token for it.

The Gmail reading itself happens in brain-assist (`assist/gmail_api.py`, GET-only). Everything that is a
SECRET stays here: the refresh token is sealed in `brain_google_accounts`, renewed here (`needs_reauth` is
decided here, like the calendar's) and never leaves this process. brain-assist gets only

* the list of accounts that may be read (id + address, no token), and
* an access token of about an hour, per call, memory-only on both sides.

Routes are internal (service token; `/api/v1/internal/` is also blocked in nginx), like
`/v1/internal/connections/email`. A person's Gmail is reachable only through the account of THAT person.
"""
import logging
import time
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Response

from . import google_api as gapi
from . import google_store as gst
from .google_connect import _err, _ring
from .identity import _lc, known_users, require_service

log = logging.getLogger("brain_api.google")
router = APIRouter()


def mail_ok(acc: Dict[str, Any]) -> bool:
    """The feature is ON for this account and Google's grant for it holds the read-only Gmail scope."""
    sc = gst.feature_scopes(acc["id"]).get("gmail_readonly")
    return sc is not None and gapi.GMAIL_READ in sc.split()


@router.get("/v1/internal/google/mail/accounts")
def internal_mail_accounts(act=Depends(require_service)):
    """{users: {user_id: [{id, email, needs_reauth}]}}: no token, no sealed value."""
    out: Dict[str, list] = {}
    try:
        ring = _ring()
    except HTTPException:                       # no connector key: nobody can have linked Google, an empty answer
        return {"users": out}
    if not gapi.available():
        return {"users": out}
    known = known_users()
    for acc in gst.mail_accounts():
        if acc["user_id"] not in known or not mail_ok(acc):
            continue
        email = gst.open_secrets(acc, ring).get("email_secret", "")
        out.setdefault(acc["user_id"], []).append(
            {"id": acc["id"], "email": email, "needs_reauth": bool(acc["needs_reauth"])})
    return {"users": out}


@router.post("/v1/internal/google/mail/{user_id}/{account_id}/token")
async def internal_mail_token(user_id: str, account_id: str, response: Response, act=Depends(require_service)):
    """An access token for one account's Gmail. 403 when the person has not enabled (or has stopped) mail
    access, 409 `google.needs_reauth` when Google no longer accepts the grant (the account is flagged and the
    person is told once), 429 + Retry-After when Google asks to slow down."""
    uid = _lc(user_id)
    ring = _ring()
    acc = gst.account(uid, account_id) if uid in known_users() else None
    if not acc or not mail_ok(acc):
        raise _err(403, "google.mail_not_enabled", "mail access is not enabled for this account")
    if acc["needs_reauth"]:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    refresh = gst.open_secrets(acc, ring).get("refresh_token", "")
    if not refresh:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    try:
        # strict once the grant holds the full-mailbox scope: an unscoped fallback token would carry it
        kw = {"strict": True} if gapi.GMAIL_FULL in (acc["scopes"] or "").split() else {}
        tok = await gapi.access_token(acc["id"], refresh, gapi.GMAIL_READ, **kw)
    except gapi.NeedsReauth as e:
        gst.set_reauth(uid, acc["id"], e.reason)
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    except gapi.RateLimited as e:
        ex = _err(429, "google.rate_limited", "Google asked to slow down")
        ex.headers["Retry-After"] = str(int(e.retry_after))
        raise ex
    except gapi.GoogleError as e:
        raise _err(502 if e.status >= 500 or e.status < 400 else e.status, e.code, str(e))
    expires = gapi.access_expiry(acc["id"], gapi.GMAIL_READ)
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": tok, "expires_in": max(60, int(expires - time.time()))}
