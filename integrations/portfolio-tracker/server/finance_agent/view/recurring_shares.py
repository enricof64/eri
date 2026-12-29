# SPDX-License-Identifier: MPL-2.0
"""Loader of the person's shares of recurring payments (SPEC 1010.1): the joint-account resolver and the loan shares, for the two recurring reads
(`/subscriptions` of the Plan tab and the bank-feed `/recurring`). Each part is optional: a store that is down leaves the full amount of that kind of
payment, never a broken screen."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict

from fastapi import Request

log = logging.getLogger("finance-agent.view.recurring-shares")


async def load(request: Request, person: str, today: date) -> Dict[str, Any]:
    out: Dict[str, Any] = {"resolver": None, "loans": []}
    try:
        from ..books import attribution
        from ..books.ctx import BooksCtx
        out["resolver"] = await attribution.resolver_for(BooksCtx(request=request), person)
    except Exception:  # noqa: BLE001
        log.info("recurring: the joint-account shares are not available, full amounts shown")
    try:
        from ..native import wiring
        from ..plan import recurring_share
        from . import assets_native
        a, nat = await assets_native.store_of(request), wiring.get_store(request)
        if a is not None and nat is not None:
            loan_ids = [x.id for x in await nat.accounts(person) if x.kind == "loan" and x.person == person and x.active]
            if loan_ids:
                out["loans"] = recurring_share.loan_shares(person, await a.terms(person), await a.links(person, None, "liability"),
                                                           await a.assets(person), loan_ids, today)
    except Exception:  # noqa: BLE001
        log.info("recurring: the loan shares are not available, full amounts shown")
    return out
