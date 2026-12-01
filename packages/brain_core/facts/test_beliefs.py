# SPDX-License-Identifier: AGPL-3.0-only
"""Beliefs never become facts, never concern a third party and never outlive their evidence (SPEC 807 M4)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from brain_core.facts import beliefs as b  # noqa: E402

IDS = ["m1", "m2", "m3"]


def test_flags_are_off_by_default(monkeypatch):
    monkeypatch.delenv("BRAIN_BELIEFS_ENABLED", raising=False)
    monkeypatch.delenv("BRAIN_REFLECT_ENABLED", raising=False)
    assert not b.enabled() and not b.reflect_enabled()
    monkeypatch.setenv("BRAIN_REFLECT_ENABLED", "1")
    assert not b.reflect_enabled()          # reflect alone is not enough: beliefs must be on too
    monkeypatch.setenv("BRAIN_BELIEFS_ENABLED", "1")
    assert b.reflect_enabled()


def test_build_requires_evidence_owner_and_no_tombstone():
    ok = b.build_belief("prefers_trains", "Prefers trains over planes", ["m1", "m2", "zz"], IDS)
    assert ok["evidence_ids"] == ["m1", "m2"] and 0.1 <= ok["confidence"] <= 0.9
    assert b.build_belief("prefers_trains", "x", ["zz"], IDS) is None                   # invented evidence
    assert b.build_belief("prefers_trains", "x", [], IDS) is None                       # no evidence, no belief
    assert b.build_belief("friend_mood", "x", ["m1"], IDS, about="third") is None       # never about a third party
    assert b.build_belief("prefers_trains", "x", ["m1"], IDS, tombstones={"prefers_trains"}) is None
    assert b.build_belief("ab", "x", ["m1"], IDS) is None                               # key too short to name anything


def test_metadata_never_carries_a_fact_key_and_confidence_never_reaches_one():
    meta = b.metadata(b.build_belief("prefers_trains", "t", ["m1", "m2", "m3"], IDS))
    assert "fact_key" not in meta and meta["kind"] == "belief" and meta["updated_by"] == "reflect"
    assert b.clamp(5) == 0.9 and b.clamp(-1) == 0.1 and b.update_confidence(0.85, support=9) == 0.9
    assert b.label({"evidence_ids": ["a", "b"]}) == "belief, 2 evidence"


def test_confidence_moves_with_evidence_and_contradiction_weighs_double():
    assert b.update_confidence(0.5, support=1) == 0.6
    assert b.update_confidence(0.5, contra=1) == 0.3


def test_plan_creates_updates_and_deletes_when_evidence_is_gone():
    existing = [{"id": "b1", "belief_key": "prefers_trains", "confidence": 0.5, "evidence_ids": ["m1"], "text": "t"},
                {"id": "b2", "belief_key": "likes_tea", "confidence": 0.5, "evidence_ids": ["gone"], "text": "t"},
                {"id": "b3", "belief_key": "rejected_one", "confidence": 0.5, "evidence_ids": ["m1"], "text": "t"}]
    props = [b.build_belief("prefers_trains", "t", ["m1", "m2"], IDS),
             b.build_belief("night_owl", "Works late", ["m3"], IDS),
             b.build_belief("rejected_one", "again", ["m1"], IDS)]
    p = b.plan(existing, props, IDS, tombstones={"rejected_one"})
    assert sorted(p["delete"]) == ["b2", "b3"]                  # evidence gone / rejected
    assert [c["belief_key"] for c in p["create"]] == ["night_owl"]
    assert p["update"][0]["id"] == "b1" and p["update"][0]["confidence"] == 0.6
    assert p["update"][0]["evidence_ids"] == ["m1", "m2"]


def test_plan_caps_new_beliefs():
    props = [b.build_belief(f"habit_{i}", "t", ["m1"], IDS) for i in range(9)]
    assert len(b.plan([], props, IDS, max_new=3)["create"]) == 3
