# SPDX-License-Identifier: MPL-2.0
"""«Share with a link» for an artifact (REST). The work is `share_sources.materialize_and_share` with the `artifact` adapter.

    GET    /v1/artifact-share/config                    what to show: enabled (or why not), limits, the Files folder
    GET    /v1/artifacts/{aid}/share-links              the caller's live links for this artifact
    POST   /v1/artifacts/{aid}/share-links              save the version into the caller's Files and make the link
    DELETE /v1/artifacts/{aid}/share-links/{id}         revoke one

All of it as the person (their own Files session, never a service credential). The password is in the POST answer once, never stored."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import share_adapters, share_producers, share_sources  # noqa: F401  (the adapters register themselves)
from .artifacts import routes as artifact_routes
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter()


class CreateIn(BaseModel):
    version: Optional[int] = Field(None, ge=1)
    days: Optional[int] = Field(None, ge=1, le=90)
    password: Optional[str] = Field(None, max_length=200)      # omitted = generated and returned once
    max_downloads: int = Field(0, ge=0, le=100_000)


async def _own(aid: str, p: Principal) -> Dict[str, Any]:
    why = share_sources.gate(p)
    if why:
        raise ApiError(403 if why == "not_allowed" else 409, "share." + why, "Public links are not available for this profile or server.")
    return await artifact_routes.visible(aid, p)


@router.get("/v1/artifact-share/config")
async def share_config(p: Principal = Depends(require_principal)):
    return await share_sources.config(p)


@router.get("/v1/artifacts/{aid}/share-links")
async def list_links(aid: str, p: Principal = Depends(require_principal)):
    art = await _own(aid, p)
    return {"links": await share_sources.links_for(p, "artifact", art["id"])}


@router.post("/v1/artifacts/{aid}/share-links", status_code=201)
async def create_link(aid: str, body: CreateIn, p: Principal = Depends(require_principal)):
    art = await _own(aid, p)
    return await share_sources.materialize_and_share(p, "artifact", art["id"], days=body.days, password=body.password or None,
                                                     max_downloads=body.max_downloads, options={"version": body.version})


@router.delete("/v1/artifacts/{aid}/share-links/{share_id}")
async def revoke_link(aid: str, share_id: str, p: Principal = Depends(require_principal)):
    art = await _own(aid, p)
    await share_sources.revoke_for(p, "artifact", art["id"], share_id)
    return {"ok": True}
