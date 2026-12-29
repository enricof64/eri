# SPDX-License-Identifier: MPL-2.0
"""The view proxy lets the tax estimate's read through (the estimate of ERI Fiscale) and nothing beside it: the candidates and the writes stay off the phone's read path."""
from assist.finance import view as finance_view


def test_the_tax_estimate_read_is_on_the_allowlist_and_nothing_near_it_is():
    assert finance_view.PATH_RX.match("cashflow/tax")
    for p in ("cashflow/tax/candidates", "cashflow/tax/prepare", "cashflow/tax/write", "cashflow/taxes", "cashflow/tax/", "cashflow/tax/../x", "tax", "cashflow/../tax"):
        assert not finance_view.PATH_RX.match(p), p
    assert "year" in finance_view.QUERY_KEYS
