# SPDX-License-Identifier: MPL-2.0
"""`/v1/people-ingest`: the person's settings and the list of candidates to confirm (an address that could be one of several
contacts, or a number without its country). Always the CALLER's own data; a service token, an agent token and a work space are
refused. Confirming only LINKS the address to the contact the person picked; the interactions are written by the next run."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .. import brain
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import prefs, rules, store

router = APIRouter(prefix="/v1/people-ingest")


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "people_ingest.person_only", "this is a person's own setting: it does not work on a service token")
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "people_ingest.space_not_allowed", "people ingest is for the personal space")
    from .. import spaces
    return spaces.person(p)


class PrefsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: Optional[StrictBool] = None
    sources: Optional[Dict[str, StrictBool]] = None
    window_days: Optional[int] = None
    summaries: Optional[StrictBool] = None        # its own opt-in: short text per day (needs the server's PEOPLE_INGEST_SUMMARIES)


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person_id: int = Field(ge=1)


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    uid = _person(p)
    return {**prefs.get(uid), "sources_available": list(rules.SOURCES), "window": {"min": prefs.WINDOW[0], "max": prefs.WINDOW[1]}}


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    return await prefs.put(_person(p), req.model_dump(exclude_unset=True))


async def _name(uid: str, pid: int) -> str:
    try:
        d = await brain.contact(uid, int(pid))
        return str((d.get("contact") or {}).get("complete_name") or "")[:120]
    except ApiError:
        return ""


@router.get("/candidates")
async def candidates(p: Principal = Depends(require_principal)):
    uid = _person(p)
    rows = store.pending(uid)
    for r in rows:
        r["suggested"] = [{"person_id": i, "name": await _name(uid, i)} for i in r["suggested"][:5]]
    return {"candidates": rows}


@router.post("/candidates/{cid}/confirm")
async def confirm(cid: str, req: ConfirmIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    row = store.get(uid, cid)
    if not row or row["state"] != "pending":
        raise ApiError(404, "people_ingest.not_found", "no such candidate")
    try:
        await brain.contact(uid, req.person_id)          # the contact must exist, and be the person's own
    except ApiError as e:
        if e.status_code in (403, 404):
            raise ApiError(404, "people_ingest.person_not_found", "no such contact") from None
        raise
    store.link(uid, cid, req.person_id)
    return {"id": cid, "state": "linked", "person_id": req.person_id}


@router.post("/candidates/{cid}/dismiss")
async def dismiss(cid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    row = store.get(uid, cid)
    if not row:
        raise ApiError(404, "people_ingest.not_found", "no such candidate")
    store.dismiss(uid, cid)
    return {"id": cid, "state": "dismissed"}
