# SPDX-License-Identifier: MPL-2.0
"""The ONE filter (SPEC 943.2 principle 2, 943.5.8): the only place that decides a linked transaction is neither spend nor income.

It works on the bank-feed rows (`cashflow.Tx`) every aggregate already reads: a linked leg is re-tagged `trasferimento` (or `investimento`
for an investment link, so the cash-flow and Sankey «invested» line keeps showing it), a fee delta becomes its own derived expense row.
Facts are never rewritten: with no links the output equals the input (a test), and dropping the links restores today's numbers."""
from __future__ import annotations

from dataclasses import replace
from typing import Dict, Iterable, List, Sequence

from ..cashflow import INVEST_CAT, TRANSFER_CAT, Tx
from .types import Link, tx_ids

FEE_CATEGORY = "Banca e commissioni"       # an existing category of the default rules


def exclude_transfers(txs: Sequence[Tx], links: Iterable[Link], ids: Sequence[str] = ()) -> List[Tx]:
    live = [l for l in links if l.live]
    if not live:
        return list(txs)
    ids = list(ids) or tx_ids(txs)
    by_id: Dict[str, int] = {i: k for k, i in enumerate(ids)}
    out = list(txs)
    extra: List[Tx] = []
    for l in live:
        for side, tx in (("out", l.out_tx), ("in", l.in_tx)):
            k = by_id.get(tx or "")
            if k is None:
                continue
            t = out[k]
            if l.kind == "investment" and side == "out":      # the cash leg is the «invested» line; the other leg nets nothing
                out[k] = replace(t, categoria=INVEST_CAT, tipo="investimento")
            else:
                out[k] = replace(t, categoria=TRANSFER_CAT, tipo="trasferimento")
        k = by_id.get(l.out_tx)
        if l.fee_cents and k is not None:
            o = out[k]
            extra.append(replace(o, amount=-l.fee_cents / 100.0, desc="Bank fee (transfer)", merchant="Bank fee",
                                 categoria=FEE_CATEGORY, tipo="uscita", source="plan:fee"))
    return out + extra


def exclude_invested(txs: Sequence[Tx], allocated: Dict[str, int], ids: Sequence[str] = ()) -> List[Tx]:
    """Books allocations (docs/dev/eri-finance-settings.md 3.2): `allocated[tx id]` cents of an outflow were given to securities purchases. The
    movement keeps its id and is retagged «invested»; when only PART of it was allocated, two derived rows put the rest back into spending
    (+rest as invested, -rest in the movement's own category), so the invested line is exactly the allocated amount, the spending is exactly the
    remainder and the movement's total is unchanged: nothing is double counted. With no allocations the output equals the input."""
    if not allocated:
        return list(txs)
    ids = list(ids) or tx_ids(txs)
    out = list(txs)
    extra: List[Tx] = []
    for k, i in enumerate(ids[:len(txs)]):
        a = allocated.get(i)
        t = out[k]
        if not a or t.amount >= 0:
            continue
        rest = max(0, int(round(-t.amount * 100)) - a)
        out[k] = replace(t, categoria=INVEST_CAT, tipo="investimento")
        if rest:
            extra.append(replace(t, amount=rest / 100.0, desc="Invested part not allocated (offset)", categoria=INVEST_CAT, tipo="investimento", source="books:offset"))
            extra.append(replace(t, amount=-rest / 100.0, source="books:remainder"))
    return out + extra
