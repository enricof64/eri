# SPDX-License-Identifier: MPL-2.0
"""The calendars a person can link for two-way sync (docs/dev/eri-pim-twoway-sync.md): their OWN CalDAV calendars, with the address
the link needs. Read only: it lists what the existing CalDAV connector already shows, and writes nothing.

* Only the person's own calendar. A scope that merely borrows another person's calendar gets an empty list: a two-way link never
  writes with somebody else's password (the same rule as the credentials route the sync runner uses).
* The answer carries `base_url` (the origin of the CalDAV server, which is what a link stores and what the runner checks against the
  connector's own origin) and, per calendar, `remote_ref` (its path), a name and whether the server lets the person write there.
* Behind the same flag as the rest of the pass-through (`PIM_API=on`): off, 404 `pim.api_off`.
"""
from typing import Any, Dict, List
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException

from . import calendar as _cal
from . import pim_routes
from .identity import require_service_user as norm_user

router = APIRouter()


@router.get("/v1/pim-sync/caldav/calendars")
def pim_sync_caldav_calendars(user_id: str = "") -> Dict[str, Any]:
    if not pim_routes.enabled():
        raise HTTPException(404, "pim.api_off")
    u = norm_user(user_id)
    if _cal._caldav_shared_borrowed(u):
        return {"base_url": "", "calendars": []}
    url, user, password = _cal._caldav_creds_for(u)
    if not (url and user and password):
        return {"base_url": "", "calendars": []}
    creds = (url, user, password)
    try:
        # own calendar only (a borrowing scope returned above): the allowlist filter is None, and passed all the same
        only = _cal._cal_only(u)
        cals = _cal._caldav_calendars(creds, only=only)
        access = _cal._caldav_access(creds, only=only)
    except Exception:  # the server did not answer: the same as no list, never a stack or a URL
        raise HTTPException(502, "caldav.unreachable") from None
    base = ""
    out: List[Dict[str, Any]] = []
    for c in cals:
        sp = urlsplit(str(c.url))
        if not (sp.scheme and sp.netloc):
            continue
        origin = f"{sp.scheme}://{sp.netloc}"
        base = base or origin
        if origin != base:
            continue
        writable, why = access.get(_cal._href_key(str(c.url)), (None, ""))
        out.append({"name": c.name, "remote_ref": sp.path, "writable": writable,
                    "read_only_reason": why})
    return {"base_url": base, "calendars": out}
