# SPDX-License-Identifier: MPL-2.0
"""A short-lived access token for one account's Google Calendar, for the sync runner (docs/dev/eri-pim-twoway-sync.md).

Same shape as the mail and Drive routes: the refresh token stays sealed here and the runner only ever gets an access token of about an
hour, per call, in memory. `{"use": "read"}` (default) or `{"use": "write"}`:

* read: the calendar is linked (the read-only mirror feature, or the one that allows changes), and the token is asked for the
  read-only calendar scope where the grant holds it;
* write: only when the global write switch is on (`GOOGLE_WRITE`, the same kill switch the mirror's two-way mode uses), the person
  allowed changes from ERI (the feature is on) and Google granted the full calendar scope for it. Otherwise 403
  `google.write_not_released` / `google.write_not_granted`: there is no second, quieter way to a write token.

The route is service-only and never returns a sealed value. 409 `google.needs_reauth` when Google no longer accepts the grant (the
account is flagged and the person is told once), 429 + Retry-After when Google asks to slow down.
"""
import time
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, Response

from . import google_api as gapi
from . import google_store as gst
from .google_connect import _err, _ring
from .identity import _lc, known_users, require_service

router = APIRouter()


@router.post("/v1/internal/google/calendar/{user_id}/{account_id}/token")
async def internal_calendar_token(user_id: str, account_id: str, response: Response,
                                  body: Dict[str, Any] = Body(default={}), act=Depends(require_service)):
    from . import google_twoway as gtw
    use = str((body or {}).get("use") or "read")
    if use not in ("read", "write"):
        raise _err(422, "google.bad_use", "use: read or write")
    uid = _lc(user_id)
    ring = _ring()
    acc = gst.account(uid, account_id) if uid in known_users() else None
    feats = gst.feature_scopes(acc["id"]) if acc else {}
    if not acc or not (feats.get("calendar_mirror") is not None or feats.get("calendar_twoway") is not None):
        raise _err(403, "google.calendar_not_enabled", "calendar access is not enabled for this account")
    granted = set((acc["scopes"] or "").split())
    if use == "write":
        if not gtw.write_globally_enabled():
            raise _err(403, "google.write_not_released", "writing to Google is switched off on this server")
        if gapi.CAL_FULL not in set((feats.get("calendar_twoway") or "").split()) or gapi.CAL_FULL not in granted:
            raise _err(403, "google.write_not_granted", "the person has not allowed changes from ERI")
        scope = gapi.CAL_FULL
    else:
        scope = gapi.CAL_READ if gapi.CAL_READ in granted else gapi.CAL_FULL
    if acc["needs_reauth"]:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    refresh = gst.open_secrets(acc, ring).get("refresh_token", "")
    if not refresh:
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    try:
        # strict: never an unscoped fallback, so a read token cannot carry the write scope
        tok = await gapi.access_token(acc["id"], refresh, scope, strict=True)
    except gapi.NeedsReauth as e:
        gst.set_reauth(uid, acc["id"], e.reason)
        raise _err(409, "google.needs_reauth", "reconnect this Google account")
    except gapi.RateLimited as e:
        ex = _err(429, "google.rate_limited", "Google asked to slow down")
        ex.headers["Retry-After"] = str(int(e.retry_after))
        raise ex
    except gapi.GoogleError as e:
        raise _err(502 if e.status >= 500 or e.status < 400 else e.status, e.code, str(e))
    expires = gapi.access_expiry(acc["id"], scope)
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": tok, "expires_in": max(60, int(expires - time.time()))}
