# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.14 data: daily-spend heatmap and month waterfall."""
from datetime import date

from finance_agent.plan import charts
from finance_agent.plan.types import PlanTx


def tx(day, cents, cat="food", tipo="uscita", m="M"):
    return PlanTx("i", date.fromisoformat(day), cents, "a", "d", m, cat, tipo)


T = [tx("2026-03-02", -1000), tx("2026-03-02", -500), tx("2026-03-31", -200), tx("2026-02-28", -9999), tx("2026-03-05", 300000, "pay", "entrata"),
     tx("2026-03-06", -40000, "rent"), tx("2026-03-07", -1500, "tv", m="STREAMX"), tx("2026-03-08", -20000, "fund", "investimento")]


def test_daily_spend_totals_days_and_week_start():
    d = charts.daily_spend(T, "2026-03", 1)
    assert len(d["days"]) == 31 and d["days"][1]["spent"] == 1500 and d["days"][1]["count"] == 2
    assert d["first_column"] == 6 and d["max"] == 40000 and d["total"] == 1000 + 500 + 200 + 40000 + 1500
    assert charts.daily_spend(T, "2026-03", 0)["first_column"] == 0        # 1 March 2026 is a Sunday
    assert d["empty_days"] == 31 - 4


def test_waterfall_steps_sum_to_remaining_and_deficit_step():
    w = charts.waterfall(T, "2026-03", ["rent"], ["STREAMX"])
    ids = [s["id"] for s in w["steps"]]
    assert ids[:3] == ["income", "fixed", "recurring"] and ids[-1] == "remaining"
    assert sum(s["cents"] for s in w["steps"][:-1]) == w["remaining"] == 300000 - 40000 - 1500 - 1700 - 20000
    assert w["steps"][1]["cents"] == -40000 and w["steps"][2]["cents"] == -1500 and w["steps"][-2]["cents"] == -20000
    d = charts.waterfall([tx("2026-03-02", -500)], "2026-03")
    assert d["steps"][-1]["id"] == "deficit" and d["steps"][-1]["cents"] == -500


def test_day_movements_golden_vectors_and_cap():
    import json
    import os
    V = json.load(open(os.path.join(os.path.dirname(__file__), "..", "..", "contract", "finance-read-v1", "golden_vectors_plan_b6.json")))
    txs = [PlanTx(i, date.fromisoformat(d), c, "a1", "d " + i, "M", "food", t, "EUR", p) for i, d, c, t, p in V["txs"]]
    for case in V["cases"]:
        r = charts.day_movements(txs, case["day"], {"a1": "Everyday"})
        assert [x["id"] for x in r["items"]] == case["ids"] and r["total"] == case["total"] and r["count"] == case["count"]
        assert all(x["account"] == "Everyday" and x["amount_cents"] > 0 for x in r["items"])
    capped = charts.day_movements(txs, "2026-03-02", limit=1)
    assert len(capped["items"]) == 1 and capped["count"] == 2 and capped["total"] == 1500


def test_day_movements_matches_the_heatmap_cell():
    d = charts.daily_spend(T, "2026-03", 1)
    cell = d["days"][1]
    r = charts.day_movements(T, cell["day"])
    assert r["total"] == cell["spent"] and r["count"] == cell["count"]
