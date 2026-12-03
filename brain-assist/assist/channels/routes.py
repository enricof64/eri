# SPDX-License-Identifier: AGPL-3.0-only
"""Channel service endpoints (P9): WhatsApp status and messages taken
by the secretary. For the owner only (token whose primary user is
`owner_user_id`, or a token with scope `all`)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import identity, secretary_tools

router = APIRouter(prefix="/v1/channels")


def _owner_only(p: Principal) -> None:
    from .. import authz
    if not (authz.is_service(p) or p.user_id == identity.config().owner_user_id):
        raise ApiError(403, "scope.denied", "owner only")


@router.get("/whatsapp/health")
async def whatsapp_health(p: Principal = Depends(require_principal)):
    _owner_only(p)
    from . import whatsapp
    ch = whatsapp.CHANNEL
    if ch is None:
        return {"enabled": False}
    await ch.check_health()
    return ch.snapshot()


@router.get("/messages")
async def secretary_messages(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0, le=100000),
                             p: Principal = Depends(require_principal)):
    _owner_only(p)
    return {"messages": secretary_tools.list_messages(limit, offset)}
