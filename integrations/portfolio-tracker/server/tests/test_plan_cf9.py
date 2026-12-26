# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF9 (docs/dev/eri-finance-cashflow.md 17, 18, 19): the monthly report and the best month. The aggregation held to the golden kind `cf_report`, hand-checked
months, the rules that keep a wrong number out (transfers, investments, pending rows, other accounts, the current month, a month the history does not cover), the property that
every number is a sum of cents, and the hidden route end to end. Invented data only."""
import asyncio
import json
import random
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_report as REP
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_env import MemoryEnvelopeStore
from finance_agent.plan.store_roles import MemoryRoles, RoleRow
from finance_agent.plan.store_subs import Item, MemorySubsStore
from finance_agent.plan.envelopes import EnvDef
from finance_agent.cashflow import Tx
from finance_agent.plan.types import PlanAccount

GOLDEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "cases.jsonl"
CASES = [c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "cf_report"]
P = "/app/view/v1"
TODAY = date(2027, 1, 15)


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_report_is_what_the_golden_file_says(case):
    p = case["request"]["params"]
    if case["expect"].get("error"):
        with pytest.raises(ValueError):
            REP.report(p)
        return
    assert REP.report(p) == case["expect"]


def row(day, cents, key="", cat="", acc="cur", tipo="uscita", **k):
    return {"day": day, "cents": cents, "account": acc, "key": key, "category": cat, "tipo": tipo, **k}


BASE = {"today": "2027-01-15", "months": 3, "personal": ["cur"], "fixed": [{"key": "RENT", "account": "cur"}], "envelopes": [{"id": "e1", "name": "Dining", "categories": ["dining"]}],
        "set_aside_cents": 7000, "history_from": "2026-11-01"}


def test_a_hand_checked_month_in_bills_spending_kept_and_the_share():
    got = REP.report({**BASE, "months": 2, "today": "2026-12-20", "rows": [row("2026-11-25", 200000, "PAY", tipo="entrata"), row("2026-11-01", -90000, "RENT"), row("2026-11-08", -12000, "SHOP", "dining"),
                                                                             row("2026-11-09", -3000, "MISC")]})
    nov = got["months"][0]
    assert (nov["month"], nov["full"], nov["in_cents"], nov["bills_cents"], nov["spending_cents"], nov["kept_cents"], nov["recurring_share_bp"]) == ("2026-11", True, 200000, 90000, 15000, 95000, 4500)
    assert nov["set_aside_cents"] is None and got["months"][1]["set_aside_cents"] == 7000 and got["months"][1]["current"] is True                       # the set-aside is a plan: current month only
    assert [(p["id"], p["cents"]) for p in nov["by_envelope"]] == [("_uncategorised", 93000), ("e1", 12000)]                                           # the uncategorised part first
    assert got["best_month"] == {"month": "2026-11", "kept_cents": 95000} and got["donut"]["total_cents"] == 105000 and got["donut"]["parts"][0]["share_bp"] == 8857


def test_what_is_not_income_or_spending_stays_out_and_the_set_aside_is_not_in_kept():
    rs = [row("2026-12-05", 100000, "PAY", tipo="entrata"), row("2026-12-06", -40000, "MOVE", tipo="trasferimento"), row("2026-12-07", 40000, "MOVE", tipo="trasferimento"),
          row("2026-12-08", -99999, "ETF", tipo="investimento"), row("2026-12-09", -5000, "SHOP", pending=True), row("2026-12-10", -777, "SHOP", acc="hh"), row("2026-12-11", -2000, "SHOP")]
    got = REP.report({**BASE, "months": 1, "today": "2026-12-20", "rows": rs})
    m = got["months"][0]
    assert (m["in_cents"], m["bills_cents"], m["spending_cents"], m["kept_cents"], m["set_aside_cents"]) == (100000, 0, 2000, 98000, 7000)               # 70.00 set aside is shown, never taken from kept


def test_the_current_month_and_an_uncovered_month_never_win_and_a_tie_goes_to_the_latest():
    rs = [row("2026-11-25", 1000, "PAY", tipo="entrata"), row("2026-12-25", 1000, "PAY", tipo="entrata"), row("2027-01-02", 9999999, "PAY", tipo="entrata")]
    got = REP.report({**BASE, "rows": rs})
    assert got["best_month"] == {"month": "2026-12", "kept_cents": 1000} and [m["full"] for m in got["months"]] == [True, True, False]
    assert REP.report({**BASE, "history_from": "2026-12-01", "rows": rs})["best_month"] == {"month": "2026-12", "kept_cents": 1000}                  # November is before the history: not full
    assert REP.report({**BASE, "history_from": "2026-12-15", "rows": rs})["best_month"] is None                                                       # December is only partly covered too
    assert REP.report({**BASE, "history_from": None, "rows": rs})["best_month"] is None and REP.report({**BASE, "rows": []})["best_month"] is None


def test_every_number_is_a_sum_of_cents_and_kept_is_in_minus_bills_minus_spending():
    rng = random.Random(3)
    for _ in range(100):
        rs = [row(f"{rng.choice(['2026-11', '2026-12', '2027-01'])}-{rng.randint(1, 14):02d}", rng.randint(-50000, 80000), rng.choice(["RENT", "SHOP", "PAY", ""]), rng.choice(["dining", "x", ""]),
               rng.choice(["cur", "cur", "hh"]), rng.choice(["uscita", "entrata", "trasferimento", "investimento", ""]), pending=rng.random() < 0.1) for _ in range(rng.randint(0, 40))]
        got = REP.report({**BASE, "rows": rs})
        for m in got["months"]:
            assert m["kept_cents"] == m["in_cents"] - m["bills_cents"] - m["spending_cents"] and sum(p["cents"] for p in m["by_envelope"]) == m["bills_cents"] + m["spending_cents"]
        assert got["donut"]["total_cents"] == sum(m["bills_cents"] + m["spending_cents"] for m in got["months"]) == sum(p["cents"] for p in got["donut"]["parts"])
        assert [t["cents"] for t in got["trend"]["kept"]] == [m["kept_cents"] for m in got["months"]]
        assert got == REP.report({**BASE, "rows": list(reversed(rs))})                                                                           # the order of the rows is irrelevant


# ── the route ───────────────────────────────────────────────────────────────

ENV = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_PLAN": "1", "FINANCE_PLAN_ENVELOPES": "1"}


def tx(day, amount, desc, cat="", acc="cur", tipo="uscita"):
    return Tx(date=date.fromisoformat(day), amount=amount, account=acc, desc=desc, source="bank", merchant=desc, categoria=cat, tipo=tipo)


def bank():
    rows = []
    for m, k in (("2026-11", 0), ("2026-12", 1)):
        rows += [tx(f"{m}-25", 2000.0 + 100 * k, "SALARY", tipo="entrata"), tx(f"{m}-01", -900.0, "RENTLAND"), tx(f"{m}-08", -120.0, "BISTRO", "dining"), tx(f"{m}-12", -500.0, "MOVE", tipo="trasferimento", acc="cur"),
                 tx(f"{m}-13", 500.0, "MOVE", tipo="trasferimento", acc="sav"), tx(f"{m}-14", -7.5, "KIOSK")]
    rows += [tx("2027-01-02", -900.0, "RENTLAND")]
    return rows


@pytest.fixture
def rp(client, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan import loaders
    st = appmod.app.state
    items, env, roles = MemorySubsStore(), MemoryEnvelopeStore(), MemoryRoles()
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_subs", items), ("plan_env", env), ("plan_roles", roles)):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)
    run(items.put_item("alice", Item(sid="aaaaaaaaaaaa", person="alice", key="RENTLAND", account="cur", cadence="monthly", direction="out", state="active", user_label="Rent", flags={},
                                     origin="detected", last_amount=900.0, first_seen="2026-06-01", last_seen="2027-01-01", next_due="2027-02-01")))
    run(env.save("alice", EnvDef("", "Dining", ("dining",), 15000, "flexible")))
    for acc, r in (("cur", ["income", "spending"]), ("sav", ["savings"])):
        run(roles.replace_roles("alice", acc, [RoleRow(acc, x) for x in r]))

    async def load(request, who, a, b, **k):
        return bank(), {}, {}

    async def accts(request, person):
        return {a: PlanAccount(a, n, k) for a, n, k in (("cur", "Current", "bank"), ("sav", "Savings", "savings"))}
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ROLES", "1")
    monkeypatch.setattr(appmod, "_load_txs", load)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY)
    monkeypatch.setattr(loaders, "accounts_of", accts)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_subs", "plan_env", "plan_roles"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def test_the_route_is_hidden_until_the_part_the_person_and_the_switch_are_on(rp, monkeypatch):
    c, _ = rp
    assert c.get(P + "/cashflow/report").status_code == 404
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/report").status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    assert c.get(P + "/cashflow/report").status_code == 200
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_PLAN")
    assert c.get(P + "/cashflow/report").status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_PLAN", "1")
    assert c.get(P + "/cashflow/report?months=0").status_code == 422 and c.get(P + "/cashflow/report?months=25").status_code == 422
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_route_end_to_end_transfers_out_bills_from_the_recurring_item_and_the_best_month(rp):
    c, st = rp
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    got = c.get(P + "/cashflow/report?months=3").json()
    assert got["capability"] == "cashflow" and got["unit"] == "cents" and got["estimate"] is False and [m["month"] for m in got["months"]] == ["2026-11", "2026-12", "2027-01"]
    nov, dec, jan = got["months"]
    assert (nov["in_cents"], nov["bills_cents"], nov["spending_cents"], nov["kept_cents"]) == (200000, 90000, 12750, 97250)                          # the transfer pair is neither income nor spending
    assert dec["in_cents"] == 210000 and dec["kept_cents"] == 107250 and jan["current"] is True and jan["full"] is False and jan["bills_cents"] == 90000
    assert got["best_month"] == {"month": "2026-12", "kept_cents": 107250}
    assert [p["id"] for p in nov["by_envelope"]][0] == "_uncategorised" and {p["name"] for p in got["donut"]["parts"]} == {"uncategorised", "Dining"}
    assert dec["recurring_share_bp"] == 4286 and got["trend"]["kept"][1] == {"month": "2026-12", "cents": 107250}
    assert c.get(P + "/cashflow/report", headers={"X-Brain-User": "bob"}).status_code == 404
