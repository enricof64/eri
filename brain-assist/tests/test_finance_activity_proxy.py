# SPDX-License-Identifier: MPL-2.0
"""The view proxy lets the activity ledger's read routes through (and only those): the list, one activity's ledger and plan, the per-role report."""
from assist.finance import view as finance_view


def test_the_activity_reads_are_on_the_allowlist_and_nothing_near_them_is():
    for p in ("cashflow/activities", "cashflow/activities/12/ledger", "cashflow/activities/12/plan", "cashflow/role-report"):
        assert finance_view.PATH_RX.match(p), p
    for p in ("cashflow/activities/x/ledger", "cashflow/activities/12", "cashflow/activities/12/write", "cashflow/activities/12/ledger/x", "cashflow/role-reports", "cashflow/activities/../x"):
        assert not finance_view.PATH_RX.match(p), p
    assert "months" in finance_view.QUERY_KEYS
