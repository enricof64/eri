# SPDX-License-Identifier: AGPL-3.0-only
"""`GET /v1/automations` — every recurring or proactive job of the person in ONE read-only list (SPEC §876).

Behind `AUTOMATIONS_LIST_ENABLED` (off by default: the routes answer 404 `automations.off`). The person is the
caller; there is no way to ask for someone else's list. Building the list is in `system.py`.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from ..auth import Principal, require_principal
from ..errors import ApiError

router = APIRouter(prefix="/v1/automations")


def guard(p: Principal) -> None:
    from . import system        # function-local: a module-level `from . import x` closes a cycle through the package
    if not system.enabled():
        raise ApiError(404, "automations.off", "the automations list is not enabled on this server")
    if p.unrestricted:
        raise ApiError(403, "automations.forbidden", "an 'all' token is not a person: use a personal token")


async def build(p: Principal, *, only_system: bool = False) -> Dict[str, Any]:
    """The catalogue of the caller; `only_system` keeps the host-cron and worker jobs."""
    from .. import authz, spaces        # function-local, like `system`: module-level they close an import cycle
    from . import system
    guard(p)
    sp = getattr(p, "space", None)
    out = system.catalogue(spaces.person(p), admin=await authz.is_admin(p) if sp is None else False,
                           space_id=getattr(sp, "id", None))
    if only_system:
        out["automations"] = [i for i in out["automations"] if i["kind"] == "system"]
        out["counts"] = {"system": len(out["automations"])}
    return out


@router.get("")
async def list_automations(p: Principal = Depends(require_principal)):
    return await build(p)
