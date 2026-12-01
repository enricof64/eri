# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC 807 M3/M4 server side: beliefs routes are off by default and never touch fact_key; entity pages are a hook."""
from __future__ import annotations

from conftest import CALLERS, FAKE_DB, patch_server, srv  # noqa: F401
from mem0api import ask, entity_pages as ep, models


def test_belief_metadata_loses_a_fact_key():
    req = models.AddRequest(messages=[{"role": "user", "content": "x"}], user_id="alice",
                            metadata={"kind": "belief", "fact_key": "salary", "confidence": 0.4})
    meta = models._build_metadata(req)
    assert "fact_key" not in meta and meta["kind"] == "belief"
    plain = models._build_metadata(models.AddRequest(messages=[{"role": "user", "content": "x"}],
                                                     metadata={"fact_key": "salary"}))
    assert plain["fact_key"] == "salary"


def test_beliefs_listing_is_disabled_by_default(client, monkeypatch):
    monkeypatch.delenv("BRAIN_BELIEFS_ENABLED", raising=False)
    r = client.get("/v1/beliefs?user_id=alice", headers=CALLERS["oidc-alice"])
    assert r.status_code == 200 and r.json() == {"status": "disabled", "items": []}


def test_a_belief_ranks_below_a_fact_and_is_labelled():
    ly = {k: [] for k in ("memory", "journal", "coding_session", "document", "knowledge", "task", "crm", "finance",
                          "graph", "calendar")}
    fact = {"layer": "memory", "id": "f", "user_id": "u", "text": "likes trains", "score": 1, "date": "", "_norm": 1.0,
            "meta": {}}
    belief = {"layer": "memory", "id": "b", "user_id": "u", "text": "probably prefers rail travel", "score": 1,
              "date": "", "_norm": 1.0, "meta": {"kind": "belief", "confidence": 0.3, "evidence_ids": ["a", "b"]},
              "label": "belief, 2 evidence"}
    ly["memory"] = [dict(belief), dict(fact)]
    merged = ask._fuse_layers(ly)
    ranks = {m["id"]: m["rank_score"] for m in merged}
    assert ranks["f"] > ranks["b"]


def test_entity_pages_plan_rules():
    ents = [{"name": "Rome", "type": "Place", "evidence_ids": ["a", "b"]},
            {"name": "Maria", "type": "Person", "evidence_ids": ["a"]},
            {"name": "Edited", "type": "Place", "evidence_ids": ["a"]},
            {"name": "Same", "type": "Place", "evidence_ids": ["a"]},
            {"name": "Empty", "type": "Place", "evidence_ids": []}]
    existing = {"Edited": {"hash": "x", "generated": False}, "Same": {"hash": ep.evidence_hash(["a"]), "generated": True}}
    todo = ep.plan(ents, existing, limit=10)
    assert [p["entity"] for p in todo] == ["Rome"]                       # person, edited, unchanged, empty: out
    assert todo[0]["front_matter"]["generated"] is True
    assert [p["entity"] for p in ep.plan(ents, existing, requested=["maria"])] == ["Rome", "Maria"]
    assert len(ep.plan([{"name": f"E{i}", "type": "Place", "evidence_ids": ["a"]} for i in range(20)], {}, limit=3)) == 3


def test_entity_pages_without_a_wiki_only_plan_and_with_one_write():
    ep.register_writer(None)
    ents = [{"name": "Rome", "type": "Place", "evidence_ids": ["a"]}]
    out = ep.refresh(ents, {})
    assert out["written"] == 0 and out["writer"] is False and len(out["planned"]) == 1
    seen = []
    ep.register_writer(seen.append)
    try:
        assert ep.refresh(ents, {})["written"] == 1 and seen[0]["entity"] == "Rome"
    finally:
        ep.register_writer(None)


def test_search_hides_beliefs_when_the_flag_is_off_and_labels_them_when_on(client, monkeypatch):
    from conftest import srv as _srv  # noqa: F401
    from mem0api import memories as mem
    fact = {"id": "f", "memory": "likes trains", "score": 0.9, "metadata": {"user_id": "alice"}}
    bel = {"id": "b", "memory": "probably prefers rail", "score": 0.9,
           "metadata": {"user_id": "alice", "kind": "belief", "evidence_ids": ["a", "b"], "confidence": 0.4}}
    monkeypatch.setattr(mem.memory, "search", lambda *a, **k: {"results": [dict(fact), dict(bel)]}, raising=False)
    monkeypatch.delenv("BRAIN_BELIEFS_ENABLED", raising=False)
    r = client.post("/v1/memories/search/", headers=CALLERS["oidc-alice"], json={"query": "rail", "user_id": "alice"})
    assert r.status_code == 200, r.text[:300]
    assert [m["id"] for m in r.json()["results"]] == ["f"]
    monkeypatch.setenv("BRAIN_BELIEFS_ENABLED", "1")
    r = client.post("/v1/memories/search/", headers=CALLERS["oidc-alice"], json={"query": "rail", "user_id": "alice"})
    got = {m["id"]: m.get("label") for m in r.json()["results"]}
    assert got == {"f": None, "b": "belief, 2 evidence"}
