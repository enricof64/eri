# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/agents/activity` (see `activity.py`). Included BEFORE the agents router, like `/roster`; answers 404
while `AGENTS_ACTIVITY` is off."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import activity

router = APIRouter(prefix="/v1/agents")


@router.get("/activity")
async def get_activity(p: Principal = Depends(require_principal)):
    if not activity.enabled():
        raise ApiError(404, "agents.activity_off", "the agent activity view is not enabled on this server")
    return await activity.collect(p)
