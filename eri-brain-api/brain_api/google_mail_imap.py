# SPDX-License-Identifier: MPL-2.0
"""«Read my Gmail over IMAP», the server side: who may use it, and a short-lived FULL-mailbox access token for it.

Why this exists (owner decision of 2026-12-23): Gmail's IMAP accepts only OAuth (XOAUTH2) with the full-mailbox scope
`https://mail.google.com/`, and the owner prefers that to an app password (revocable, tokens of about an hour, no
long-lived secret in a form field) while the REST API is persistently rate limited. The scope is as broad as an app password
(read, send, permanently delete), so it is kept as separate as it can be:

* it belongs to its own feature `gmail_imap`, asked ALONE and only on an account that already reads mail
  (`google_connect`), never part of the five Gmail features, never re-asked by a plain reconnect;
* a token is minted only when ALL THREE gates hold: the operator released the feature (`GMAIL_IMAP_FEATURES`), the person
  enabled it for THIS account, and Google's grant holds the scope (`imap_ok`);
* the token is requested with exactly that scope and NO fallback to an unscoped token (`access_token(strict=True)`), is
  cached in memory under its own key, never logged, and never returned by any other route;
* ERI's only IMAP client (brain-assist `GmailImapAdapter`) is read-only; the person's write path stays on the REST API.

Route is internal (service token; `/api/v1/internal/` is also blocked in nginx), like `google_mail.py`.
"""
import logging
import time
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Response

from . import google_api as gapi
from . import google_store as gst
from .google_connect import _err, _ring
from .google_mail import mail_ok
from .identity import _lc, known_users, require_service

log = logging.getLogger("brain_api.google")
router = APIRouter()


def imap_ok(acc: Dict[str, Any]) -> bool:
    """The three gates plus the read feature: operator release, the person's feature for this account, Google's grant."""
    if not gapi.imap_enabled() or not mail_ok(acc):
        return False
    sc = gst.feature_scopes(acc["id"]).get("gmail_imap")
    return (sc is not None and gapi.GMAIL_FULL in sc.split() and gapi.GMAIL_FULL in (acc["scopes"] or "").split())


@router.get("/v1/internal/google/mail/imap-accounts")
def internal_imap_accounts(act=Depends(require_service)):
    """{users: {user_id: [account_id]}}: the accounts whose IMAP token may be minted now. No token, no address."""
    out: Dict[str, list] = {}
    if not gapi.imap_enabled() or not gapi.available():
        return {"users": out}
    try:
        _ring()
    except HTTPException:
        return {"users": out}
    known = known_users()
    for acc in gst.mail_accounts():
        if acc["user_id"] in known and imap_ok(acc) and not acc["needs_reauth"]:
            out.setdefault(acc["user_id"], []).append(acc["id"])
    return {"users": out}


@router.post("/v1/internal/google/mail/{user_id}/{account_id}/imap-token")
async def internal_imap_token(user_id: str, account_id: str, response: Response, act=Depends(require_service)):
    """A full-mailbox access token for IMAP (XOAUTH2). 403 `google.imap_not_enabled` unless the three gates hold, 409
    `google.needs_reauth` when Google no longer accepts the grant, 429 + Retry-After when Google asks to slow down."""
    uid = _lc(user_id)
    ring = _ring()
    acc = gst.account(uid, account_id) if uid in known_users() else None
    if not acc or not imap_ok(acc):
        raise _err(403, "google.imap_not_enabled", "IMAP access is not enabled for this account")
    if acc["needs_reauth"]:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    from .google_mail import flag_reauth, mail_refresh
    refresh, profile = mail_refresh(gst.open_secrets(acc, ring), gapi.GMAIL_FULL)
    if not refresh:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    try:
        tok = await gapi.access_token(acc["id"], refresh, gapi.GMAIL_FULL, strict=True, **({"profile": profile} if profile else {}))
    except gapi.NeedsReauth as e:
        flag_reauth(uid, acc, profile, e.reason)
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    except gapi.RateLimited as e:
        ex = _err(429, "google.rate_limited", "Google asked to slow down")
        ex.headers["Retry-After"] = str(int(e.retry_after))
        raise ex
    except gapi.GoogleError as e:
        raise _err(502 if e.status >= 500 or e.status < 400 else e.status, e.code, str(e))
    expires = gapi.access_expiry(acc["id"], gapi.GMAIL_FULL, profile)
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": tok, "expires_in": max(60, int(expires - time.time()))}
