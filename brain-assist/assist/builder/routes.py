# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/builder/*` (SPEC §814): what the Studio's Architect zone needs besides the chat socket.

Every route answers 404 unless the caller may use the builder (flag on, the owner, a web or desktop login): that is
also how a client feature-detects it, and how the phone apps get nothing at all.

* `GET  /status`           whether the Architect is available here, its agent (if installed), the vault state
* `GET/POST /secrets`      list (metadata only) / store a secret from the masked input: the value goes straight into
                           the encrypted vault and is never echoed, logged or sent to the model
* `PUT/DELETE /secrets/{name}`  rotate / delete
* `GET  /changes`         recent applied changes (the audit trail)
* `POST /undo`            take back the last applied change set
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import architect
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..mcp_client import crypto
from . import changeset, gate, vault

router = APIRouter(prefix="/v1/builder")


def _gate(p: Principal) -> Principal:
    if not architect.visible_to(p):
        raise ApiError(404, "builder.not_found", "not found")
    return p


class SecretIn(BaseModel):
    name: str = Field(..., max_length=48)
    value: str = Field(..., max_length=vault.MAX_VALUE, repr=False)
    label: str = Field("", max_length=80)


class RotateIn(BaseModel):
    value: str = Field(..., max_length=vault.MAX_VALUE, repr=False)
    label: Optional[str] = Field(None, max_length=80)


@router.get("/status")
async def status(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _gate(p)
    from ..agents import service as svc
    a = svc.store().by_source(p.user_id, architect.PRESET_KEY)
    return {"available": True, "profile": architect.PROFILE, "vault": crypto.available(),
            "agent": {"id": a["id"], "name": a["name"]} if a and not a.get("archived") else None,
            "limits": {"cards_per_conversation": architect.max_writes(),
                       "changes_per_hour": changeset.max_per_hour()}}


@router.get("/secrets")
async def list_secrets(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _gate(p)
    return {"secrets": vault.listing(p.user_id), "vault": crypto.available()}


@router.post("/secrets", status_code=201)
async def add_secret(req: SecretIn, p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _gate(p)
    return vault.put(p.user_id, req.name, req.value, req.label, source="ui")


@router.put("/secrets/{name}")
async def rotate_secret(name: str, req: RotateIn, p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _gate(p)
    if vault.get(p.user_id, name) is None:
        raise ApiError(404, "builder.secret_missing", "no such secret")
    return vault.put(p.user_id, name, req.value, req.label or "", source="ui", replace=True)


@router.delete("/secrets/{name}")
async def delete_secret(name: str, p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _gate(p)
    if not vault.delete(p.user_id, name):
        raise ApiError(404, "builder.secret_missing", "no such secret")
    return {"deleted": name}


@router.get("/changes")
async def changes(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _gate(p)
    return {"changes": changeset.recent(p.user_id)}


@router.post("/undo")
async def undo(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _gate(p)
    return await changeset.undo_last(p.user_id, p)
