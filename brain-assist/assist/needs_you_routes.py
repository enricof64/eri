# SPDX-License-Identifier: AGPL-3.0-only
"""`GET /v1/app/needs-you` (SPEC §421): the caller's «Serve a te» card, same auth as `/v1/app/approvals`.
Off unless `NEEDS_YOU_ENABLED=1` (404 `needs_you.disabled`, so an old or switched-off server is told apart from an
empty card). Always the CALLER's own data (no `user_id` parameter); a service token is refused."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from . import needs_you
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/app/needs-you")


@router.get("")
async def get_needs_you(lang: Optional[str] = Query(None, pattern="^(en|it|fr)$"),
                        p: Principal = Depends(require_principal)):
    if not needs_you.enabled():
        raise ApiError(404, "needs_you.disabled", "«Needs you» is not enabled on this server")
    if p.unrestricted:
        raise ApiError(403, "needs_you.person_only", "«Needs you» works on a person's own token")
    v = await needs_you.view(p, lg=lang)
    await needs_you.maybe_push(p, v)
    return v
