# SPDX-License-Identifier: MPL-2.0
"""Large credits that no confirmed schedule explains are not income until the person reviews them (the cash-flow report). Invented data only."""
import asyncio
from datetime import date

import pytest

from finance_agent import app as appmod
from finance_agent.cashflow import Tx, fold
from finance_agent.plan import cashflow_period as CP
from finance_agent.plan import income_review as IR
from finance_agent.plan import cashflow_report as REP
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan import ops_cashflow, registry  # noqa: F401
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_credit_mark import MemoryCreditMarks
from finance_agent.plan.store_env import MemoryEnvelopeStore
from finance_agent.plan.store_roles import MemoryRoles, RoleRow, Schedule
from finance_agent.plan.store_subs import MemorySubsStore
from finance_agent.plan.types import PlanAccount

BASE = {"today": "2027-01-15", "months": 2, "personal": ["cur"], "fixed": [], "envelopes": [], "set_aside_cents": None, "history_from": "2026-11-01"}
TH = 500000


def run(c):
    return asyncio.run(c)


def row(day, cents, key="", cat="", acc="cur", tipo="entrata", **k):
    return {"day": day, "cents": cents, "account": acc, "key": key, "category": cat, "tipo": tipo, **k}


def cfg(marks=None, streams=(), threshold=TH):
    return {"threshold_cents": threshold, "marks": marks or {}, "confirmed_streams": list(streams)}


def rep(rows, **review):
    return REP.report({**BASE, "rows": rows, "review": cfg(**review)})


def test_the_threshold_defaults_to_5000_and_is_configurable():
    assert IR.threshold_cents({}) == 500000
    assert IR.threshold_cents({"FINANCE_PLAN_INCOME_REVIEW_THRESHOLD": "12000"}) == 1200000
    for bad in ("0", "-5", "abc", "99999999999"):
        assert IR.threshold_cents({"FINANCE_PLAN_INCOME_REVIEW_THRESHOLD": bad}) == 500000


def test_a_large_unexplained_credit_is_reviewed_not_counted_and_the_report_says_so():
    got = rep([row("2026-12-05", 200000, "PAY"), row("2026-12-10", 900000, "BIGONE", id="aaaaaaaaaaaa")])
    dec = got["months"][0]
    assert dec["in_cents"] == 200000 and dec["review_count"] == 1 and dec["review_cents"] == 900000 and dec["kept_cents"] == 200000
    assert got["review"]["count"] == 1 and got["review"]["items"] == [{"id": "aaaaaaaaaaaa", "day": "2026-12-10", "cents": 900000, "account": "cur"}]
    assert got["review"]["note"] == "1 large credit not counted as income until you review it"
    assert got["best_month"]["kept_cents"] == 200000                       # the big credit does not make it the best month


def test_a_credit_below_the_threshold_or_on_a_confirmed_schedule_is_income():
    sid = CP._sid("PAY", "cur")
    got = rep([row("2026-12-05", 499999, "SMALL"), row("2026-12-25", 900000, "PAY")], streams=[sid])
    assert got["months"][0]["in_cents"] == 1399999 and got["review"]["count"] == 0 and got["review"]["note"] == "no large credit waits for a review"
    assert rep([row("2026-12-25", 900000, "PAY")])["months"][0]["in_cents"] == 0           # no confirmed schedule: it waits


def test_an_own_transfer_is_never_income_and_never_reviewed():
    got = rep([row("2026-12-05", 900000, "MOVE", tipo="trasferimento"), row("2026-12-06", -900000, "MOVE", tipo="trasferimento")])
    assert got["months"][0]["in_cents"] == 0 and got["review"]["count"] == 0


def test_the_persons_mark_decides_income_counts_the_rest_never_do():
    rows = [row("2026-12-01", 900000, "A", id="a" * 12), row("2026-12-02", 800000, "B", id="b" * 12), row("2026-12-03", 700000, "C", id="c" * 12), row("2026-12-04", 600000, "D", id="d" * 12)]
    got = rep(rows, marks={"a" * 12: "income", "b" * 12: "loan", "c" * 12: "sale_proceeds"})
    dec = got["months"][0]
    assert dec["in_cents"] == 900000 and dec["review_count"] == 1 and got["review"]["items"][0]["id"] == "d" * 12
    assert rep([row("2026-12-01", 100, "TINY", id="e" * 12)], marks={"e" * 12: "own_money"})["months"][0]["in_cents"] == 0       # even a small one: they said so


def test_a_mortgage_disbursement_is_never_income_even_marked_by_nobody():
    for text in ("MORTGAGE DISBURSEMENT REF 1", "EROGAZIONE MUTUO N 55", "DEBLOCAGE DE FONDS PRET IMMOBILIER", "LOAN PROCEEDS"):
        assert IR.hint(fold(text)) == "loan", text
    got = rep([row("2026-12-05", 25000000, "X", hint=IR.hint(fold("MORTGAGE DISBURSEMENT REF 1")), id="f" * 12)])
    m = got["months"][0]
    assert m["in_cents"] == 0 and m["review_count"] == 0 and got["review"]["count"] == 0 and m["kept_cents"] == 0          # neither income nor a review item
    assert rep([row("2026-12-05", 25000000, "X", hint="loan", id="f" * 12)], marks={"f" * 12: "income"})["months"][0]["in_cents"] == 25000000   # the person may overrule


def test_the_proceeds_of_a_sale_are_never_income():
    for text in ("SALE PROCEEDS APARTMENT", "VENDITA IMMOBILE ATTO 7", "PRODUIT DE LA VENTE", "VENTE IMMEUBLE"):
        assert IR.hint(fold(text)) == "sale", text
    assert rep([row("2026-12-05", 30000000, "X", hint="sale")])["months"][0]["in_cents"] == 0


def test_a_refund_nets_against_spending_and_is_not_income():
    rows = [row("2026-12-02", -30000, "SHOP", "dining", tipo="uscita"), row("2026-12-03", -20000, "OTHER", tipo="uscita"),
            row("2026-12-09", 12000, "SHOP", "Rimborsi carta"), row("2026-12-10", 3000, "X", hint="refund")]
    got = REP.report({**BASE, "envelopes": [{"id": "e1", "name": "Dining", "categories": ["dining"]}], "rows": rows, "review": cfg()})
    m = got["months"][0]
    assert m["in_cents"] == 0 and m["spending_cents"] == 35000 and m["refunds_cents"] == 15000 and m["kept_cents"] == -35000
    assert sum(p["cents"] for p in m["by_envelope"]) == m["bills_cents"] + m["spending_cents"]                              # the envelopes still add up


def test_the_review_is_off_when_the_report_is_not_given_one():
    old = REP.report({**BASE, "rows": [row("2026-12-10", 900000, "BIG")]})
    assert old["months"][0]["in_cents"] == 900000 and "review" not in old and "review_count" not in old["months"][0]


def test_a_bad_review_block_is_refused():
    for bad in ({"threshold_cents": 0}, {"threshold_cents": 5, "marks": {"x": "gift"}}, {"threshold_cents": 5, "extra": 1}):
        with pytest.raises(ValueError):
            REP.report({**BASE, "rows": [], "review": bad})


# ── the person's action ─────────────────────────────────────────────────────

def ctx():
    c = Ctx({"credit_mark": MemoryCreditMarks(), "settings": MemorySettings()}, actor="person")
    return c


def test_mark_as_income_loan_sale_or_own_money_then_take_it_back():
    c, op = ctx(), registry.OPS["credit_mark"]
    a = op.validate({"tx": "a" * 12, "label": "loan"})
    pre = run(op.prepare(c, "alice", a))
    assert "not income" in pre.preview
    assert run(op.execute(c, "alice", {**a, "rev": pre.rev})).startswith("Done")
    assert run(c._stores["credit_mark"].marks("alice")) == {"a" * 12: "loan"} and run(c._stores["credit_mark"].marks("bob")) == {}
    assert run(op.execute(c, "alice", a)) == "It was already like that."
    with pytest.raises(StaleRequest):
        run(op.execute(c, "alice", {**a, "label": "income", "rev": pre.rev}))
    gone = op.validate({"tx": "a" * 12, "label": None})
    assert run(op.execute(c, "alice", gone)).startswith("Done") and run(c._stores["credit_mark"].marks("alice")) == {}
    for bad in ({"tx": "zz", "label": "loan"}, {"tx": "a" * 12, "label": "gift"}, {"tx": "a" * 12, "label": "loan", "x": 1}):
        with pytest.raises(OpError):
            op.validate(bad)


# ── the route, end to end ───────────────────────────────────────────────────

ENV = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_PLAN": "1", "FINANCE_PLAN_ENVELOPES": "1",
       "FINANCE_PLAN_CASHFLOW_ROLES": "1"}
P = "/app/view/v1"
TODAY = date(2027, 1, 15)


def tx(day, amount, desc, cat="", acc="cur", tipo="entrata"):
    return Tx(date=date.fromisoformat(day), amount=amount, account=acc, desc=desc, source="bank", merchant=desc, categoria=cat, tipo=tipo)


@pytest.fixture
def rp(client, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan import loaders
    st = appmod.app.state
    roles, marks = MemoryRoles(), MemoryCreditMarks()
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_subs", MemorySubsStore()), ("plan_env", MemoryEnvelopeStore()), ("plan_roles", roles),
                 ("plan_credit_mark", marks)):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)
    run(roles.replace_roles("alice", "cur", [RoleRow("cur", "income"), RoleRow("cur", "spending")]))
    rows = [tx("2026-12-25", 2000.0, "SALARY"), tx("2026-12-10", 250000.0, "MORTGAGE DISBURSEMENT REF 9"), tx("2026-12-11", 9000.0, "UNKNOWN SENDER"),
            tx("2026-12-12", -40.0, "SHOP", tipo="uscita")]

    async def load(request, who, a, b, **k):
        return rows, {}, {}

    async def accts(request, person):
        return {"cur": PlanAccount("cur", "Current", "bank")}
    monkeypatch.setattr(appmod, "_load_txs", load)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY)
    monkeypatch.setattr(loaders, "accounts_of", accts)
    yield client, st, marks
    for k in ("native_store", "plan_settings", "plan_subs", "plan_env", "plan_roles", "plan_credit_mark"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def get(c):
    return c.get(P + "/cashflow/report?months=2")


def test_the_route_counts_the_loan_nowhere_and_lists_the_unknown_large_credit(rp):
    c, st, marks = rp
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    r = get(c)
    assert r.status_code == 200, r.text
    d = r.json()
    dec = d["months"][0]
    assert dec["in_cents"] == 200000 and dec["review_count"] == 1 and d["review"]["count"] == 1
    assert d["review"]["note"].startswith("1 large credit not counted")
    tid = d["review"]["items"][0]["id"]
    run(marks.set("alice", tid, "own_money"))
    d2 = get(c).json()
    assert d2["review"]["count"] == 0 and d2["months"][0]["in_cents"] == 200000


# ── the older paths (cashflow.monthly / totals, the cash-flow screen) ───────────────────────────────────────────

from finance_agent import cashflow  # noqa: E402
from finance_agent.plan import income_review_read as IRR  # noqa: E402


def _txs():
    return [tx("2026-12-25", 2000.0, "SALARY"), tx("2026-12-10", 250000.0, "MORTGAGE DISBURSEMENT REF 9"), tx("2026-12-11", 9000.0, "UNKNOWN SENDER"),
            tx("2026-12-12", -300.0, "SHOP", tipo="uscita"), tx("2026-12-13", 40.0, "SHOP", "Rimborsi carta"), tx("2026-12-14", 4000.0, "MOVE", tipo="trasferimento")]


class _Req:
    class app:
        class state:
            pass


def test_the_older_totals_do_not_count_review_loan_or_refund_credits_as_income(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_INCOME", "1")
    st = _Req.app.state
    st.plan_credit_mark, st.plan_credit_mark_ready = MemoryCreditMarks(), True
    st.plan_roles, st.plan_roles_ready = MemoryRoles(), True
    plain = cashflow.totals(_txs())
    assert plain["entrate"] == 2000.0 + 250000.0 + 9000.0 + 40.0                     # before: everything counted
    out, waiting = run(IRR.review_txs(_Req, "alice", _txs()))
    t = cashflow.totals(out)
    assert waiting == 1 and t["entrate"] == 2000.0 and t["uscite"] == 260.0 and t["trasferimenti"] == 4000.0
    assert IRR.note(1) == "1 large credit not counted as income until you review it." and IRR.note(0) == ""
    m = cashflow.monthly(out, "2026-12", "2026-12")[0]
    assert m["entrate"] == 2000.0 and abs(m["tasso_risparmio"] - 0.87) < 1e-9
    # the person's mark counts the unknown one
    tid = __import__("finance_agent.plan.types", fromlist=["x"]).tx_ids(_txs())[2]
    run(st.plan_credit_mark.set("alice", tid, "income"))
    assert cashflow.totals(run(IRR.review_txs(_Req, "alice", _txs()))[0])["entrate"] == 11000.0
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_INCOME", "")
    assert run(IRR.review_txs(_Req, "alice", _txs())) == (_txs(), 0)                  # flag off: untouched
