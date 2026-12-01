# SPDX-License-Identifier: AGPL-3.0-only
"""Counts of the undo log (SPEC §235), owner only. A person's own counts: `undo_log.stats(person)`."""
from fastapi import APIRouter, Depends

from . import authz, undo_log
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/app/undo-log")


@router.get("/stats")
async def stats(days: int = 7, person: str = "", p: Principal = Depends(require_principal)):
    if authz.is_service(p) or not authz.is_owner(p, "OPS_OWNERS"):
        raise ApiError(403, "undo_log.forbidden", "only the owner can read the undo log")
    return undo_log.stats(person or None, min(max(days, 1), 365))
