# SPDX-License-Identifier: MPL-2.0
"""The single filter with the books' allocations: the invested part and the remaining spending add up to the movement, nothing is counted twice,
ids stay put, and with no allocation the output equals the input. Invented data."""
from datetime import date

from finance_agent import cashflow
from finance_agent.cashflow import Tx
from finance_agent.plan import filters
from finance_agent.plan.types import tx_ids


def tx(amount, acct="a", desc="d", cat="Altro", tipo="uscita"):
    return Tx(date(2026, 12, 9), amount, acct, desc, "src", "M", cat, tipo)


def test_no_allocation_is_identity_and_ids_never_change():
    txs = [tx(-100.0), tx(250.0, tipo="entrata")]
    assert filters.exclude_invested(txs, {}) == txs
    out = filters.exclude_invested(txs, {tx_ids(txs)[0]: 6000})
    assert tx_ids(out)[:2] == tx_ids(txs)                         # the movement keeps its id: a screen's choice stays valid


def test_whole_allocation_retags_the_movement_as_invested():
    txs = [tx(-500.0)]
    out = filters.exclude_invested(txs, {tx_ids(txs)[0]: 50000})
    assert len(out) == 1 and out[0].tipo == "investimento" and out[0].categoria == cashflow.INVEST_CAT
    t = cashflow.totals(out)
    assert t["investito"] == 500.0 and t["uscite"] == 0.0


def test_partial_allocation_splits_exactly_and_the_total_is_unchanged():
    txs = [tx(-500.0, cat="Spesa")]
    out = filters.exclude_invested(txs, {tx_ids(txs)[0]: 20000})
    t = cashflow.totals(out)
    assert t["investito"] == 200.0 and t["uscite"] == 300.0 and t["entrate"] == 0.0           # 200 invested, 300 still spending
    assert round(t["investito"] + t["uscite"], 2) == 500.0                                    # nothing double counted, nothing lost
    rest = [x for x in out if x.source == "books:remainder"]
    assert len(rest) == 1 and rest[0].amount == -300.0 and rest[0].categoria == "Spesa" and rest[0].tipo == "uscita"


def test_an_allocation_larger_than_the_movement_is_capped_and_inflows_are_ignored():
    txs = [tx(-100.0), tx(100.0, tipo="entrata")]
    ids = tx_ids(txs)
    out = filters.exclude_invested(txs, {ids[0]: 999999, ids[1]: 5000})
    assert cashflow.totals(out) == {"entrate": 100.0, "uscite": 0.0, "investito": 100.0, "trasferimenti": 0.0}
