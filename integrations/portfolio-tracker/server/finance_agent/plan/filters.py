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
