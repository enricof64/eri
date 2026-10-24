"""Endpoint di servizio dei canali (P9): stato di WhatsApp e messaggi presi
dal segretario. Solo per il proprietario (token il cui utente principale e'
`owner_user_id`, o un token con scope `all`)."""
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
async def secretary_messages(limit: int = Query(50, ge=1, le=500),
                             p: Principal = Depends(require_principal)):
    _owner_only(p)
    return {"messages": secretary_tools.list_messages(limit)}
