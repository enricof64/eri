# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.13: property laws for the four methods (seeded random portfolios, no extra dependency) and the 20k-activity budget."""
import random
import time
from datetime import date, timedelta
from decimal import Decimal

import pytest

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio import valuation as V
from finance_agent.native.portfolio.types import ActivityType as T, CostMethod, DisposalKind, dec

from test_portfolio_engine_support import D, act, config, price

METHODS = [m.value for m in CostMethod]
TOL = Decimal("1e-15")      # Decimal context is 28 digits: sums of proportional pieces agree far below a cent


def close(a, b):
    return abs(Decimal(a) - Decimal(b)) < TOL

INSTRUMENTS = ["TST1", "TST2", "TST3"]


def random_ledger(seed, n=120, splits=True, accounts=("A",)):
    """A valid random history: never sells more than held, a split now and then, a few dividends and fees."""
    rnd = random.Random(seed)
    held = {(a, i): Decimal(0) for a in accounts for i in INSTRUMENTS}
    rows, day, n_id = [], D("2025-01-02"), 0
    bought_on = {}          # a buy dated on a split day is already post-split: do not split on a day with a buy
    while len(rows) < n:
        day += timedelta(days=rnd.choice([0, 0, 1, 1, 2, 3]))
        a, inst = rnd.choice(accounts), rnd.choice(INSTRUMENTS)
        n_id += 1
        kind = rnd.random()
        if kind < 0.45 or held[(a, inst)] == 0:
            q = Decimal(rnd.randint(1, 20))
            unit = Decimal(rnd.randint(50, 400)) / 10
            fee = Decimal(rnd.choice([0, 0, 1]))
            rows.append(act(n_id, day, "BUY", account=a, instrument=inst, quantity=q, amount=q * unit + fee, fee=fee, currency="EUR", seq=n_id))
            held[(a, inst)] += q
            bought_on[(a, inst)] = day
        elif kind < 0.85:
            q = Decimal(rnd.randint(1, int(held[(a, inst)])))
            unit = Decimal(rnd.randint(50, 400)) / 10
            rows.append(act(n_id, day, "SELL", account=a, instrument=inst, quantity=q, amount=q * unit, currency="EUR", seq=n_id))
            held[(a, inst)] -= q
        elif kind < 0.9 and splits and bought_on.get((a, inst)) != day:
            ratio = rnd.choice([2, 3])
            rows.append(act(n_id, day, "SPLIT", account=a, instrument=inst, split_ratio=ratio, seq=n_id))
            held[(a, inst)] *= ratio
        elif kind < 0.95:
            rows.append(act(n_id, day, "DIVIDEND", account=a, instrument=inst, amount=rnd.randint(1, 9), currency="EUR", seq=n_id))
        else:
            rows.append(act(n_id, day, "DEPOSIT", account=a, amount=rnd.randint(100, 900), currency="EUR", seq=n_id))
    return rows


def units(res, inst="TST1"):
    return sum(l.quantity_open for l in res.open_lots() if l.instrument == inst)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("seed", range(8))
def test_cost_is_conserved_and_units_never_negative(method, seed):
    rows = random_ledger(seed)
    res = L.replay(rows, config(method=method))
    assert res.issues == ()
    assert all(l.quantity_open >= 0 for l in res.all_lots)
    for inst in INSTRUMENTS:
        bought = sum(a.amount for a in rows if a.type == T.BUY and a.instrument == inst)
        relieved = sum(d.cost_relieved for d in res.disposals if d.instrument == inst)
        remaining = sum(l.cost_total for l in res.open_lots() if l.instrument == inst)
        assert close(bought, relieved + remaining)
        pos_cost = res.state_at("A", res.last_day("A")).positions.get(inst)
        assert close(pos_cost.cost_total if pos_cost else 0, remaining)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("seed", range(5))
def test_method_changes_which_lots_never_units_or_cash(method, seed):
    rows = random_ledger(seed)
    ref = L.replay(rows, config(method="fifo"))
    got = L.replay(rows, config(method=method))
    assert units(got, "TST1") == units(ref, "TST1") and units(got, "TST2") == units(ref, "TST2")
    assert got.state_at("A", got.last_day("A")).cash == ref.state_at("A", ref.last_day("A")).cash
    # what is sold is the same in every method; the total cost basis (relieved + remaining) is too
    assert close(sum(d.proceeds for d in got.disposals), sum(d.proceeds for d in ref.disposals))
    assert close(sum(d.cost_relieved for d in got.disposals) + sum(l.cost_total for l in got.open_lots()),
                 sum(d.cost_relieved for d in ref.disposals) + sum(l.cost_total for l in ref.open_lots()))


@pytest.mark.parametrize("seed", range(6))
def test_alt_figure_is_method_independent(seed):
    rows = random_ledger(seed)
    alts = {m: L.replay(rows, config(method=m)).realised().realised_alt_base for m in METHODS}
    assert max(alts.values()) - min(alts.values()) < TOL
    avg = L.replay(rows, config(method="average"))
    assert close(avg.realised().realised_base, avg.realised().realised_alt_base)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("seed", range(5))
def test_shuffled_input_order_gives_identical_results(method, seed):
    rows = random_ledger(seed)
    ref = L.replay(rows, config(method=method))
    shuffled = rows[:]
    random.Random(seed + 100).shuffle(shuffled)
    got = L.replay(shuffled, config(method=method))
    assert got.all_lots == ref.all_lots and got.disposals == ref.disposals and got.issues == ref.issues


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("seed", range(5))
def test_incremental_by_day_equals_replay_from_scratch(method, seed):
    rows = random_ledger(seed)
    led = L.Ledger(config(method=method))
    by_day = {}
    for a in rows:
        by_day.setdefault(a.day, []).append(a)
    for d in sorted(by_day):
        led.apply_batch(by_day[d])
    inc, full = led.result(), L.replay(rows, config(method=method))
    assert inc.all_lots == full.all_lots and inc.disposals == full.disposals and inc.flows == full.flows


@pytest.mark.parametrize("method", METHODS)
def test_inserting_a_past_activity_equals_a_full_replay(method):
    rows = random_ledger(11)
    extra = act(9999, rows[10].day, "DEPOSIT", amount=77, currency="EUR", seq=9999)
    with_it = L.replay(rows + [extra], config(method=method))
    manual = L.replay(sorted(rows + [extra], key=L.sort_key), config(method=method))
    assert with_it.all_lots == manual.all_lots and with_it.disposals == manual.disposals


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("seed", range(4))
def test_split_is_neutral(method, seed):
    """A split on day D doubles the units held before D and changes neither cost nor cash."""
    rows = random_ledger(seed, splits=False)
    cut = rows[len(rows) // 2].day + timedelta(days=1)
    before = [a for a in rows if a.day < cut]
    base = L.replay(before, config(method=method))
    split = L.replay(before + [act(8000, cut, "SPLIT", instrument="TST2", split_ratio=2, seq=8000)], config(method=method))
    assert units(split, "TST2") == units(base, "TST2") * 2
    assert units(split, "TST1") == units(base, "TST1")
    assert close(sum(l.cost_total for l in split.open_lots()), sum(l.cost_total for l in base.open_lots()))
    assert split.state_at("A", split.last_day("A")).cash == base.state_at("A", base.last_day("A")).cash
    assert split.realised() == base.realised()


@pytest.mark.parametrize("method", METHODS)
def test_reimport_with_fingerprints_adds_nothing(method):
    from finance_agent.native.portfolio.types import with_fingerprints
    rows = random_ledger(3)
    once = with_fingerprints(rows)
    twice = with_fingerprints(random_ledger(3))
    assert [a.fingerprint for a in once] == [a.fingerprint for a in twice]
    seen = set()
    merged = [a for a in once + twice if not (a.fingerprint in seen or seen.add(a.fingerprint))]
    assert len(merged) == len(once)
    assert L.replay(merged, config(method=method)).all_lots == L.replay(once, config(method=method)).all_lots


@pytest.mark.parametrize("seed", range(4))
def test_value_series_is_consistent_with_cash_and_positions(seed):
    rows = random_ledger(seed, n=60)
    res = L.replay(rows, config())
    prices = V.InMemoryPrices([price(i, res.first_day("A") + timedelta(days=k), 10 + (k % 7), "EUR")
                               for i in INSTRUMENTS for k in range(0, 400)])
    for s in V.daily_series(res, "A", prices, end=res.last_day("A") + timedelta(days=3)):
        positions = V.value_positions(res, "A", s.day, prices)
        assert s.positions_value == sum((p.value_base for p in positions if p.value_base is not None), Decimal(0))
        assert s.total_value == s.cash_value + s.positions_value


def test_twenty_thousand_activities_within_budget():
    """Budget: replay of 20,000 activities over 5 accounts under 6 s per method on a loaded 28-thread host (measured about 0.4 s per method idle); a
    daily series of 300 days over one account under 4 s."""
    rows = random_ledger(5, n=20000, splits=False, accounts=("A", "B", "C", "D", "E"))
    assert len(rows) == 20000
    for method in METHODS:
        t0 = time.perf_counter()
        res = L.replay(rows, config(method=method))
        took = time.perf_counter() - t0
        assert res.issues == ()
        assert took < 6.0, f"{method}: {took:.2f}s"
    first = res.first_day("A")
    prices = V.InMemoryPrices([price(i, first + timedelta(days=k), 10 + (k % 7), "EUR") for i in INSTRUMENTS for k in range(0, 320)])
    t0 = time.perf_counter()
    series = V.daily_series(res, "A", prices, end=first + timedelta(days=299))
    assert len(series) == 300 and time.perf_counter() - t0 < 4.0
