# SPDX-License-Identifier: MPL-2.0
from datetime import date

import pytest

from finance_agent import cashflow
from finance_agent.native.importer import parse_amount


@pytest.mark.parametrize("raw,dec,want", [
    ("€ -12,50", ",", -12.5), ("€-12.50", ".", -12.5), ("EUR -12.50", ".", -12.5), ("−12,50", ",", -12.5),
    ("–12.50", ".", -12.5), ("-€12", ".", -12.0), ("12,50-", ",", -12.5), ("(12.50)", ".", -12.5),
    ("12.50 DR", ".", -12.5), ("€ 12,50", ",", 12.5), ("+12.50", ".", 12.5),
    ("12,50", ".", 12.5), ("€ -12,50", ".", -12.5), ("1.234,56", ".", 1234.56), ("1,234.56", ".", 1234.56),
    ("1.234,56", ",", 1234.56), ("1,250", ".", 1250.0), ("1.234.567,89", ".", 1234567.89),
])
def test_parse_amount(raw, dec, want):
    assert parse_amount(raw, dec) == pytest.approx(want)


def test_parse_amount_empty_and_garbage():
    assert parse_amount("") is None and parse_amount("abc") is None


def _row(acc, amt, cur, d="2026-01-10", uid="u", tid="t"):
    return {"provider": "enable_banking", "src_uid": uid, "wealthfolio_account_id": acc, "transaction_id": tid,
            "date": date.fromisoformat(d), "amount": amt, "currency": cur, "description": "PRLV X", "kind": ""}


def test_other_currency_not_summed_nor_paired():
    rows = [_row("a", -100, "EUR", tid="1"), _row("b", 100, "USD", tid="2", uid="v"), _row("c", -7, "USD", tid="3", uid="w")]
    txs, stats = cashflow.normalize(rows, {}, [], pair=True)
    assert [t.account for t in txs] == ["a"]
    assert stats["valuta_diversa"] == 2 and stats["trasferimenti_abbinati"] == 0
    assert cashflow.totals(txs)["uscite"] == 100


def test_pairing_requires_same_currency():
    a = cashflow.Tx(date(2026, 1, 1), -100.0, "a", "d", "s", currency="USD")
    b = cashflow.Tx(date(2026, 1, 1), 100.0, "b", "d", "s", currency="EUR")
    _, n = cashflow.pair_transfers([a, b])
    assert n == 0
    _, n = cashflow.pair_transfers([a, cashflow.Tx(date(2026, 1, 1), 100.0, "b", "d", "s", currency="USD")])
    assert n == 1


def test_dedupe_keyed_on_currency():
    rows = [dict(_row("a", -50, "EUR", uid="u1", tid="1"), _amount=-50.0), dict(_row("a", -50, "USD", uid="u2", tid="2"), _amount=-50.0)]
    out, dropped = cashflow.dedupe(rows)
    assert len(out) == 2 and dropped == 0
