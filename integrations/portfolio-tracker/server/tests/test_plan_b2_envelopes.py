# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.13 B2: limits, rollover, pace, projection, suggestions (invented data, golden vectors)."""
import json
import os
from datetime import date

import pytest

from finance_agent.plan import envelopes as ev
from finance_agent.plan.types import PlanTx

V = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "contract", "finance-read-v1", "golden_vectors_plan_b2.json")))
TODAY = date.fromisoformat(V["today"])


def tx(day, cents, cat="food", tipo="uscita", i=[0]):
    i[0] += 1
    return PlanTx(f"t{i[0]}", date.fromisoformat(day), cents, "a1", "x", "M", cat, tipo)


def txs():
    return [tx(f"{m}-05", -c) for m, c in V["spend"].items()]


@pytest.mark.parametrize("case", V["cases"], ids=lambda c: c["name"])
def test_vectors(case):
    e = ev.EnvDef("1", "Food", ("food",), V["target"], rollover=case["rollover"], cap_cents=case["cap"])
    r = ev.month_view([e], txs(), "2026-03", TODAY)[1]
    assert (r.carried_in, r.available, r.pace, r.projected) == (case["carried_in"], case["available"], case["pace"], case["projected"])


def test_closing_twice_is_the_same_and_past_target_edit_only_moves_the_chain_after():
    e = ev.EnvDef("1", "Food", ("food",), 40000, rollover="carry")
    a = ev.month_view([e], txs(), "2026-03", TODAY)
    assert a == ev.month_view([e], txs(), "2026-03", TODAY)
    feb_before = ev.month_view([e], txs(), "2026-02", TODAY)[1]
    jan_before = ev.month_view([e], txs(), "2026-01", TODAY)[1]
    ov = {"1": {"2026-02": 50000}}
    assert ev.month_view([e], txs(), "2026-01", TODAY, ov)[1] == jan_before          # before the edit: untouched
    assert ev.month_view([e], txs(), "2026-02", TODAY, ov)[1].available == feb_before.available + 10000
    assert ev.month_view([e], txs(), "2026-03", TODAY, ov)[1].carried_in == 20000


def test_refund_reduces_spent_and_pot_comes_first_and_holds_the_rest():
    e = ev.EnvDef("1", "Food", ("food",), 40000)
    rows = ev.month_view([e], [tx("2026-03-02", -10000), tx("2026-03-03", 2500), tx("2026-03-04", -700, "misc")], "2026-03", TODAY)
    assert [r.id for r in rows] == [ev.POT_ID, "1"] and rows[0].kind == "system"
    assert rows[1].spent == 7500 and rows[0].spent == 700


def test_a_category_in_two_envelopes_is_refused_but_archived_may_share():
    a = ev.EnvDef("1", "Food", ("food",), 100)
    with pytest.raises(ValueError):
        ev.check_categories([a], ev.EnvDef("2", "Eating", ("food", "x"), 100))
    ev.check_categories([ev.EnvDef("1", "Food", ("food",), 100, archived=True)], ev.EnvDef("2", "Eating", ("food",), 100))


def test_suggestions_use_three_full_months_never_the_partial_one():
    t = [tx("2026-02-03", -42000), tx("2026-01-03", -40000), tx("2025-12-03", -44000), tx("2026-03-02", -999999)]
    s = ev.suggest_limits(t, TODAY)
    assert s == [{"category": "food", "suggested": 42000, "current": None}]


def test_future_month_has_no_elapsed_share_and_past_month_projects_its_spend():
    e = ev.EnvDef("1", "Food", ("food",), 40000)
    assert ev.month_view([e], txs(), "2026-02", TODAY)[1].projected == 20000
    assert ev.month_view([e], txs(), "2026-04", TODAY)[1].pace == -0.0
