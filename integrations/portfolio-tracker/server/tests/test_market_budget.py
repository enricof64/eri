# SPDX-License-Identifier: MPL-2.0
"""Call budget of market providers (SPEC 942.5): daily cap, monthly cap, persisted block, fail closed."""
import pytest

from finance_agent.market import budget
from finance_agent.market.budget import LedgerUnavailable, MemoryMarketLedger, SqliteMarketLedger


@pytest.fixture(params=["memory", "sqlite"])
def ledger(request, tmp_path):
    return MemoryMarketLedger() if request.param == "memory" else SqliteMarketLedger(str(tmp_path / "ledger.sqlite"))


def test_daily_cap_reserves_atomically(ledger):
    assert [ledger.reserve("p", "2026-12-11", 2) for _ in range(3)] == [True, True, False]
    assert ledger.count("p", "2026-12-11") == 2
    assert ledger.reserve("p", "2026-12-12", 2)          # a new day starts at zero
    assert ledger.reserve("q", "2026-12-11", 2)          # providers are independent


def test_adjust_refunds_and_never_goes_negative(ledger):
    ledger.reserve("p", "2026-12-11", 5)
    ledger.adjust("p", "2026-12-11", -1)
    assert ledger.count("p", "2026-12-11") == 0
    ledger.adjust("p", "2026-12-11", -3)
    assert ledger.count("p", "2026-12-11") == 0


def test_monthly_cap(ledger):
    assert ledger.reserve("m", "2026-12-01", 10, monthly=2)
    assert ledger.reserve("m", "2026-12-02", 10, monthly=2)
    assert not ledger.reserve("m", "2026-12-03", 10, monthly=2)
    assert ledger.reserve("m", "2027-01-01", 10, monthly=2)


def test_block_persists_and_clears(ledger):
    assert ledger.blocked_until("p") is None
    ledger.block("p", 123.0, "rate_limit")
    assert ledger.blocked_until("p") == 123.0
    ledger.clear_block("p")
    assert ledger.blocked_until("p") is None


def test_sqlite_survives_a_restart(tmp_path):
    path = str(tmp_path / "l.sqlite")
    a = SqliteMarketLedger(path)
    a.reserve("p", "2026-12-11", 3)
    a.block("p", 99.0, "breaker")
    b = SqliteMarketLedger(path)
    assert b.count("p", "2026-12-11") == 1 and b.blocked_until("p") == 99.0


def test_unreadable_ledger_fails_closed(tmp_path):
    with pytest.raises(LedgerUnavailable):
        SqliteMarketLedger(str(tmp_path / "no" / "such" / "dir" / "l.sqlite"))
    m = MemoryMarketLedger()
    m.broken = True
    with pytest.raises(LedgerUnavailable):
        m.reserve("p", "2026-12-11", 3)


def test_default_caps_and_overrides(monkeypatch):
    for n in [budget.ENV_GLOBAL_CAP, *budget.ENV_PROVIDER_CAP.values()]:
        monkeypatch.delenv(n, raising=False)
    assert budget.daily_cap("yahoo") == 300 and budget.daily_cap("alphavantage") == 20
    assert budget.daily_cap("custom_mine") == 50 and budget.daily_cap("unknown") == 300
    assert budget.monthly_cap("metalprice") == 60 and budget.monthly_cap("yahoo") is None
    monkeypatch.setenv("FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY", "10")
    assert budget.daily_cap("yahoo") == 10 and budget.daily_cap("alphavantage") == 10   # the lower of the two
    monkeypatch.setenv("FINANCE_PRICE_ALPHAVANTAGE_MAX_CALLS_DAY", "5")
    assert budget.daily_cap("alphavantage") == 5                                         # an explicit override wins
    monkeypatch.setenv("FINANCE_PRICE_ALPHAVANTAGE_MAX_CALLS_DAY", "garbage")
    assert budget.daily_cap("alphavantage") == 10


def test_every_documented_name_is_what_the_code_reads(monkeypatch):
    """Literal names (also what `scripts/env-audit.py` sees): each per-provider cap name is the one `daily_cap` honours."""
    from finance_agent.market.providers import marketdata_app, metalprice
    monkeypatch.delenv("FINANCE_PRICE_MARKETDATA_KEY_FILE", raising=False)
    monkeypatch.delenv("FINANCE_PRICE_METALPRICE_EU", raising=False)
    assert marketdata_app.KEY_ENV == "FINANCE_PRICE_MARKETDATA_KEY_FILE" and metalprice.EU_ENV == "FINANCE_PRICE_METALPRICE_EU"
    names = {"marketdata": "FINANCE_PRICE_MARKETDATA_MAX_CALLS_DAY", "metalprice": "FINANCE_PRICE_METALPRICE_MAX_CALLS_DAY",
             "boerse_frankfurt": "FINANCE_PRICE_BOERSE_FRANKFURT_MAX_CALLS_DAY", "ustreasury": "FINANCE_PRICE_USTREASURY_MAX_CALLS_DAY",
             "custom": "FINANCE_PRICE_CUSTOM_MAX_CALLS_DAY", "finnhub": "FINANCE_PRICE_FINNHUB_MAX_CALLS_DAY"}
    assert names == {k: budget.ENV_PROVIDER_CAP[k] for k in names}
    monkeypatch.setenv("FINANCE_PRICE_MARKETDATA_MAX_CALLS_DAY", "7")
    monkeypatch.setenv("FINANCE_PRICE_METALPRICE_MAX_CALLS_DAY", "1")
    monkeypatch.setenv("FINANCE_PRICE_BOERSE_FRANKFURT_MAX_CALLS_DAY", "2")
    monkeypatch.setenv("FINANCE_PRICE_USTREASURY_MAX_CALLS_DAY", "3")
    monkeypatch.setenv("FINANCE_PRICE_CUSTOM_MAX_CALLS_DAY", "4")
    monkeypatch.setenv("FINANCE_PRICE_FINNHUB_MAX_CALLS_DAY", "5")
    assert [budget.daily_cap(p) for p in ("marketdata", "metalprice", "boerse_frankfurt", "ustreasury", "custom_x", "finnhub")] == [7, 1, 2, 3, 4, 5]
