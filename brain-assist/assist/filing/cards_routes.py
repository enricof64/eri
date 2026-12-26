# SPDX-License-Identifier: MPL-2.0
"""The filing cards (SPEC §999.5, §999.9): what waits for the person's yes, and the yes.

  GET  /v1/filing/cards                          the open cards (at most the daily limit were ever made open), newest last
  POST /v1/filing/cards/{id}/{action}            action = approve | other | keep | later, body {nonce, space?, folder?, always?}

Person-only like the rest of the filing routes (`FILING_MODE` off = 409 `filing.off`). A tap needs the card's own `nonce`: a card that was
replaced or refreshed cannot be answered by an old screen. Moving is done by the filer's delegated Files session (journal actor
`filing:<person>`), narrowed to the spaces the person allowed; the move is logged and undoable like every other.
"""
from __future__ import annotations

import hmac
import logging
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends

from .. import strong_caller
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import cards as C, executor as X, proposer as PR, routes as R, store as S

log = logging.getLogger("brain-assist.filing")
router = APIRouter()
ACTIONS = ("approve", "other", "keep", "later")


def _store() -> C.CardStore:
    return C.CardStore(log=R._log())


@router.get("/v1/filing/cards")
async def get_cards(limit: int = 10, p: Principal = Depends(require_principal)):
    who = R._person(p)
    st = _store()
    st.expire(who)
    limit = max(1, min(int(limit), 20))
    return {"cards": [C.view(c) for c in st.list(who, ("open",), limit)], "counts": st.counts(who)}


@router.post("/v1/filing/cards/{cid}/{action}")
async def answer_card(cid: str, action: str, body: Dict[str, Any] = Body(default_factory=dict), p: Principal = Depends(require_principal)):
    who = R._person(p)
    strong_caller.names_ok(p, "filing.not_allowed", "answer a filing card")
    if action not in ACTIONS or set(body) - {"nonce", "space", "folder", "always", "anyway"}:
        raise ApiError(422, "filing.body", "action: approve | other | keep | later; body: {nonce, space?, folder?, always?, anyway?}")
    st = _store()
    card = st.get(who, cid)
    if card is None:
        raise ApiError(404, "filing.no_such_card", "no such card")
    if not hmac.compare_digest(str(card["nonce"]).encode(), str(body.get("nonce") or "").encode()):
        raise ApiError(403, "filing.bad_nonce", "this card was refreshed: reload it")
    if action in ("other",) and (not isinstance(body.get("space"), str) or not isinstance(body.get("folder"), str)):
        raise ApiError(422, "filing.folder", "choose a folder: {space, folder}")
    if action in ("later", "keep"):                                          # nothing is moved: no Files session is minted
        res = await PR.answer(card, action, PR.Context(who, {}), None, st)  # type: ignore[arg-type]
    else:
        allowed = sorted(k for k, v in S.settings_of(who)["spaces"].items() if v.get("allow"))
        port = R._delegated_port(who, allowed)
        ctx = await PR.load_context(port, who, st.log, with_samples=False)
        ex = X.Executor(port, st.log, who, inbox_of=ctx.inbox.get)
        res = await PR.answer(card, action, ctx, ex, st, space=body.get("space"), folder=body.get("folder"), always=bool(body.get("always")),
                               anyway=body.get("anyway") is True)
    if not res.ok:
        status = 409 if res.code in ("not_open", "duplicate", "loop_guard", "folder_gone", "needs_tap", "rate_limited", "sensitive_shared") else 502
        if res.code in ("bad_action",):
            status = 422
        raise ApiError(status, f"filing.{res.code}", res.detail or "this could not be done: nothing was changed")
    log.info("filing card answered person=%s action=%s", who, action)
    return {"ok": True, "result": res.code, "log_id": res.log_id}
