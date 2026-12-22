# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.13 B5: the formula term by term, every verdict boundary, stale feed, steps table equals the numbers, read-only."""
import inspect
import json
import os
from datetime import date

import pytest

from finance_agent.plan import afford as af

V = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "contract", "finance-read-v1", "golden_vectors_plan_b5.json")))
T = date.fromisoformat(V["today"])


def base(**kw):
    d = dict(today=T, amount=1000, liquidity=V["liquidity"], buffer=V["buffer"], feeds=[af.Feed("main", T)],
             due=[af.DueItem(date.fromisoformat(i["next_due"]), i["cents"]) for i in V["due"]])
    d.update(kw)
    return af.AffordInputs(**d)


def step(r, term):
    return next(s["cents"] for s in r["steps"] if s["term"] == term)


@pytest.mark.parametrize("c", V["cases"], ids=lambda c: f"{c['amount']}-{c['verdict']}")
def test_vectors_and_steps_equal_the_verdict(c):
    r = af.afford(base(amount=c["amount"]))
    assert (r["verdict"], r["after"]) == (c["verdict"], c["after"])
    assert step(r, "after") == c["after"] == step(r, "safe") + step(r, "X")
    assert r["safe_to_spend"] == 78500 and r["horizon"] == "2026-03-31"
    assert sum(step(r, k) for k in "LBRECV" if any(s["term"] == k for s in r["steps"])) == 78500


def test_inside_and_outside_the_horizon_and_charged_items():
    far = af.DueItem(date(2026, 4, 5), 9999)
    done = af.DueItem(date(2026, 3, 15), 700, charged_this_cycle=True)
    maybe = af.DueItem(date(2026, 3, 16), 700, state="candidate")
    assert step(af.afford(base(due=list(base().due) + [far, done, maybe])), "R") == -1500


def test_horizon_from_income_with_the_7_day_floor_and_a_future_date():
    inc = af.DueItem(date(2026, 3, 12), 200000, direction="in")
    assert af.horizon(T, [inc])[0] == date(2026, 3, 17)                   # income in 2 days -> floor of 7
    inc2 = af.DueItem(date(2026, 3, 25), 200000, direction="in")
    assert af.horizon(T, [inc2]) == (date(2026, 3, 25), "next expected income")
    assert af.horizon(T, [inc2], date(2026, 5, 1))[0] == date(2026, 5, 1)
    r = af.afford(base(due=list(base().due) + [inc2], with_income=True))
    assert step(r, "I") == 200000                                  # the income lands ON the horizon day: counted
    assert any(s["term"] == "I" for s in r["steps"])


def test_income_is_assumed_off_by_default():
    inc = af.DueItem(date(2026, 3, 25), 200000, direction="in")
    r = af.afford(base(due=list(base().due) + [inc]))
    assert not any(s["term"] == "I" for s in r["steps"]) and "not counted" in r["assumptions"][0]


def test_envelope_commitments_variable_and_double_count():
    envs = [af.AfEnvelope("r", "Rent", "fixed", False, 80000, 0, 80000), af.AfEnvelope("g", "Gym", "flexible", True, 3000, 0, 3000),
            af.AfEnvelope("f", "Food", "flexible", False, 30000, 1000, 40000), af.AfEnvelope("u", "Pot", "system", False, 0, 0)]
    due = list(base().due) + [af.DueItem(date(2026, 3, 20), 3000, envelope_id="g")]
    r = af.afford(base(envelopes=envs, due=due, amount=1))
    assert step(r, "E") == -(80000 + 0)                  # Gym's 3000 is already in R: counted once
    assert step(r, "R") == -(1500 + 3000)
    assert step(r, "V") == -min(30000, 1000 * 21)         # 21 days to 31 March
    off = af.afford(base(envelopes=envs, due=due, amount=1, include_variable=False))
    assert step(off, "V") == 0


def test_reserve_shown_not_counted_unless_asked_and_foreign_flagged():
    r = af.afford(base(reserve=50000, foreign=["USD"]))
    assert step(r, "L") == 100000 and any("Reserve" in n for n in r["notices"]) and "USD" in " ".join(r["assumptions"])
    assert step(af.afford(base(reserve=50000, include_reserve=True)), "L") == 150000


def test_stale_feed_is_the_first_notice_and_no_balance_is_unknown_not_zero():
    r = af.afford(base(feeds=[af.Feed("main", date(2026, 3, 1)), af.Feed("old", None)]))
    assert r["notices"][0].startswith("Some data is older") and r["stale"] == ["main", "old"]
    u = af.afford(base(liquidity=None))
    assert u["verdict"] == "unknown" and u["steps"] == [] and u["after"] is None and u["missing"]


def test_envelope_clause_and_zero_buffer():
    e = af.AfEnvelope("f", "Food", "flexible", False, 30000, 0, 40000)
    r = af.afford(base(envelopes=[e], envelope_id="f", amount=5000))
    assert "from 300.00 to 250.00 (you set 400.00)" in r["text"]
    assert af.afford(base(buffer=0, amount=1))["verdict"] == "room"


def test_it_is_read_only_by_construction():
    assert list(inspect.signature(af.afford).parameters) == ["x"]
    names = {f for f in af.AffordInputs.__dataclass_fields__}
    assert not [n for n in names if "store" in n or "write" in n]


def test_essential_month_excludes_transport_and_falls_back_to_all():
    from finance_agent.plan.read_afford import essential_month, is_essential
    from finance_agent.plan.types import PlanTx
    assert is_essential("Groceries") and is_essential("Affitto") and not is_essential("Transport") and not is_essential("Trasporti")
    today = date(2026, 12, 16)

    def tx(i, m, cents, cat):
        return PlanTx(id=i, day=date(2026, m, 10), cents=cents, account="a", category=cat, tipo="uscita")
    rows = [tx(f"{m}g", m, -50000, "Groceries") for m in (9, 10, 11)] + [tx(f"{m}t", m, -30000, "Trasporti") for m in (9, 10, 11)]
    assert essential_month(rows, today) == 50000
    assert essential_month([t for t in rows if t.category == "Trasporti"], today) == 30000
