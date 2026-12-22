# SPDX-License-Identifier: MPL-2.0
"""Loads what the plan layer needs from the running service: the person's accounts (scope file + native store) and their link store."""
from __future__ import annotations

from typing import Any, Dict

from ..identity import Caller
from ..native import wiring as native
from . import runtime
from .store_links import PgLinks
from .transfer_service import build_accounts
from .types import PlanAccount


async def link_store(request: Any):
    return await runtime.store(request, "links", PgLinks)


async def accounts_of(request: Any, person: str) -> Dict[str, PlanAccount]:
    from ..view import routes as R
    A = R._A()
    sc, mine = A._conti(Caller(user=person))
    st = native.get_store(request)
    nat = await st.accounts(person) if st is not None else []
    flags = await (await link_store(request)).account_flags(person) if st is not None else {}
    return build_accounts(mine, nat, flags, sc.nomi_di(person))
