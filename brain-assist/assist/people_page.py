# SPDX-License-Identifier: MPL-2.0
"""`/v1/app/people/...`: what the PERSON PAGE of the apps draws, forwarded to eri-brain-api for the caller's own address book.

The phone keeps the names and numbers (its own address book, synced by CardDAV). This page is for the extras the phone cannot
show: the summary, the family tree and its proposals, the timeline, the commitments, the heatmap, the photos together, the
«this is me» mark and the merge of two cards. eri-brain-api serves them on `/v1/people/{id}/card|summary|photos` and on the
`/v1/pim` pass-through (`PIM_API=on`); the apps only speak to brain-assist, so this module is the one door, with an allowlist:

* only the verbs and paths below; nothing is a free pass-through, and nothing here logs a request value;
* a person's own data: a service token, an agent and a work space are refused (`people_page.person_only`);
* the scope is the caller's (`ensure_own`, `ensure_write` for the writes), exactly like `/v1/app/contacts`;
* a part that the server has switched off answers 404 `people_page.unavailable`, and the page hides that part alone.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import brain
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/app/people")

_REL_TYPES = frozenset({
    "partner", "spouse", "parent", "child", "sibling", "grandparent", "grandchild", "uncle_aunt", "nibling", "cousin",
    "parent_in_law", "child_in_law", "sibling_in_law", "friend", "colleague", "neighbour", "acquaintance", "other"})


def _person(p: Principal) -> None:
    if p.unrestricted or getattr(p, "space", None) is not None:
        raise ApiError(403, "people_page.person_only", "the person page is for a person's own address book, in the personal space")


def _read(p: Principal, user_id: Optional[str]) -> str:
    _person(p)
    return p.ensure_own(user_id, shared=True)


def _write(p: Principal, user_id: Optional[str]) -> str:
    _person(p)
    uid = p.ensure_own(user_id, shared=True)
    return p.ensure_write(uid)


async def _fwd(method: str, path: str, uid: str, params: Optional[Dict[str, Any]] = None, body: Optional[Dict[str, Any]] = None,
               timeout: float = 15.0) -> Any:
    q = {"user_id": uid, **{k: v for k, v in (params or {}).items() if v not in (None, "")}}
    kw: Dict[str, Any] = {"params": q}
    if body is not None:
        kw["json"] = {**body, "user_id": uid}
    try:
        return await brain._req(method, brain._m(path), timeout=timeout, **kw)
    except ApiError as e:
        # 404 = a part that is off (or a person that is not in the store); 403 pim.space_not_allowed: the part hides, it does not complain
        if e.status_code == 404:
            raise ApiError(404, "people_page.unavailable", "this part is not available") from None
        if e.status_code in (409, 422):
            raise ApiError(e.status_code, "people_page.refused", e.message) from None
        raise


# ── the card and the summary ───────────────────────────────────────────────────

@router.get("/{pid}/card")
async def card(pid: int, user_id: Optional[str] = None, today: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("GET", f"/v1/people/{int(pid)}/card", _read(p, user_id), {"today": today})


@router.get("/{pid}/summary")
async def summary(pid: int, user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("GET", f"/v1/people/{int(pid)}/summary", _read(p, user_id))


class SummaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: Optional[str] = None
    text: Optional[str] = Field(None, max_length=4000)
    pinned: Optional[StrictBool] = None


@router.put("/{pid}/summary")
async def put_summary(pid: int, req: SummaryIn, p: Principal = Depends(require_principal)):
    """The person's own text (pinned) or `pinned: false` to give it back to the job. An empty text is a DELETE, never a PUT."""
    uid = _write(p, req.user_id)
    if req.text is None and req.pinned is None:
        raise ApiError(422, "people_page.invalid", "send a text or pinned")
    body = {k: v for k, v in (("text", req.text), ("pinned", req.pinned)) if v is not None}
    return await _fwd("PUT", f"/v1/people/{int(pid)}/summary", uid, body=body)


@router.delete("/{pid}/summary")
async def delete_summary(pid: int, user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("DELETE", f"/v1/people/{int(pid)}/summary", _write(p, user_id))


class RegenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: Optional[str] = None
    lang: str = Field("en", max_length=12)
    force: StrictBool = False


@router.post("/{pid}/summary/regenerate")
async def regenerate(pid: int, req: RegenIn, p: Principal = Depends(require_principal)):
    return await _fwd("POST", f"/v1/people/{int(pid)}/summary/regenerate", _write(p, req.user_id),
                      body={"lang": req.lang, "force": req.force}, timeout=90.0)


class UserIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: Optional[str] = None


# ── relations (the family tree) ────────────────────────────────────────────────

@router.get("/{pid}/tree")
async def tree(pid: int, user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("GET", f"/v1/pim/people/{int(pid)}/tree", _read(p, user_id))


@router.get("/{pid}/relation-suggestions")
async def relation_suggestions(pid: int, user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("GET", "/v1/pim/relations/suggestions", _read(p, user_id), {"person_id": int(pid)})


@router.get("/relations")
async def relations(scope: str = Query("all", pattern="^(all|mine|others)$"), user_id: Optional[str] = None,
                    p: Principal = Depends(require_principal)):
    """The stored relations with their ids (the tree has none): the page needs an id to confirm or remove a proposal."""
    return await _fwd("GET", "/v1/pim/relations", _read(p, user_id), {"scope": scope})


@router.post("/relations/propose")
async def propose_relations(req: UserIn, p: Principal = Depends(require_principal)):
    """What the accepted relations imply, written as PROPOSALS (never as the person's own relations): the person confirms or removes each."""
    return await _fwd("POST", "/v1/pim/relations/suggestions", _write(p, req.user_id), body={})


class RelationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: Optional[str] = None
    person_id: int = Field(ge=1)
    other_id: int = Field(ge=1)
    type: str
    side: Optional[str] = None


@router.post("/relations")
async def add_relation(req: RelationIn, p: Principal = Depends(require_principal)):
    uid = _write(p, req.user_id)
    if req.type not in _REL_TYPES or req.person_id == req.other_id or req.side not in (None, "maternal", "paternal"):
        raise ApiError(422, "people_page.invalid", "not a valid relation")
    body: Dict[str, Any] = {"person_id": req.person_id, "other_id": req.other_id, "type": req.type}
    if req.side:
        body["side"] = req.side
    return await _fwd("POST", "/v1/pim/relations", uid, body=body)


@router.post("/relations/{rid}/confirm")
async def confirm_relation(rid: int, req: UserIn, p: Principal = Depends(require_principal)):
    """A proposal becomes the person's own relation (a person's tap; the server refuses an agent)."""
    return await _fwd("PATCH", f"/v1/pim/relations/{int(rid)}", _write(p, req.user_id), body={})


@router.delete("/relations/{rid}")
async def remove_relation(rid: int, user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("DELETE", f"/v1/pim/relations/{int(rid)}", _write(p, user_id))


# ── interactions, heatmap, photos ──────────────────────────────────────────────

@router.get("/{pid}/interactions")
async def interactions(pid: int, user_id: Optional[str] = None, source: Optional[str] = None, kind: Optional[str] = None,
                       limit: int = Query(100, ge=1, le=200), p: Principal = Depends(require_principal)):
    return await _fwd("GET", f"/v1/pim/people/{int(pid)}/interactions", _read(p, user_id),
                      {"source": source, "kind": kind, "limit": limit})


class TextIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: Optional[str] = None
    description: str = Field("", max_length=300)


@router.patch("/interactions/{iid}")
async def edit_interaction(iid: int, req: TextIn, p: Principal = Depends(require_principal)):
    """The short text of one entry (an empty text clears it: the person's own words from then on)."""
    return await _fwd("PATCH", f"/v1/pim/interactions/{int(iid)}", _write(p, req.user_id), body={"description": req.description})


@router.get("/{pid}/heatmap")
async def heatmap(pid: int, year: int = Query(..., ge=1970, le=2200), kind: str = "", user_id: Optional[str] = None,
                  p: Principal = Depends(require_principal)):
    return await _fwd("GET", f"/v1/pim/people/{int(pid)}/heatmap", _read(p, user_id), {"year": year, "kind": kind})


@router.get("/{pid}/photos")
async def photos(pid: int, limit: int = Query(12, ge=1, le=60), user_id: Optional[str] = None,
                 p: Principal = Depends(require_principal)):
    return await _fwd("GET", f"/v1/people/{int(pid)}/photos", _read(p, user_id), {"limit": limit})


# ── commitments ────────────────────────────────────────────────────────────────

@router.get("/{pid}/commitments")
async def commitments(pid: int, user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("GET", f"/v1/pim/people/{int(pid)}/commitments", _read(p, user_id))


class CommitmentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: Optional[str] = None
    status: str = Field(pattern="^(open|done|dismissed)$")


@router.patch("/commitments/{cid}")
async def set_commitment(cid: int, req: CommitmentPatch, p: Principal = Depends(require_principal)):
    """Confirm (`open`), close (`done`) or dismiss a commitment: only a person's tap."""
    return await _fwd("PATCH", f"/v1/pim/commitments/{int(cid)}", _write(p, req.user_id), body={"status": req.status})


# ── «this is me» and the merge of two cards ────────────────────────────────────

@router.post("/{pid}/self")
async def set_self(pid: int, req: UserIn, p: Principal = Depends(require_principal)):
    return await _fwd("POST", f"/v1/pim/people/{int(pid)}/self", _write(p, req.user_id), body={})


@router.delete("/{pid}/self")
async def clear_self(pid: int, user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _fwd("DELETE", f"/v1/pim/people/{int(pid)}/self", _write(p, user_id))


class MergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: Optional[str] = None
    winner_id: int = Field(ge=1)
    loser_id: int = Field(ge=1)
    confirm: StrictBool = False


@router.post("/merge")
async def merge(req: MergeIn, p: Principal = Depends(require_principal)):
    """Two cards of one person become one. Without `confirm` it is a PREVIEW (`dry_run: true`): what would move, what would be dropped."""
    if req.winner_id == req.loser_id:
        raise ApiError(422, "people_page.invalid", "a card cannot be merged into itself")
    return await _fwd("POST", "/v1/pim/people/merge", _write(p, req.user_id),
                      body={"winner_id": req.winner_id, "loser_id": req.loser_id, "confirm": req.confirm}, timeout=30.0)
