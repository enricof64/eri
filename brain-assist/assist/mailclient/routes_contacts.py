# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/mail/senders/card` and `GET /v1/mail/contacts/suggest` (ERI Mail M9 slices 2-3). The person's own session only, rate
limited, off (404 `mail.contacts_disabled`) unless `MAIL_CONTACTS_ENABLED`. They read the person's address book and create nothing."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import contacts as K
from . import unified as U
from .routes_common import _guard, _person, _rate

router = APIRouter()


def _on() -> None:
    if not K.enabled():
        raise ApiError(404, "mail.contacts_disabled", "contacts in mail are not enabled on this server")


@router.get("/senders/card")
async def sender_card(address: str = Query(..., max_length=320), p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "contact_card", 120)
    addr = K.clean_address(address)
    if not addr:
        raise ApiError(400, "mail.bad_address", "not an address")
    pin = next((s.get("category") for s in await _guard(U.pinned_senders(uid)) if s.get("address") == addr), None)
    return await K.sender_card(uid, addr, pin)


@router.get("/contacts/suggest")
async def contacts_suggest(q: str = Query(..., max_length=120), p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "contact_suggest", 120)
    return {"contacts": await K.suggest(uid, q)}
