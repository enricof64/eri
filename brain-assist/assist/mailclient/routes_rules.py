# SPDX-License-Identifier: MPL-2.0
"""Rules routes (SPEC §941.5B, §941.8): ERI-side rules of a mailbox, preview before enable, apply, order, export/import with a
preview step, and the compiled form for a provider (Sieve, Gmail filter) with what it cannot express. Person-only, per mailbox
(rules live in the mailbox's own store: an administrator sees none of them). Nothing here can delete or send a message."""
from __future__ import annotations

import asyncio
import secrets
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import crypto, rules as R, rules_compile as RC, rules_run, service as V
from .routes_common import _box, _guard, _person, _rate, with_extra
from .write import actions as W

router = APIRouter()
_IMPORTS: Dict[str, Any] = {}


async def _st(uid: str, mailbox: str):
    box = await _box(uid, mailbox)
    try:
        st = await asyncio.to_thread(V._open_store, box)
    except crypto.StoreUnavailable:
        st = None
    if st is None:
        raise ApiError(409, "mail.rules_need_copy", "rules need the index or a full copy of this mailbox: switch its mode first")
    return box, st


async def _rule(fn, *a):
    try:
        return await asyncio.to_thread(fn, *a)
    except R.RuleError as e:
        raise ApiError(404 if e.code == "mail.rule_not_found" else 422 if e.code != "mail.rule_preview_needed" else 409, e.code, str(e)) from None


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., max_length=80)
    when: Dict[str, Any]
    then: List[Dict[str, Any]]
    stop: bool = False
    target: str = Field("eri", max_length=10)


@router.get("/mailboxes/{mailbox}/rules")
async def list_rules(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    box, st = await _st(uid, mailbox)
    w = W.operator_released()
    return {"rules": await asyncio.to_thread(R.listing, st),
            "fields": list(R.FIELDS), "actions": list(R.ACTIONS), "local_actions": list(R.LOCAL_ACTIONS),
            "depth": "organize" if w else "connect"}


@router.post("/mailboxes/{mailbox}/rules")
async def create_rule(mailbox: str, req: RuleIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "rules", 60)
    box, st = await _st(uid, mailbox)
    rule = await _rule(R.validate, req.model_dump())
    return await _rule(R.save, st, rule)


@router.put("/mailboxes/{mailbox}/rules/{rid}")
async def update_rule(mailbox: str, rid: str, req: RuleIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "rules", 60)
    box, st = await _st(uid, mailbox)
    return await _rule(R.replace, st, rid, req.model_dump())


@router.delete("/mailboxes/{mailbox}/rules/{rid}")
async def delete_rule(mailbox: str, rid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "rules", 60)
    box, st = await _st(uid, mailbox)
    await _rule(R.delete, st, rid)
    return {"deleted": rid}


@router.post("/mailboxes/{mailbox}/rules/order")
async def order_rules(mailbox: str, req: Dict[str, List[str]], p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "rules", 60)
    box, st = await _st(uid, mailbox)
    return {"rules": await _rule(R.reorder, st, [str(x) for x in (req.get("ids") or [])][:R.MAX_RULES])}


@router.get("/mailboxes/{mailbox}/rules/export")
async def export_rules(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    box, st = await _st(uid, mailbox)
    return await asyncio.to_thread(R.export, st)


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: Optional[Dict[str, Any]] = None
    confirm_token: Optional[str] = Field(None, max_length=80)


@router.post("/mailboxes/{mailbox}/rules/import")
async def import_rules(mailbox: str, req: ImportIn, p: Principal = Depends(require_principal)):
    """Preview first (`{would_create, would_replace, conflicts, confirm_token}`), then the same call with the token. Imported
    rules are always disabled."""
    uid = _person(p)
    _rate(uid, "rules", 60)
    box, st = await _st(uid, mailbox)
    now = time.time()
    for k in [k for k, v in _IMPORTS.items() if now - v[0] > 300]:
        _IMPORTS.pop(k, None)
    if req.confirm_token:
        got = _IMPORTS.pop(req.confirm_token, None)
        if not got or got[1] != (uid, mailbox):
            raise ApiError(409, "mail.confirm_invalid", "the confirmation does not match: preview again")
        return {"imported": await asyncio.to_thread(R.import_commit, st, got[2])}
    if req.document is None:
        raise ApiError(422, "mail.rule_import", "send the rules file")
    pl = await _rule(R.import_plan, st, req.document)
    tok = secrets.token_urlsafe(16)
    _IMPORTS[tok] = (now, (uid, mailbox), pl.pop("_rules"))
    return dict(pl, confirm_token=tok)


@router.post("/mailboxes/{mailbox}/rules/{rid}/{action}")
async def rule_action(mailbox: str, rid: str, action: str, confirm_mass: bool = False, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "rules", 60)
    if action not in ("enable", "disable", "preview", "apply"):
        raise ApiError(404, "mail.not_found", "not found")
    box, st = await _st(uid, mailbox)
    if action in ("enable", "disable"):
        if action == "enable":                          # a rule turned on works on mail that arrives from now on, never on the backlog
            await _guard(rules_run.run_new(box, st))    # first finish the rules already on, up to this moment
        out = await _rule(R.set_enabled, st, rid, action == "enable")
        if action == "enable":
            await asyncio.to_thread(rules_run.mark_now, st)
        return out
    rule = await _rule(R.get, st, rid)
    try:
        if action == "preview":
            return await _guard(rules_run.preview(box, st, rule))
        return await _guard(rules_run.apply_one(box, st, rule, confirm_mass=confirm_mass))
    except R.RuleError as e:
        raise ApiError(409, e.code, str(e)) from None


@router.get("/mailboxes/{mailbox}/rules/{rid}/compile/{dialect}")
async def compile_rule(mailbox: str, rid: str, dialect: str, p: Principal = Depends(require_principal)):
    """What the provider would run: the Sieve text or the Gmail filter object, or `422 mail.rule_not_expressible {unsupported}`."""
    uid = _person(p)
    _rate(uid, "rules", 60)
    if dialect not in ("sieve", "gmail"):
        raise ApiError(404, "mail.not_found", "not found")
    box, st = await _st(uid, mailbox)
    rule = await _rule(R.get, st, rid)
    try:
        c = RC.compile_rule(rule, dialect)
    except RC.CannotExpress as e:
        return with_extra(422, "mail.rule_not_expressible", "the provider cannot run this rule: run it in ERI instead", unsupported=e.reasons)
    return {"dialect": dialect, "text": c.text, "requires": c.requires, "warnings": c.warnings, "applied_at_provider": False}
