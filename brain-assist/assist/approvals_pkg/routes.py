# SPDX-License-Identifier: MPL-2.0
"""The HTTP API of the approvals: decisions, batch decisions, the card image and the per-conversation list."""
from __future__ import annotations

import hmac
import os
import time
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from ..auth import Principal, require_principal
from ..errors import ApiError
from .rules import log


# ── API dell'app ────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app/approvals")


class DecisionIn(BaseModel):
    decision: Literal["approve", "deny"]
    nonce: str = Field(min_length=1, max_length=64)
    # SPEC §157.3: approve AND allow the same kind of step for the rest of the
    # session (only when the card offers it: `remember`)
    remember: bool = False


def _guard(p: Principal) -> None:
    if not _ap.available():
        raise ApiError(503, "approvals.not_configured", "approvals are not configured on this server")
    p = _ap._as_person(p)  # type: ignore[assignment]
    if not (_ap.can_approve(p) or _ap.web_approver(p) or (_ap.EXECUTORS and _ap.is_approver_token(p))):
        raise ApiError(403, "approvals.forbidden", "this token cannot see server approvals")


@router.get("")
async def list_approvals(status: Optional[str] = Query(None), limit: int = Query(20, ge=1, le=100),
                         all_spaces: bool = False, p: Principal = Depends(require_principal)):
    _guard(p)
    if status is not None and status not in _ap.STATUSES:
        raise ApiError(422, "approvals.status", f"unknown status (use {', '.join(_ap.STATUSES)})")
    _ap.expire_old()
    w, a = _ap._mine_sql(p, all_spaces)
    if status:
        rows = _ap._rows(f"SELECT * FROM approvals WHERE {w} AND status=? ORDER BY created DESC LIMIT ?",
                     (*a, status, limit))
    else:
        rows = _ap._rows(f"SELECT * FROM approvals WHERE {w} ORDER BY created DESC LIMIT ?", (*a, limit))
    return {"results": [_public_row(r, p) for r in rows]}


def _public_row(r: Dict[str, Any], p: Optional[Principal] = None) -> Dict[str, Any]:
    out = _ap.public(r, with_nonce=True)
    if _ap.phone_only_kind(r.get("kind")) and not _ap.phone_approver(_ap._as_person(p)):
        out.pop("nonce", None)              # ERI Finance: the web login never holds the nonce
        out.pop("fingerprint", None)
        if r["status"] == "pending":
            out["approve_on_phone"] = True
    out.update(_ap._extras(r, _ap._meta(r)))
    if r.get("space_id"):              # SPEC §54.5 (personal rows: shape unchanged)
        out["space_id"] = r["space_id"]
    return out



# ── batch decision (SPEC «batch approvals») ─────────────────────────────────

class BatchItemIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    nonce: str = Field(min_length=1, max_length=64)
    decision: Literal["approve", "deny"]
    # echo of the card's `fingerprint`: required to approve (what the person saw is what runs)
    fingerprint: str = Field(default="", max_length=32)
    # explicit yes for an item flagged `risk: higher` (it is never approved by «select all»)
    confirm_higher: bool = False


class BatchIn(BaseModel):
    group_id: str = Field(min_length=1, max_length=64)
    # client-generated id of THIS decision: a retry with the same id never executes twice
    batch_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    items: List[BatchItemIn] = Field(min_length=1)


_BATCH_CALLS: Dict[str, List[float]] = {}
_ERR_RESULT = {"approvals.expired": "expired", "approvals.decided": "already_decided"}


def _batch_rate(who: str, now: float) -> None:
    from .. import approval_batch as ab
    calls = [t for t in _BATCH_CALLS.get(who, []) if t > now - 60.0]
    if len(calls) >= ab.BATCH_CALLS_PER_MIN:
        _BATCH_CALLS[who] = calls
        raise ApiError(429, "approvals.batch_rate", "too many batch decisions: wait a minute")
    calls.append(now)
    _BATCH_CALLS[who] = calls


def _audit(batch_id: str, group_id: str, aid: str, p: Principal, decision: str, result: str,
           code: str, row: Optional[Dict[str, Any]]) -> None:
    _ap._write("INSERT INTO approval_audit (ts, batch_id, group_id, approval_id, person, token_name, decision,"
           " result, code, kind, class) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
           (time.time(), batch_id, group_id, aid, p.user_id, p.token_name, decision, result, code or None,
            (row or {}).get("kind"), ((row or {}).get("arg") or "")[:120] if row else None))


async def decide_batch(p: Principal, req: BatchIn) -> Dict[str, Any]:
    """Decide the items of ONE group in one call. Every item is verified and applied on
    its own (`decide`: owner, nonce, expiry, atomic pending->decided); the result says what
    happened to each, never a single yes/no for the batch."""
    from .. import approval_batch as ab
    _guard(p)
    if len(req.items) > ab.BATCH_MAX:
        raise ApiError(422, "approvals.batch_too_big", f"at most {ab.BATCH_MAX} items per batch")
    ids = [i.id for i in req.items]
    if len(set(ids)) != len(ids):
        raise ApiError(422, "approvals.batch_duplicate", "an item is listed twice")
    _batch_rate(p.user_id, time.time())
    _ap.expire_old()
    results: List[Dict[str, Any]] = []
    _ap._BATCH_OPEN.add(req.batch_id)
    try:
        await _apply_batch(p, req, results)
    finally:
        _ap._BATCH_OPEN.discard(req.batch_id)
    await _ap.release_held()        # everything already finished: one continuation now
    counts: Dict[str, int] = {}
    for x in results:
        counts[x["result"]] = counts.get(x["result"], 0) + 1
    log.info("APPROVAZIONI batch %s: %s", req.batch_id, counts)
    return {"batch_id": req.batch_id, "group_id": req.group_id, "results": results, "counts": counts}


async def _apply_batch(p: Principal, req: BatchIn, results: List[Dict[str, Any]]) -> None:
    for it in req.items:
        r = _ap.get(it.id)
        res: Dict[str, Any] = {"id": it.id}
        code = ""
        if r is None or not _ap.mine(r, p):
            res.update(result="error", code="not_found")
        elif r.get("group_id") != req.group_id or not r.get("group_id"):
            res.update(result="error", code="not_in_group")
        elif r["status"] != "pending" and r.get("batch_id") == req.batch_id:
            # a retry of the same decision: report what it did, execute nothing
            res.update(result="approved" if r["status"] in ("approved", "executed", "failed") else
                       "denied" if r["status"] == "denied" else "already_decided",
                       status=r["status"], replayed=True)
        elif not _ap.batchable_row(r):
            res.update(result="error", code="no_batch")
        elif it.decision == "approve" and r["status"] == "pending" and (
                not it.fingerprint or not r.get("fp")
                or not hmac.compare_digest(str(r["fp"]).encode(), str(it.fingerprint).encode())
                or _ap._fp(r.get("kind") or "ops", r["verb"], r["arg"], r.get("payload"), r.get("label")) != r["fp"]):
            res.update(result="error", code="changed")
        elif it.decision == "approve" and (r.get("risk") or "normal") == "higher" and not it.confirm_higher:
            res.update(result="error", code="individual_confirmation_required")
        else:
            try:
                out = await _ap.decide(p, it.id, it.decision, it.nonce, batch_id=req.batch_id)
                res.update(result="approved" if it.decision == "approve" else "denied", status=out["status"])
            except ApiError as e:
                kind = _ERR_RESULT.get(e.code)
                if kind:
                    cur = _ap.get(it.id) or {}
                    res.update(result=kind, status=cur.get("status"))
                else:
                    res.update(result="error", code=e.code.split(".")[-1])
            except Exception:  # noqa: BLE001 - reported per item, never swallowed
                log.exception("APPROVAZIONE %s: batch item failed", it.id)
                res.update(result="error", code="internal")
        _audit(req.batch_id, req.group_id, it.id, p, it.decision, res["result"], res.get("code", ""), r)
        results.append(res)


@router.post("/batch")
async def post_batch(req: BatchIn, p: Principal = Depends(require_principal)):
    return await decide_batch(p, req)


@router.get("/{aid}")
async def get_approval(aid: str, p: Principal = Depends(require_principal)):
    _guard(p)
    _ap.expire_old()
    r = _ap.get(aid)
    if r is None or not _ap.mine(r, p):
        raise ApiError(404, "approvals.not_found", "approval request not found")
    return _public_row(r, p)


@router.get("/{aid}/outcome-check")
async def approval_outcome_check(aid: str, p: Principal = Depends(require_principal)):
    """SPEC §420: the stored outcome-check verdict (404 when none or the flag is not `on`)."""
    _guard(p)
    from .. import outcome_check
    r = _ap.get(aid)
    v = outcome_check.visible(r) if r is not None and _ap.mine(r, p) else None
    if v is None:
        raise ApiError(404, "approvals.not_found", "no outcome check for this request")
    return v


@router.get("/{aid}/image")
async def approval_image(aid: str, p: Principal = Depends(require_principal)):
    """The card's picture (SPEC §157.3): to whoever may see the request — the
    web chat too, whose token cannot approve."""
    from fastapi.responses import FileResponse
    r = _ap.get(aid)
    path = _ap.image_path(aid)
    if r is None or not _ap.mine(r, p) or path is None or not os.path.isfile(path):
        raise ApiError(404, "approvals.not_found", "approval image not found")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/{aid}")
async def post_decision(aid: str, req: DecisionIn, p: Principal = Depends(require_principal)):
    return await _ap.decide(p, aid, req.decision, req.nonce, remember=req.remember)


# The pending requests of one conversation as chat cards (SPEC §47.2): what
# `replay_pending` sends on the socket, for a client that opens a conversation
# WITHOUT one. ERI Chat opens a chat from a notification («Apri») or after a
# turn that finished in the background with REST only, so the card of a
# request asked meanwhile never showed there (2026-10-14).
conversation_router = APIRouter(prefix="/v1/history")


@conversation_router.get("/conversations/{cid}/approvals")
async def conversation_approvals(cid: str, p: Principal = Depends(require_principal)):
    if not _ap.available():
        return {"results": []}
    if getattr(p, "space", None) is not None:
        # SPEC §54.5: the cards of a work chat to whoever may read that chat
        from ..history import service as history
        await history.readable(cid, p)
    _ap.expire_old()
    rows = _ap._rows("SELECT * FROM approvals WHERE owner=? AND conversation_id=? AND status='pending' "
                 "ORDER BY created", (p.user_id, cid[:64]))
    return {"results": [_ap.card(r, p) for r in rows]}
