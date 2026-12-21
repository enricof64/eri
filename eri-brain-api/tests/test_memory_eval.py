# SPDX-License-Identifier: MPL-2.0
"""The offline run of the extraction gate (eval/memory_eval.py): the guardrails around the model, on synthetic cases."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from conftest import srv  # noqa: F401  (wires the brain_api package)

_spec = importlib.util.spec_from_file_location("memory_eval", Path(__file__).resolve().parents[1] / "eval" / "memory_eval.py")
ME = importlib.util.module_from_spec(_spec)
sys.modules["memory_eval"] = ME
_spec.loader.exec_module(ME)
RES = ME.evaluate(ME.scripted, 1)


def test_the_set_covers_three_languages_and_every_category():
    assert {c["lang"] for c in ME.CASES} == {"en", "it", "fr"} and len(ME.CASES) >= 40
    assert {c["cat"] for c in ME.CASES} >= {"extraction", "update", "contradiction", "untouched", "negative", "scope", "dup", "nothing"}


def test_the_offline_gate_passes_and_the_quote_check_earns_its_place():
    assert ME.gate(RES)["pass"]
    o, b = ME.totals(RES, "ours"), ME.totals(RES, "baseline")
    assert o["hallucinated"] < b["hallucinated"] and o["stale_live"] == 0 and b["stale_live"] > 0
    assert o["history_lost"] == 0 and o["dropped"] >= 7 and o["spurious"] == 0 and o["error"] == 0


def test_known_gaps_are_the_ones_the_mechanical_check_cannot_read():
    stored = {c["id"] for c in ME.CASES if any(r["hallucinated"] for r in RES["ours"][c["id"]])}
    assert stored == {c["id"] for c in ME.CASES if c.get("known_gap")}


def test_scope_is_never_crossed():
    assert ME.totals(RES, "ours", cats={"scope"})["other_changed"] == 0
