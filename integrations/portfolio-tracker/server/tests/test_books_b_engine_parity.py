# SPDX-License-Identifier: MPL-2.0
"""Parity of the two classification engines on the same invented movements. Skipped until `FINANCE_MATCH_URL` points at a running Rust engine
(`eri-finance-match`); when it does, any difference between it and the Python reference is a failure to be explained, not tolerated."""
import asyncio
import os
from datetime import date

import pytest

from finance_agent.books import engine as E
from finance_agent.plan import rules as R
from finance_agent.plan.types import PlanTx

URL = os.environ.get("FINANCE_MATCH_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="FINANCE_MATCH_URL is not set (no Rust engine to compare against)")


def test_the_rust_engine_agrees_with_the_python_reference():
    D = date(2026, 12, 10)
    txs = [PlanTx(f"{i:012x}", D, c, "a", d, m) for i, (c, d, m) in enumerate([
        (-4250, "CARD MARKET PARIS", "MARKET PARIS"), (-6000, "CARD FUEL STATION", "FUEL STATION"), (-3000, "DD GYM CLUB", "GYM CLUB"),
        (-1200, "CARD ZETA SHOP", "ZETA SHOP"), (250000, "SALARY", "ACME"), (-9000, "TRANSFER", "")])]
    rules = [R.Rule(1, "alice", "Groceries", {"merchant": "MARKET PARIS"}), R.Rule(2, "alice", "Leisure", {"merchant": "GYM CLUB"}, 100, "learned", "ask"),
             R.Rule(3, "alice", "Income", {"direction": "in"}, 200)]
    own = {txs[1].id: "Fuel"}
    linked = [txs[5].id]
    py = asyncio.run(E.PythonEngine().classify(txs, rules, own, linked))
    ru = asyncio.run(E.RustHttpEngine(URL).classify(txs, rules, own, linked))
    assert sorted(py, key=lambda c: c.tx_id) == sorted(ru, key=lambda c: c.tx_id)
