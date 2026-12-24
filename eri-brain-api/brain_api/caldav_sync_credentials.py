# SPDX-License-Identifier: MPL-2.0
"""The CalDAV credentials of one person, for the calendar sync runner (docs/dev/eri-pim-twoway-sync.md).

No new secret store: the answer is what the existing connector holds (`caldav`, and the Nextcloud connection it reuses), resolved by
the same rule the ingest and `/v1/ask` use (`brain_core.connectors.caldav.creds_for`). The route is service-only (container to
container, like the Google token route): a person's session, an MCP token or the admin token cannot reach it. It answers `no-store`,
it never logs the values and it never puts them in an error.

* Only the person's OWN calendar. A scope that merely borrows the owner's calendar (the shared scope) gets 403
  `caldav.borrowed_calendar`: a two-way link must never write with somebody else's password.
* `account` is the connector: only `caldav` today (empty means the same). Anything else is 422.
"""
from typing import Any, Dict

from fastapi import APIRouter, Depends, Response

from . import calendar as _cal
from .google_connect import _err
from .identity import _lc, known_users, require_service

router = APIRouter()

CONNECTORS = ("caldav",)


@router.post("/v1/internal/caldav/{user_id}/{account_id}/credentials")
async def internal_caldav_credentials(user_id: str, account_id: str, response: Response, act=Depends(require_service)) -> Dict[str, Any]:
    uid = _lc(user_id)
    if account_id not in CONNECTORS:
        raise _err(422, "caldav.bad_account", "the account of a CalDAV link is the caldav connector")
    if uid not in known_users():
        raise _err(403, "caldav.not_enabled", "no calendar for this person")
    if _cal._caldav_shared_borrowed(uid):
        raise _err(403, "caldav.borrowed_calendar", "this scope reads another person's calendar and cannot write to it")
    url, user, password = _cal._caldav_creds_for(uid)
    if not (url and user and password):
        raise _err(403, "caldav.not_enabled", "no calendar is linked for this person")
    response.headers["Cache-Control"] = "no-store"
    return {"url": url, "user": user, "password": password}
