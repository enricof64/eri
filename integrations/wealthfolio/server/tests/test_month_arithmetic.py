# SPDX-License-Identifier: MPL-2.0
"""Month arithmetic of the finance view: `month_back` for every month and shift, and `/budget` in December."""
import calendar
from datetime import date, timedelta

import pytest

from finance_agent.view import engine

PREFIX = "/app/view/v1"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")


@pytest.mark.parametrize("year", [2025, 2026, 2027])
@pytest.mark.parametrize("month", range(1, 13))
def test_month_back_every_month_and_shift(year, month):
    base = date(year, month, 1)
    for n in range(-13, 14):
        idx = year * 12 + (month - 1) - n
        want = date(idx // 12, idx % 12 + 1, 1)
        got = engine.month_back(base, n)
        assert got == want, (year, month, n)
        assert engine.month_back(got, -n) == base            # going back and forth is the identity on day 1


def test_december_forward_is_january_of_next_year():
    assert engine.month_back(date(2026, 12, 1), -1) == date(2027, 1, 1)
    assert engine.month_back(date(2026, 12, 15), -1) == date(2027, 1, 15)
    assert engine.month_back(date(2026, 12, 31), -2) == date(2027, 2, 28)
    assert engine.month_back(date(2026, 12, 1), -13) == date(2028, 1, 1)
    assert engine.month_back(date(2026, 1, 1), 1) == date(2025, 12, 1)
    assert engine.month_back(date(2026, 1, 31), 13) == date(2024, 12, 31)


@pytest.mark.parametrize("year,feb", [(2024, 29), (2025, 28), (2100, 28), (2000, 29)])
def test_day_is_clamped_to_the_target_month_leap_years(year, feb):
    assert engine.month_back(date(year, 3, 31), 1) == date(year, 2, feb)
    assert engine.month_back(date(year, 1, 31), -1) == date(year, 2, feb)
    assert engine.month_back(date(year, 3, 29), 1) == date(year, 2, min(29, feb))


def test_day_clamp_every_day_and_month():
    for m in range(1, 13):
        for d in range(1, calendar.monthrange(2026, m)[1] + 1):
            for n in (-13, -1, 1, 12, 13):
                got = engine.month_back(date(2026, m, d), n)
                assert got.day == min(d, calendar.monthrange(got.year, got.month)[1])


def test_out_of_range_is_a_value_error_not_an_index_error():
    with pytest.raises(ValueError):
        engine.month_back(date(1, 1, 1), 1)
    with pytest.raises(ValueError):
        engine.month_back(date(9999, 12, 1), -1)


@pytest.mark.parametrize("today", [date(2026, 12, 22), date(2026, 1, 1), date(2024, 2, 29), date(2026, 12, 31)])
def test_period_starts_never_raise(today):
    for code in engine.PERIODS:
        assert engine.period_start(code, today) <= today


@pytest.mark.parametrize("year", [2024, 2026])
@pytest.mark.parametrize("month", range(1, 13))
def test_budget_view_end_of_month_every_month(year, month):
    """The window the budget builds: first day of the month to the day before the next one."""
    start = date(year, month, 1)
    end = engine.month_back(start, -1) - timedelta(days=1)
    assert end == date(year, month, calendar.monthrange(year, month)[1])


def test_budget_route_in_december(client, on, monkeypatch):
    from finance_agent.view import routes
    A = routes._A()
    monkeypatch.setattr(A, "oggi", lambda: date(2026, 12, 22), raising=False)
    r = client.get(PREFIX + "/budget")
    assert r.status_code == 200, r.text[:300]
    assert r.json()["month"] == "2026-12"
    r = client.get(PREFIX + "/budget?month=2026-12")
    assert r.status_code == 200 and r.json()["month"] == "2026-12"
    r = client.get(PREFIX + "/budget?month=2027-01")
    assert r.status_code == 200


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "2026-1", "26-12", "0000-01", "0001-01", "9999-12", "abc", "2026-12-01"])
def test_budget_route_rejects_invalid_months_with_a_4xx(client, on, month):
    r = client.get(PREFIX + "/budget", params={"month": month})
    assert r.status_code == 422, (month, r.status_code)



# ── the other month helpers: scanned, correct, pinned here ──────────────────

@pytest.mark.parametrize("d,n,want", [
    (date(2026, 12, 31), 1, date(2027, 1, 31)), (date(2026, 1, 31), -1, date(2025, 12, 31)),
    (date(2026, 12, 15), 14, date(2028, 2, 15)), (date(2024, 1, 31), 1, date(2024, 2, 29)),
    (date(2026, 11, 30), 3, date(2027, 2, 28)), (date(2026, 3, 31), -1, date(2026, 2, 28)),
])
def test_ustreasury_add_months(d, n, want):
    from finance_agent.market.providers import ustreasury
    assert ustreasury._add_months(d, n) == want


@pytest.mark.parametrize("d,n,anchor,want", [
    (date(2026, 12, 1), 1, 31, date(2027, 1, 31)), (date(2026, 11, 1), 3, 31, date(2027, 2, 28)),
    (date(2026, 1, 1), -1, 15, date(2025, 12, 15)), (date(2023, 12, 20), 2, 31, date(2024, 2, 29)),
    (date(2026, 12, 1), 12, 5, date(2027, 12, 5)),
])
def test_subscriptions_add_months(d, n, anchor, want):
    from finance_agent.plan import subscriptions
    assert subscriptions._add_months(d, n, anchor) == want


@pytest.mark.parametrize("m,n,want", [
    ("2026-12", 1, "2027-01"), ("2026-01", -1, "2025-12"), ("2026-12", 13, "2028-01"), ("2026-01", -13, "2024-12"),
    ("2026-06", 0, "2026-06"), ("2026-11", 2, "2027-01"),
])
def test_envelopes_shift(m, n, want):
    from finance_agent.plan import envelopes
    assert envelopes._shift(m, n) == want


@pytest.mark.parametrize("day,start,end", [
    (date(2026, 12, 22), date(2026, 10, 1), date(2026, 12, 31)), (date(2026, 10, 1), date(2026, 10, 1), date(2026, 12, 31)),
    (date(2026, 1, 1), date(2026, 1, 1), date(2026, 3, 31)), (date(2024, 2, 29), date(2024, 1, 1), date(2024, 3, 31)),
    (date(2026, 7, 15), date(2026, 7, 1), date(2026, 9, 30)), (date(2026, 5, 31), date(2026, 4, 1), date(2026, 6, 30)),
])
def test_quarter_period(day, start, end):
    from finance_agent.view import split
    assert split.period_of("quarterly", day) == (start, end)


@pytest.mark.parametrize("day,start,end", [
    (date(2026, 12, 22), date(2026, 12, 1), date(2026, 12, 31)), (date(2024, 2, 10), date(2024, 2, 1), date(2024, 2, 29)),
    (date(2026, 1, 31), date(2026, 1, 1), date(2026, 1, 31)),
])
def test_month_period(day, start, end):
    from finance_agent.view import split
    assert split.period_of("monthly", day) == (start, end)


def test_adapter_month_end_sampling_crosses_the_year():
    from finance_agent.native import adapter
    out = adapter._dates(date(2026, 1, 1), date(2027, 3, 15))
    assert date(2026, 12, 31) in out and date(2027, 1, 31) in out and date(2027, 2, 28) in out
    assert out[0] == date(2026, 1, 1) and out[-1] == date(2027, 3, 15)


# ── no month-shaped parameter of the view turns bad input into a 500 ────────

@pytest.mark.parametrize("bad", ["0000-01", "2026-13", "9999-12", "0001-01"])
@pytest.mark.parametrize("path,param", [
    ("/budget", "month"), ("/envelopes", "month"), ("/daily-spend", "month"), ("/waterfall", "month"),
    ("/cashflow", "dal"), ("/cashflow", "al"), ("/categories", "dal"), ("/categories", "al"), ("/sankey", "dal"),
])
def test_bad_months_never_give_a_500(client, on, path, param, bad):
    r = client.get(PREFIX + path, params={param: bad})
    assert r.status_code < 500, (path, param, bad, r.status_code, r.text[:200])


def test_month_start_wraps_the_year_both_ways():
    from finance_agent import app as A
    assert A._month_start(date(2026, 12, 9), -1) == date(2027, 1, 1)
    assert A._month_start(date(2026, 1, 9), 1) == date(2025, 12, 1)
    assert A._month_start(date(2026, 12, 9), -13) == date(2028, 1, 1)
    assert A._month_start(date(2026, 6, 9), 18) == date(2024, 12, 1)


def test_december_range_ends_on_the_last_day_of_december(client, on):
    """`al=2026-12` once raised on month 13 and came back as a 400 'invalid date'."""
    r = client.get(PREFIX + "/cashflow", params={"dal": "2026-11", "al": "2026-12"})
    assert r.status_code == 200, r.text[:200]
    assert r.json()["end"] == "2026-12-31"
