# SPDX-License-Identifier: MPL-2.0
"""ERI Mail over Microsoft, the server side (roadmap M7): who has a Microsoft mailbox, and a short-lived access token for it.

IMAP and SMTP themselves run in brain-assist (XOAUTH2 against `outlook.office365.com` / `smtp.office365.com`, hosts pinned
there). Everything that is a SECRET stays here: the refresh token is sealed in `brain_microsoft_accounts`, renewed here
(`needs_reauth` is decided here) and never leaves this process. brain-assist gets only

* the list of accounts that may be read (id + address, no token), and
* an access token of about an hour per call, narrowed to ONE permission (`imap` or `send`), memory-only on both sides.

Routes are internal (service token; `/api/v1/internal/` is also blocked in nginx), like `google_mail.py`.
"""
import logging
import time
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException, Response

from . import microsoft_api as mapi
from . import microsoft_store as mst
from .microsoft_connect import _err, _ring
from .identity import _lc, known_users, require_service

log = logging.getLogger("brain_api.microsoft")
router = APIRouter()

USES = {"imap": ("mail_imap", mapi.IMAP_SCOPE), "send": ("mail_send", mapi.SMTP_SCOPE)}


def use_ok(acc: Dict[str, Any], use: str) -> bool:
    """Microsoft's grant for this account holds the permission `use` needs (reading is always required first)."""
    have = mapi.features_in(acc["scopes"])
    return "mail_imap" in have and USES[use][0] in have


@router.get("/v1/internal/microsoft/mail/accounts")
def internal_mail_accounts(act=Depends(require_service)):
    """{users: {user_id: [{id, email, needs_reauth, can}]}}: no token, no sealed value. Empty unless the feature is switched on."""
    out: Dict[str, list] = {}
    if not mapi.available():
        return {"users": out}
    try:
        ring = _ring()
    except HTTPException:                       # no connector key: nobody can have linked Microsoft, an empty answer
        return {"users": out}
    known = known_users()
    for acc in mst.mail_accounts():
        if acc["user_id"] not in known:
            continue
        email = mst.open_secrets(acc, ring).get("email_secret", "")
        out.setdefault(acc["user_id"], []).append(
            {"id": acc["id"], "email": email, "needs_reauth": bool(acc["needs_reauth"]),
             "can": [u for u in USES if u != "imap" and use_ok(acc, u)]})
    return {"users": out}


@router.post("/v1/internal/microsoft/mail/{user_id}/{account_id}/token")
async def internal_mail_token(user_id: str, account_id: str, response: Response, body: Dict[str, Any] = Body(default={}),
                              act=Depends(require_service)):
    """An access token for one account's mailbox: `{"use": "imap"}` (default) or `{"use": "send"}`, narrowed to that ONE
    permission. 403 when the install has the feature off or the person has not granted that permission, 409
    `microsoft.needs_reauth` when Microsoft no longer accepts the grant (the account is flagged), 429 + Retry-After when
    Microsoft asks to slow down."""
    uid = _lc(user_id)
    use = str((body or {}).get("use") or "imap")
    if use not in USES:
        raise _err(422, "microsoft.bad_use", "use: imap or send")
    if not mapi.available():
        raise _err(403, "microsoft.mail_not_enabled", "Microsoft mail is not enabled on this server")
    ring = _ring()
    acc = mst.account(uid, account_id) if uid in known_users() else None
    if not acc or not use_ok(acc, use):
        raise _err(403, "microsoft.mail_not_enabled", "this permission is not enabled for this account")
    if acc["needs_reauth"]:
        raise _err(409, "microsoft.needs_reauth", "reconnect this Microsoft account")
    secrets = mst.open_secrets(acc, ring)
    refresh = secrets.get("refresh_token", "")
    if not refresh:
        raise _err(409, "microsoft.needs_reauth", "reconnect this Microsoft account")
    scope = USES[use][1]
    try:
        tok, rotated = await mapi.access_token(acc["id"], refresh, scope)
    except mapi.NeedsReauth as e:
        mst.set_reauth(uid, acc["id"], e.reason)
        raise _err(409, "microsoft.needs_reauth", "reconnect this Microsoft account")
    except mapi.RateLimited as e:
        ex = _err(429, "microsoft.rate_limited", "Microsoft asked to slow down")
        ex.headers["Retry-After"] = str(int(e.retry_after))
        raise ex
    except mapi.MicrosoftError as e:
        raise _err(502 if e.status >= 500 or e.status < 400 else e.status, e.code, str(e))
    if rotated and rotated != refresh:
        # Microsoft slides the lifetime of a refresh token by handing out a new one: keep the newest
        secrets["refresh_token"] = rotated
        mst.update_secrets(uid, acc["id"], mst.sealed_for(uid, acc["id"], secrets, ring))
    expires = mapi.access_expiry(acc["id"], scope)
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": tok, "expires_in": max(60, int(expires - time.time())), "email": secrets.get("email_secret", "")}
