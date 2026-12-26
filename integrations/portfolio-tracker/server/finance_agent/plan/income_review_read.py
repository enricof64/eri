# SPDX-License-Identifier: MPL-2.0
"""The income review for the older cash-flow paths (`cashflow.monthly/totals`, the text tools and the cash-flow screen): the same rules as the monthly report
(`income_review`), applied by giving each credit a `tipo` that `cashflow.totals` understands: `da_rivedere` (a large credit nobody explained: not counted, listed),
`escluso` (a loan paid out, the proceeds of a sale, or what the person marked: neither income nor spending) and `rimborso` (nets against spending).
Behind `FINANCE_PLAN_CASHFLOW_INCOME` (with the cash-flow layer); with it off the list is returned untouched."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, List, Sequence, Tuple

from ..cashflow import Tx, fold
from ..native.store import StoreError
from . import flags, income_review as IR, registry, runtime
from .cashflow_period import _sid
from .merchants import normalise
from .types import tx_ids
from . import store_credit_mark, store_roles  # noqa: F401  (register the `credit_mark` and `roles` stores)


async def review_txs(request: Any, person: str, txs: Sequence[Tx]) -> Tuple[List[Tx], int]:
    """(the rows with the review applied, how many credits wait for review)."""
    if not flags.cashflow_part("INCOME"):
        return list(txs), 0
    try:
        marks = await (await runtime.store(request, "credit_mark", registry.FACTORIES["credit_mark"])).marks(person)
    except StoreError:
        marks = {}
    try:
        streams = {s.stream_id for s in await (await runtime.store(request, "roles", registry.FACTORIES["roles"])).schedules(person)}
    except StoreError:
        streams = set()
    th = IR.threshold_cents()
    out, waiting = [], 0
    for t, tid in zip(txs, tx_ids(txs)):
        if t.tipo != "entrata" or t.amount <= 0:
            out.append(t)
            continue
        key = normalise(t.desc or t.merchant).key
        how = IR.classify(int(round(t.amount * 100)), key_hint=IR.hint(fold(t.desc)), category=t.categoria, marked=marks.get(tid, ""),
                          on_schedule=bool(key) and _sid(key, t.account) in streams, threshold=th)
        if how == "income":
            out.append(t)
        elif how == "refund":
            out.append(replace(t, tipo="rimborso"))
        elif how == "excluded":
            out.append(replace(t, tipo="escluso"))
        else:
            waiting += 1
            out.append(replace(t, tipo="da_rivedere"))
    return out, waiting


def note(n: int) -> str:
    return f"{n} large credit{'s' if n != 1 else ''} not counted as income until you review {'them' if n != 1 else 'it'}." if n else ""
