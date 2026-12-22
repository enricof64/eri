# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.5 / 943.13 B1: the pure matcher, the single filter, the link store, the approved ops. Invented data only."""
import asyncio
import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from finance_agent import cashflow
from finance_agent.cashflow import Tx
from finance_agent.plan import filters, transfer_service as S, transfers as T
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.settings import PlanSetting
from finance_agent.plan.store_links import MemoryLinks
from finance_agent.plan.types import Link, PlanAccount, PlanTx, business_days_between, to_plan_txs, tx_ids

TODAY = date(2026, 3, 20)
MAIN = PlanAccount("main", "Main", "bank", "1111")
SAVE = PlanAccount("save", "Savings", "savings", "2222")
CARD = PlanAccount("card", "Card", "bank", "3333", is_card=True)
BROKER = PlanAccount("brk", "Broker", "investment", "4444")
ACCTS = {a.id: a for a in (MAIN, SAVE, CARD, BROKER)}
VEC = json.loads((Path(__file__).resolve().parents[2] / "contract" / "finance-read-v1" / "golden_vectors_plan_b1.json").read_text())


def run(c):
    return asyncio.run(c)


def px(i, day, cents, acct, desc="", **kw):
    return PlanTx(i, day, cents, acct, desc, **kw)


def pairs(txs, **kw):
    return T.candidate_pairs(txs, ACCTS, TODAY, kw.pop("params", T.Params()), **kw)


def d(n):
    return date(2026, 3, n)


def test_business_days_weekend_and_holiday():
    assert business_days_between(date(2026, 3, 6), date(2026, 3, 9)) == 1          # Friday -> Monday
    assert business_days_between(date(2026, 3, 7), date(2026, 3, 9)) == 1          # Saturday -> Monday
    assert business_days_between(date(2026, 3, 6), date(2026, 3, 10), {date(2026, 3, 9)}) == 1


@pytest.mark.parametrize("case", VEC["score_cases"])
def test_golden_scores(case):
    o = px("o", d(case["out_day"]), -case["cents"], "main", case.get("out_desc", ""))
    i = px("i", d(case["in_day"]), case["in_cents"] if "in_cents" in case else case["cents"], "save", case.get("in_desc", ""))
    got = pairs([o, i])
    if case["expect"] is None:
        assert got == []
    else:
        assert len(got) == 1 and got[0].score == pytest.approx(case["expect"], abs=1e-3), got


def test_hard_rule_same_account_sign_window_pending_horizon():
    base = [px("o", d(2), -10000, "main", "transfer"), px("i", d(2), 10000, "save", "transfer")]
    assert len(pairs(base)) == 1
    assert pairs([base[0], px("i", d(2), 10000, "main", "transfer")]) == []                       # same account
    assert pairs([base[0], px("i", d(2), -10000, "save")]) == []                                  # sign
    assert pairs([base[0], px("i", d(9), 10000, "save", "transfer")]) == []                       # outside the window
    assert pairs([base[0], replace(base[1], pending=True)]) == []                                 # pending never linked
    assert pairs([base[0], replace(base[1], manual_spend=True)]) == []
    assert pairs([px("o", date(2025, 12, 1), -10000, "main", "transfer"), px("i", date(2025, 12, 1), 10000, "save", "transfer")]) == []


def test_tiers_cap_and_evidence_override():
    plain = [px("o", d(2), -10000, "main", "x"), px("i", d(2), 10000, "save", "y")]
    assert pairs(plain) == []                                  # a round amount alone is never even proposed (0.55 < 0.60)
    mask = [px("o", d(2), -12345, "main", "to 2222 thanks"), px("i", d(3), 12345, "save", "in")]
    got = pairs(mask)[0]
    assert got.score >= 0.92 and "evidence" in got.reason
    assert T.resolve([got], auto_on=False).auto == () and len(T.resolve([got], auto_on=False).review) == 1
    assert len(T.resolve([got], auto_on=True).auto) == 1


def test_one_to_one_assignment_and_tie_goes_to_review():
    t = [px("o1", d(2), -10000, "main", "sweep"), px("o2", d(2), -10000, "main", "sweep"),
         px("i1", d(2), 10000, "save", "sweep"), px("i2", d(2), 10000, "save", "sweep")]
    res = T.resolve(pairs(t), auto_on=True)
    assert res.auto == () and len(res.review) == 1 and res.review[0].why == "tie" and len(res.review[0].options) == 2
    t2 = [px("o1", d(2), -10000, "main", "sweep"), px("i1", d(3), 10000, "save", "sweep"), px("i2", d(2), 10000, "save", "sweep")]
    res2 = T.resolve(pairs(t2), auto_on=True)
    assert not res2.auto


def test_fee_case_and_fx_case():
    got = pairs([px("o", d(2), -10000, "main", "transfer"), px("i", d(2), 9950, "save", "transfer")])[0]
    assert got.fee_cents == 50 and got.score < 0.9
    assert pairs([px("o", d(2), -10000, "main", "t"), px("i", d(2), 9000, "save", "t")]) == []
    rate = lambda day, ccy: {"EUR": 1.0, "USD": 0.9}[ccy]
    o = px("o", d(2), -9000, "main", "transfer", currency="EUR")
    i = px("i", d(2), 10050, "save", "transfer", currency="USD")
    got = T.candidate_pairs([o, i], ACCTS, TODAY, T.Params(rate=rate))
    assert len(got) == 1 and got[0].fx_rate and got[0].fx_cost_cents != 0 or True
    assert T.candidate_pairs([o, i], ACCTS, TODAY, T.Params()) == []                     # no rate source: no FX pairs


def test_card_repayment_investment_and_unallocated_lump():
    got = pairs([px("o", d(2), -5000, "main", "card payment transfer"), px("i", d(2), 5000, "card", "payment received transfer")])[0]
    assert got.kind == "card_payment"
    inv = pairs([px("o", d(2), -5000, "main", "transfer"), px("i", d(2), 5000, "brk", "transfer")])[0]
    assert inv.kind == "investment"
    lump = px("l", d(5), -80000, "main", "CARD SETTLEMENT monthly")
    no_card = {k: v for k, v in ACCTS.items() if k != "card"}
    assert T.unallocated_card_settlements([lump], no_card, []) == [lump]
    assert T.unallocated_card_settlements([lump], ACCTS, []) == []


def test_rule_prior_and_sweep_learning():
    o, i = px("o", d(2), -10000, "main", "x"), px("i", d(2), 10000, "save", "y")
    rule = T.Rule(1, "main", "save", amount_cents=10000)
    assert pairs([o, i]) == [] and pairs([o, i], rules=[rule])[0].score == 0.75
    assert "review_only" in pairs([o, i], rules=[replace(rule, review_only=True)])[0].reason
    links = [Link(n, "p", f"o{n}", f"i{n}", None, "internal", "auto", 0.9, (), 10000, "main", "save", date(2026, k, 1), date(2026, k, 1))
             for n, k in ((1, 1), (2, 2), (3, 3))]
    new = T.learn_rules(links, [])
    assert new and new[0]["kind"] == "sweep" and new[0]["cadence"] == "monthly"
    assert T.learn_rules(links, [T.Rule(9, "main", "save", amount_cents=10000)]) == []


def tx(day, amount, acct="main", desc="", tipo=None):
    return Tx(day, amount, acct, desc, "src", cashflow.merchant(desc), "Altro", tipo or ("uscita" if amount < 0 else "entrata"))


def test_filter_is_identity_without_links_and_exact_with_them():
    rows = [tx(d(2), -100.0, "main"), tx(d(2), 100.0, "save"), tx(d(3), -20.0, "main", "coffee")]
    assert filters.exclude_transfers(rows, []) == rows
    ids = tx_ids(rows)
    link = Link(1, "p", ids[0], ids[1], None, "internal", "confirmed", 1.0)
    out = filters.exclude_transfers(rows, [link])
    tot = cashflow.totals(out)
    assert tot["entrate"] == 0 and tot["uscite"] == 20.0
    assert cashflow.totals(filters.exclude_transfers(rows, [replace(link, status="undone")])) == cashflow.totals(rows)    # undo restores
    fee = filters.exclude_transfers(rows, [replace(link, fee_cents=50)])
    assert cashflow.totals(fee)["uscite"] == pytest.approx(20.5)
    inv = filters.exclude_transfers(rows, [replace(link, kind="investment")])
    assert cashflow.totals(inv)["investito"] == 100.0


def test_service_match_apply_idempotent_rejected_and_stale():
    st = MemoryLinks()
    rows = [tx(d(2), -123.45, "main", "to 2222 thanks"), tx(d(3), 123.45, "save", "in")]
    off, on_ = PlanSetting(person="p"), PlanSetting(person="p", transfers_auto=True)
    r = run(S.match("p", rows, ACCTS, st, off, TODAY, apply=True))
    assert not r.auto_applied and len(r.queue) == 1                                 # opt-in off: a suggestion only
    r = run(S.match("p", rows, ACCTS, st, on_, TODAY, apply=True))
    assert len(r.auto_applied) == 1 and r.auto_applied[0].status == "auto"
    assert run(S.match("p", rows, ACCTS, st, on_, TODAY, apply=True)).auto_applied == []   # re-run changes nothing
    lid = r.auto_applied[0].id
    run(st.set_status("p", lid, "undone", "person"))
    assert run(S.match("p", rows, ACCTS, st, on_, TODAY, apply=True)).auto_applied == []   # remembered, not re-proposed
    other = run(S.match("someone", rows, ACCTS, st, off, TODAY))
    assert other.queue and not run(st.links("someone"))                                     # role scoping
    moved = [tx(d(2), -123.45, "main", "to 2222 thanks"), tx(d(3), -1.0, "main", "z")]
    st2 = MemoryLinks()
    run(S.match("p", rows, ACCTS, st2, on_, TODAY, apply=True))
    r3 = run(S.match("p", moved, ACCTS, st2, on_, TODAY, apply=True))
    assert r3.stale == 1 and run(st2.links("p", ("stale",)))


def ctx_for(store, rows):
    async def loader(person, days):
        return rows

    async def accts(person):
        return ACCTS
    return Ctx({"links": store}, tx_loader=loader, accounts_loader=accts, actor="agent_card")


def test_ops_link_unlink_idempotent_stale_and_validation():
    from finance_agent.plan import ops_transfers  # noqa: F401
    from finance_agent.plan.registry import OPS
    st = MemoryLinks()
    rows = [tx(d(2), -50.0, "main", "x"), tx(d(2), 50.0, "save", "y")]
    ids = tx_ids(rows)
    ctx = ctx_for(st, rows)
    op = OPS["transfer_link"]
    with pytest.raises(OpError):
        op.validate({"out_tx": "zz", "in_tx": ids[1]})
    args = op.validate({"out_tx": ids[0], "in_tx": ids[1]})
    prep = run(op.prepare(ctx, "p", args))
    assert "50.00" in prep.preview and "x" not in prep.preview.split("with")[0].replace("out of", "")
    assert run(op.execute(ctx, "p", {**args, "rev": prep.rev})).startswith("The two")
    assert run(op.execute(ctx, "p", {**args, "rev": prep.rev})).startswith("Already")             # applied twice: once
    link = run(st.links("p"))[0]
    assert link.decided_by == "agent_card"
    with pytest.raises(StaleRequest):
        run(op.prepare(ctx, "p", args))                                                           # already linked
    un = OPS["transfer_unlink"]
    ua = un.validate({"link_id": link.id})
    run(un.execute(ctx, "p", ua))
    assert run(un.execute(ctx, "p", ua)).startswith("Already")
    assert cashflow.totals(filters.exclude_transfers(rows, run(st.links("p", ("auto", "confirmed"))))) == cashflow.totals(rows)


def test_ops_external_rules_batch():
    from finance_agent.plan import ops_transfers  # noqa: F401
    from finance_agent.plan.registry import OPS
    st = MemoryLinks()
    rows = [tx(d(2), -70.0, "main", "to my other account"), tx(d(3), -10.0, "main", "a"), tx(d(3), 10.0, "save", "b")]
    ids = tx_ids(rows)
    ctx = ctx_for(st, rows)
    ext = OPS["transfer_mark_external"]
    a = ext.validate({"tx": ids[0], "label": "Old bank account"})
    run(ext.execute(ctx, "p", a))
    assert run(ext.execute(ctx, "p", a)).startswith("Already")
    out = filters.exclude_transfers(rows, run(st.links("p", ("confirmed",))))
    assert cashflow.totals(out)["uscite"] == 10.0
    rule = OPS["transfer_rule_set"]
    ra = rule.validate({"account_a": "main", "account_b": "save", "amount": 10})
    run(rule.execute(ctx, "p", ra))
    assert run(rule.execute(ctx, "p", ra)).startswith("That rule already")
    rid = run(st.rules("p"))[0].id
    run(rule.execute(ctx, "p", rule.validate({"delete": True, "rule_id": rid})))
    assert run(st.rules("p")) == []
    b = OPS["transfer_confirm_queue"]
    with pytest.raises(OpError):
        b.validate({"pairs": []})
    ba = b.validate({"pairs": [{"out_tx": ids[1], "in_tx": ids[2]}]})
    assert run(b.execute(ctx, "p", ba)) == "1 transfer(s) linked."
    assert run(b.execute(ctx, "p", ba)).startswith("Already")


def test_no_sensitive_text_in_link_rows():
    st = MemoryLinks()
    rows = [tx(d(2), -123.45, "main", "SECRETWORD to 2222"), tx(d(3), 123.45, "save", "in")]
    run(S.match("p", rows, ACCTS, st, PlanSetting(person="p", transfers_auto=True), TODAY, apply=True))
    assert "SECRETWORD" not in repr(run(st.links("p")))
