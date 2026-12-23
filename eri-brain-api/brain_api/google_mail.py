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

from fastapi import APIRouter, Body, Depends, HTTPException, Response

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


# What a caller may ask for: the word brain-assist sends -> (feature, Google scope). `read` is the default and
# the only one that needs no operator release; every other word is a WRITE capability.
USES = {"read": ("gmail_readonly", gapi.GMAIL_READ), "modify": ("gmail_modify", gapi.GMAIL_MODIFY),
        "compose": ("gmail_compose", gapi.GMAIL_COMPOSE), "send": ("gmail_send", gapi.GMAIL_SEND)}


def use_ok(acc: Dict[str, Any], use: str) -> bool:
    """May this account's token be used for `use`? Reading: the read feature is on. Anything else needs ALL of: the
    read feature on, the write feature on for this account with its scope granted by Google, and the operator's
    release (`GMAIL_WRITE_FEATURES`). Without the release nothing here can mint a write-capable token."""
    feat, scope = USES[use]
    if not mail_ok(acc):
        return False
    if use == "read":
        return True
    sc = gst.feature_scopes(acc["id"]).get(feat)
    return sc is not None and scope in sc.split() and gapi.write_enabled(feat)


def mail_refresh(secrets: Dict[str, str], scope: str = "") -> "tuple[str, str]":
    """(refresh token, client profile) for a Gmail call that needs `scope`. A refresh token belongs to ONE client and a grant
    holds only the scopes asked on that client (`scope_mail` records what the mail client's grant holds). So: the mail client's
    token when its grant covers `scope`, else the default client's token (an account connected before the mail client existed,
    or a first mail-client consent for a subset such as `gmail.send` only: reading and IMAP keep working on the grant that has
    them until the person grants them again on the mail client). Only a mail grant and nothing else: it is used as it is."""
    if gapi.mail_client_configured():
        t = secrets.get("refresh_token_mail", "")
        if t and (not scope or scope in secrets.get("scope_mail", "").split() or not secrets.get("refresh_token")):
            return t, gapi.MAIL_PROFILE
    return secrets.get("refresh_token", ""), ""


def flag_reauth(uid: str, acc: Dict[str, Any], profile: str, reason: str) -> None:
    """A refused mail grant flags the account (the person is told once), EXCEPT when the account still has a working
    default-client grant: that one carries the calendar, and flagging the whole account would park its sync. The caller
    answers 409 either way; the mail tools show «reconnect Gmail»."""
    if profile == gapi.MAIL_PROFILE and "refresh_token" in (acc.get("secrets") or {}):
        return
    gst.set_reauth(uid, acc["id"], reason)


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
            {"id": acc["id"], "email": email, "needs_reauth": bool(acc["needs_reauth"]),
             # which write capabilities a token can be minted for RIGHT NOW (released + enabled + granted)
             "can": [u for u in USES if u != "read" and use_ok(acc, u)]})
    return {"users": out}


@router.post("/v1/internal/google/mail/{user_id}/{account_id}/token")
async def internal_mail_token(user_id: str, account_id: str, response: Response, body: Dict[str, Any] = Body(default={}),
                              act=Depends(require_service)):
    """An access token for one account's Gmail. `{"use": "read"}` (default) or a write capability (`modify`,
    `compose`, `send`): a write token is minted only when the operator released it, the person enabled it and
    Google granted it (403 `google.write_not_released` / `google.write_not_granted`), and it is narrowed to that ONE
    scope. 403 when the person has not enabled (or has stopped) mail access, 409 `google.needs_reauth` when Google
    no longer accepts the grant (the account is flagged and the person is told once), 429 + Retry-After when
    Google asks to slow down."""
    uid = _lc(user_id)
    ring = _ring()
    use = str((body or {}).get("use") or "read")
    if use not in USES:
        raise _err(422, "google.bad_use", "use: read, modify, compose or send")
    acc = gst.account(uid, account_id) if uid in known_users() else None
    if not acc or not mail_ok(acc):
        raise _err(403, "google.mail_not_enabled", "mail access is not enabled for this account")
    if use != "read" and not use_ok(acc, use):
        feat, scope = USES[use]
        if not gapi.write_enabled(feat):
            raise _err(403, "google.write_not_released", "this server has not released that Gmail permission")
        raise _err(403, "google.write_not_granted", "the person has not allowed that Gmail permission")
    scope = USES[use][1]
    if acc["needs_reauth"]:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    refresh, profile = mail_refresh(gst.open_secrets(acc, ring), USES[use][1])
    if not refresh:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    try:
        # strict (never an unscoped fallback) once the grant holds the full-mailbox scope: an unscoped token would carry it,
        # for the read AND the write tokens
        kw = {"strict": True} if gapi.GMAIL_FULL in (acc["scopes"] or "").split() else {}
        if profile:
            kw["profile"] = profile                  # only the mail client adds an argument: the default path is as it was
        tok = await gapi.access_token(acc["id"], refresh, scope, **kw)
    except gapi.NeedsReauth as e:
        flag_reauth(uid, acc, profile, e.reason)
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    except gapi.RateLimited as e:
        ex = _err(429, "google.rate_limited", "Google asked to slow down")
        ex.headers["Retry-After"] = str(int(e.retry_after))
        raise ex
    except gapi.GoogleError as e:
        raise _err(502 if e.status >= 500 or e.status < 400 else e.status, e.code, str(e))
    expires = gapi.access_expiry(acc["id"], scope, profile) if profile else gapi.access_expiry(acc["id"], scope)
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": tok, "expires_in": max(60, int(expires - time.time()))}
