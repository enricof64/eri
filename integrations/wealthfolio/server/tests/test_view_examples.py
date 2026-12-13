# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §905: the example responses every client parses are the contract's own models, and the committed files are current."""
import json
from pathlib import Path

import pytest

from finance_agent.view import contract as C
from finance_agent.view import examples as E

DIR = Path(__file__).resolve().parents[2] / "contract" / "finance-read-v1" / "examples"
MODEL = {"net-worth": C.NetWorth, "allocation": C.Allocation, "accounts": C.Accounts, "investment": C.InvestmentAccount,
         "movers": C.Movers, "goals": C.Goals, "bank": C.BankAccount, "cashflow": C.Cashflow, "categories": C.Categories,
         "sankey": C.Sankey, "recurring": C.Recurring, "budget": C.Budget, "attention": C.Attention, "overview": C.Overview}


def test_every_example_file_is_what_the_generator_writes():
    want = E.examples()
    have = {p.stem: p for p in DIR.glob("*.json")}
    assert set(have) == set(want), "run: python3 -m finance_agent.view.examples --write ../contract/finance-read-v1/examples"
    for name, body in want.items():
        assert have[name].read_text(encoding="utf-8") == E.render(body), f"{name}.json is stale"


@pytest.mark.parametrize("name", sorted(MODEL))
def test_example_validates_against_its_model(name):
    MODEL[name].model_validate(json.loads((DIR / f"{name}.json").read_text(encoding="utf-8")))


def test_status_lists_every_period_and_the_capabilities():
    s = json.loads((DIR / "status.json").read_text(encoding="utf-8"))
    assert s["periods"] == list(C.PERIODS) and s["contract_version"] == C.CONTRACT_VERSION and s["enabled"] is True
    assert s["capabilities"]["lots"] is False and s["capabilities"]["bank_feed"] is True


def test_the_sankey_example_balances():
    d = json.loads((DIR / "sankey.json").read_text(encoding="utf-8"))
    out = {}
    inn = {}
    for link in d["links"]:
        out[link["source"]] = out.get(link["source"], 0) + link["value"]
        inn[link["target"]] = inn.get(link["target"], 0) + link["value"]
    assert inn["hub"] == out["hub"] == d["income"]


def test_a_missing_capability_is_false_not_absent():
    d = json.loads((DIR / "net-worth.json").read_text(encoding="utf-8"))
    assert d["meta"]["capabilities"]["lots"] is False and d["meta"]["capabilities"]["envelopes"] is False


def test_examples_carry_no_real_data():
    text = " ".join(p.read_text(encoding="utf-8") for p in DIR.glob("*.json")).lower()
    for word in ("gmail", "@", "iban", "http://", "https://"):
        assert word not in text
