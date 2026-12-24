# SPDX-License-Identifier: MPL-2.0
"""The documented differences between this Python reference and the Rust matching crate (docs/dev/eri-finance-match.md, "Held to
Python"). The Rust side of each is in rust/crates/eri-finance-match/tests/divergences.rs; the FX weekend rule, which is NOT a
difference any more, is held by the `fx_transfers` golden cases. A change on either side makes one of the two files fail."""
from datetime import date

from finance_agent import cashflow
from finance_agent.plan import rules as R, subscriptions as S, transfers as T
from finance_agent.plan.types import PlanAccount, PlanTx

ACCOUNTS = {"cur": PlanAccount("cur", "Current", "bank", "1111"), "sav": PlanAccount("sav", "Savings", "savings", "2222")}


def test_python_sends_a_component_over_twelve_to_review_whole():
    # 13 equal debits and 13 equal credits on one day: one component of 13 per side (Rust solves it exactly when `max_component` is raised)
    txs = [PlanTx(f"o{k:02d}", date(2026, 12, 3), -5000, "cur", "VIR VERS 2222 TRANSFER", tipo="") for k in range(13)]
    txs += [PlanTx(f"i{k:02d}", date(2026, 12, 3), 5000, "sav", "VIR DE 1111 TRANSFER", tipo="") for k in range(13)]
    res = T.resolve(T.candidate_pairs(txs, ACCOUNTS, date(2026, 12, 10)), auto_on=True)
    assert not res.auto and len(res.review) == 1 and res.review[0].why == "large"


def test_python_merchant_leaf_does_not_fall_back_to_the_description():
    desc = "FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX"
    leaf = R.validate({"merchant": cashflow.merchant(desc)})
    rule = R.Rule(id=1, person="p", category="Groceries", conditions=leaf, priority=100, origin="person", mode="apply", enabled=True)
    with_merchant = PlanTx("a", date(2026, 11, 3), -1000, "cur", desc, merchant=cashflow.merchant(desc))
    without = PlanTx("b", date(2026, 11, 3), -1000, "cur", desc, merchant="")
    assert R.categorise(with_merchant, [rule]).category == "Groceries"
    assert R.categorise(without, [rule]).category != "Groceries"      # Rust derives the merchant from the description: see divergences.rs


def test_python_subscription_money_is_a_float_that_agrees_to_the_cent():
    desc = "PRLV SEPA STREAMCO MDT/ABC ECH/010226"
    txs = [PlanTx(f"s{k}", date(2026, 1 + k, 5), -1999, "cur", desc, tipo="uscita") for k in range(8)]
    streams = S.detect(txs, date(2026, 9, 6))
    assert len(streams) == 1
    assert round(streams[0].last_amount * 100) == 1999
    assert abs(round(streams[0].yearly * 100) - 1999 * 12) <= 1
