# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC 807 M6 / H2: a small synthetic LongMemEval-style set, offline (no server, no LLM, no GPU).

Question kinds: temporal («what was true at day X»), knowledge update (a fact that changed), abstention (nothing was
known yet). It compares recall WITHOUT the new parameters (baseline: the semantic order) with recall WITH `as_of`
(filter + RRF), and counts the false-belief rate of the reflect plan. The flags for beliefs and reflect stay off
by default until a measurement on real data (a run by the owner) says they help and do not hurt; this file is the
offline gate, not that measurement. All data is invented.
"""
from __future__ import annotations

from conftest import srv  # noqa: F401  (wires the mem0api package)
from brain_core.facts import beliefs as bl
from mem0api import ask_recall as rc

LAYERS = ("memory", "journal", "coding_session")


def _layers(items):
    ly = {k: [] for k in LAYERS}
    ly["memory"] = [dict(i) for i in items]
    return ly


def _fact(i, text, day):
    return {"layer": "memory", "id": i, "user_id": "u", "text": text, "score": 0.9, "date": day,
            "meta": {"valid_from": day}}


# one scenario = the memories (in semantic order: the OLD value ranks first, the common failure), the as_of day, the gold id
UPDATES = [
    ([_fact("a0", "the gym costs 30 a month", "2024-01-01"), _fact("a1", "the gym costs 35 a month", "2025-03-01"),
      _fact("a2", "the gym costs 40 a month", "2026-02-01")], "2025-06-01", "a1"),
    ([_fact("b0", "the commute is 40 minutes", "2023-05-01"), _fact("b1", "the commute is 25 minutes", "2025-09-01")],
     "2026-01-01", "b1"),
    ([_fact("c0", "the tea shop opens at 8", "2024-04-01"), _fact("c1", "the tea shop opens at 9", "2026-01-15")],
     "2025-01-01", "c0"),
    ([_fact("d0", "the flat has two rooms", "2022-01-01")], "2026-01-01", "d0"),
]
ABSTAIN = [([_fact("e0", "started piano lessons", "2026-05-01")], "2025-01-01")]


def _top1(items, as_of):
    ly = _layers(items)
    if as_of:
        rc.filter_window(ly, rc.window(as_of, None))
        rc.fuse(ly, as_of=as_of)
    return ly["memory"][0]["id"] if ly["memory"] else None


def test_as_of_beats_the_baseline_on_updates_and_never_loses():
    base = sum(_top1(items, None) == gold for items, _, gold in UPDATES)
    with_asof = sum(_top1(items, day) == gold for items, day, gold in UPDATES)
    assert with_asof == len(UPDATES)             # every temporal/update question answered with the fact in force
    assert with_asof > base                      # and the baseline (semantic order) is measurably worse
    assert with_asof >= base                     # the gate: never worse than without the parameters


def test_abstention_returns_nothing_instead_of_a_future_fact():
    for items, day in ABSTAIN:
        assert _top1(items, day) is None


def test_default_request_is_untouched_by_the_new_code():
    for items, _, _ in UPDATES:
        ly = _layers(items)
        before = [i["id"] for i in ly["memory"]]
        assert rc.window(None, None) is None and rc.fuse(ly) is False
        assert [i["id"] for i in ly["memory"]] == before


def test_false_belief_rate_of_the_reflect_plan_is_zero_on_the_synthetic_set():
    live = [f"m{i}" for i in range(8)]
    # (subject, evidence, about): gold = the two supported, owner-only beliefs
    proposals = [("prefers_trains", ["m0", "m1", "m2"], "owner"), ("night_owl", ["m3", "m4"], "owner"),
                 ("friend_is_sad", ["m5", "m6"], "third"),            # third party: never generated
                 ("invented_habit", ["zz1", "zz2"], "owner"),         # invented evidence: dropped
                 ("single_source", [], "owner")]                      # no evidence: dropped
    gold = {"prefers_trains", "night_owl"}
    built = [bl.build_belief(s, f"{s} (inferred)", ev, live, about=a) for s, ev, a in proposals]
    built = [b for b in built if b]
    created = bl.plan([], built, live)["create"]
    false = [c for c in created if c["belief_key"] not in gold]
    assert len(created) == 2 and len(false) / len(created) == 0.0
    assert all(c["confidence"] < 1.0 for c in created)
