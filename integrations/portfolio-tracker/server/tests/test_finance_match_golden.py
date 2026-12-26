# SPDX-License-Identifier: MPL-2.0
"""The shared golden file of the Rust matching cores (shared/finance-match-golden/cases.jsonl) is generated from THIS Python.
When a rule of plan/transfers.py, plan/subscriptions.py, plan/rules.py, plan/merchants.py or cashflow.py changes, the file goes
stale here, and the Rust crate (`cargo test -p eri-finance-match --test golden`) is held to the new cases: both sides move together."""
import importlib.util
from pathlib import Path

GEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "gen.py"


def test_golden_cases_are_not_stale():
    spec = importlib.util.spec_from_file_location("finance_match_gen", GEN)
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert gen.OUT.read_text() == gen.build(), "cases.jsonl is stale: run python3 shared/finance-match-golden/gen.py"
