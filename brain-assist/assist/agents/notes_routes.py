# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/agents/{id}/notes`: the owner views, edits and undoes an agent's scratchpad notes (SPEC §422).

Edit rights are the agent's (`svc.editable`: its owner or a member of the shared account, in a work space a
manager or the member who made it): a note is private working text, so viewing needs the same right as changing.
A service (unrestricted) token is refused: these routes are for a person. 404 while `AGENT_NOTES_ENABLED` is off.
The agent itself never comes through here: its only writer is the `agent_notes_rewrite` tool.
"""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..history import service as history
from . import notes as N
from . import service as svc

router = APIRouter(prefix="/v1/agents")


class NotesIn(BaseModel):
    lines: List[str] = Field(default_factory=list, max_length=400)
    expected_version: int = Field(ge=0)


class UndoIn(BaseModel):
    expected_version: int = Field(default=-1)


async def _agent(aid: str, p: Principal) -> Dict[str, Any]:
    if not N.enabled():
        raise ApiError(404, "agents.notes_off", "agent notes are not enabled on this server")
    if p.unrestricted:
        raise ApiError(403, "agents.notes_person_only", "agent notes are read and edited by a person, not a service")
    acc = await history.access(p)
    return svc.editable(aid, acc)


@router.get("/{aid}/notes")
async def get_notes(aid: str, p: Principal = Depends(require_principal)):
    return await N.view(await _agent(aid, p))


@router.put("/{aid}/notes")
async def put_notes(aid: str, req: NotesIn, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    r = await N.rewrite(a, req.lines, req.expected_version, actor="owner", run="owner:" + p.user_id)
    return r


@router.post("/{aid}/notes/undo")
async def undo_notes(aid: str, req: UndoIn, p: Principal = Depends(require_principal)):
    a = await _agent(aid, p)
    ver = req.expected_version
    if ver < 0:
        ver = (await N.view(a))["version"]
    return await N.undo(a, ver, run="owner:" + p.user_id)
