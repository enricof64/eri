# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.5: the rental analysis (income by source, month by month, after the loan). Invented figures."""
from datetime import date

from finance_agent.assets import calc


def test_rental_analysis_splits_the_income_by_source_and_walks_the_months():
    es = [calc.Entry(date(2026, 1, 5), 600.0, "rent"), calc.Entry(date(2026, 2, 5), 600.0, "rent"), calc.Entry(date(2026, 2, 20), 300.0, "rent_short"),
          calc.Entry(date(2026, 2, 21), 45.0, "agency_fee"), calc.Entry(date(2026, 3, 2), 100.0, "condominium"),
          calc.Entry(date(2026, 3, 3), 400.0, "mortgage_interest"), calc.Entry(date(2026, 3, 3), 300.0, "mortgage_principal")]
    p = calc.profitability(es, date(2026, 1, 1), date(2026, 3, 31), 100000.0, 90000.0, 20000.0, None)
    assert p.rent_received == 1500.0 and p.income_by_kind == {"rent": 1200.0, "rent_short": 300.0}
    assert p.operating_costs == 145.0 and p.noi == 1355.0         # the loan (interest and principal) is shown apart, never in the operating costs
    assert [(m["month"], m["income"], m["costs"], m["net"]) for m in p.monthly] == [
        ("2026-01", 600.0, 0.0, 600.0), ("2026-02", 900.0, 45.0, 855.0), ("2026-03", 0.0, 100.0 + 0.0, -100.0)]
    assert p.months == 3 and p.months_with_income == 2
    assert p.financing == 700.0 and p.cash_flow == p.noi - 700.0 and p.monthly_avg_noi == round(p.noi / 3, 2)


def test_nothing_in_the_period_leaves_the_new_figures_empty():
    p = calc.profitability([], date(2026, 1, 1), date(2026, 3, 31), None, None, None, None)
    assert p.monthly == [] and p.cash_flow is None and p.monthly_avg_noi is None and p.months == 0

