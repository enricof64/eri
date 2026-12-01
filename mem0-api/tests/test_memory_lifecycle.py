# SPDX-License-Identifier: AGPL-3.0-only
"""Summaries and the life of a memory (B4): hierarchy input read in SQL, replace-not-copy upsert, «is this still true?». Fictional data only."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from conftest import CALLERS, FAKE_DB, srv

H = CALLERS["oidc-alice"]
NOW = datetime.now(timezone.utc)


def _iso(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")


def _p(text, category="finance", tags=None, **extra):
    return {"user_id": "alice", "data": text, "category": category, "tags": tags or [], "created_at": _iso(2), **extra}


def test_hierarchy_listing_is_sql_with_no_page_limit_and_skips_retired_copies(client):
    FAKE_DB.executed.clear()
    FAKE_DB.handler = lambda s, p: [("a1", ["l2-scenario"], "finance", _iso(1), _iso(9)), ("p1", ["l3-persona"], None, None, _iso(8))] \
        if "payload->'tags' ?| %s" in s and "FROM mem0_memories" in s else None
    r = client.get("/v1/memories/hierarchy?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    assert [(x["id"], x["level"], x["category"]) for x in r.json()["results"]] == [("a1", "l2-scenario", "finance"), ("p1", "l3-persona", "")]
    sql = " ".join(next(s for s, _ in FAKE_DB.executed if "?| %s" in s and "mem0_memories" in s).split())
    assert "LIMIT" not in sql and "array['superseded','archived']" in sql
    FAKE_DB.handler = None


def test_summary_input_leaves_out_unconfirmed_document_preferences_and_says_how_many(client):
    doc = {"distilled": True, "source": "nextcloud", "source_doc_id": "d1", "title": "t"}
    rows = [("m1", _p("Alice paga un affitto di 780 euro", "finance", ["distilled"], **doc)),
            ("m2", _p("Alice preferisce non portare le scarpe", "preference", ["distilled"], **doc)),
            ("m3", _p("Alice ama il te verde", "preference", ["distilled"], confirmed_at=_iso(1), **doc)),
            ("m4", _p("Alice ha un gatto", "personal", [], source_ui="app")),
            ("m5", _p("Alice ha un mutuo", "finance", [], source_ui="app", conflicts=[{"doc_id": "x", "memory_raw": "mutuo"}]))]
    FAKE_DB.handler = lambda s, p: rows if "SELECT id, payload FROM mem0_memories" in s and "SKIP" not in s else None
    r = client.get("/v1/memories/summary-input?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    j = r.json()
    assert sorted(x["id"] for x in j["results"]) == ["m1", "m3", "m4"]
    assert (j["left_out"]["unconfirmed_document_sensitive"], j["left_out"]["conflict"]) == (1, 1)
    kinds = {x["id"]: (x["kind"], x["confirmed"]) for x in j["results"]}
    assert kinds["m3"] == ("document", True) and kinds["m1"] == ("document", False)
    FAKE_DB.handler = None


def _find_handler(ids):
    return lambda s, p: [(i,) for i in ids] if "SELECT id FROM mem0_memories" in s and "l2-scenario" not in s else None


def test_upsert_plans_without_writing_in_dry_run(client):
    FAKE_DB.executed.clear()
    srv.memory.calls.clear()
    FAKE_DB.handler = _find_handler(["s1", "s2", "s3"])
    r = client.post("/v1/memories/hierarchy", headers=H, json={"user_id": "alice", "level": "l2", "category": "finance",
                                                               "text": "[Scenario: finance] riepilogo di prova", "cleanup": True, "dry_run": True})
    assert r.status_code == 200, r.text
    assert r.json() == {"action": "update", "id": "s1", "copies": 3, "retire": 2, "dry_run": True}
    assert not [1 for s, _ in FAKE_DB.executed if "UPDATE" in s]
    assert not [c for c in srv.memory.calls if c[0] in ("update", "add")]
    FAKE_DB.handler = None


def test_upsert_replaces_in_place_with_provenance_and_retires_copies_only_on_request(client):
    srv.memory.seed("s1", "alice", "vecchio riepilogo")
    FAKE_DB.executed.clear()
    srv.memory.calls.clear()
    FAKE_DB.handler = _find_handler(["s1", "s2"])
    body = {"user_id": "alice", "level": "l2", "category": "finance", "text": "[Scenario: finance] nuovo riepilogo di prova",
            "derived_from": {"total": 12, "by_kind": {"document": 9, "stated": 3}, "confirmed": 3, "weakest": "document", "source_ids": [str(i) for i in range(80)]}}
    r = client.post("/v1/memories/hierarchy", headers=H, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "update" and r.json()["retired"] == 0
    assert ("update", "s1") in srv.memory.calls and not [c for c in srv.memory.calls if c[0] == "add"]
    patch = json.loads([p for s, p in FAKE_DB.executed if "UPDATE mem0_memories SET payload = payload ||" in s][-1][0])
    assert patch["provenance"]["kind"] == "scenario" and patch["provenance"]["derived_from"]["weakest"] == "document"
    assert len(patch["provenance"]["derived_from"]["source_ids"]) == 50
    FAKE_DB.executed.clear()
    r = client.post("/v1/memories/hierarchy", headers=H, json={**body, "cleanup": True})
    assert r.json()["retired"] == 1
    retire = [(s, p) for s, p in FAKE_DB.executed if "superseded" in s and "WHERE id=%s" in s]
    assert retire and retire[-1][1][1] == "s2" and json.loads(retire[-1][1][0])["superseded_by"] == "s1"
    FAKE_DB.handler = None


def test_upsert_creates_when_there_is_none(client):
    srv.memory.calls.clear()
    FAKE_DB.handler = _find_handler([])
    r = client.post("/v1/memories/hierarchy", headers=H, json={"user_id": "alice", "level": "l3", "text": "[Persona] profilo di prova lungo abbastanza"})
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "create" and ("add", "alice") in srv.memory.calls
    FAKE_DB.handler = None


def test_staleness_rules():
    L = srv.lifecycle
    assert L.is_stale({"category": "preference", "valid_from": _iso(400), "created_at": _iso(400)})
    assert not L.is_stale({"category": "preference", "valid_from": _iso(100)})
    assert not L.is_stale({"category": "preference", "valid_from": _iso(900), "confirmed_at": _iso(10)})        # a person said «right» recently
    assert not L.is_stale({"category": "preference", "valid_from": _iso(900), "last_evidence_at": _iso(30)})   # a document restated it
    assert not L.is_stale({"category": "finance", "valid_from": _iso(900), "fact_key": "rent_monthly"})        # replaced by a newer value instead
    assert not L.is_stale({"category": "technical", "valid_from": _iso(900)})                                   # no age for this category
    assert not L.is_stale({"category": "preference", "valid_from": _iso(900), "still_true_snoozed_until": (NOW + timedelta(days=5)).isoformat()})


def test_stale_cards_respect_the_daily_budget_and_skip_summaries(client):
    old = dict(source_ui="app", valid_from=_iso(500), created_at=_iso(500))
    rows = [("m1", _p("Alice preferisce i treni agli aerei", "preference", [], **old)),
            ("m2", _p("Alice ha una polizza vita", "finance", [], **{**old, "valid_from": _iso(700), "created_at": _iso(700)}))]
    answered = {"n": 0}

    def h(s, p):
        if s.startswith("SELECT count(*)"):
            return [(answered["n"],)]
        if "payload->>'fact_key' IS NULL" in s:
            return rows
        return None

    FAKE_DB.handler = h
    r = client.get("/v1/memories/stale?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["pending"] == 1 and [c["id"] for c in j["results"]] == ["m1"]          # finance expires by itself: no card for m2
    answered["n"] = 1
    assert client.get("/v1/memories/stale?user_id=alice", headers=H).json()["results"] == []
    assert len(client.get("/v1/memories/stale?user_id=alice&all=true", headers=H).json()["results"]) == 1
    FAKE_DB.handler = None


def test_auto_expire_dry_run_counts_and_apply_archives_only_stale_registers(client):
    old = dict(source_ui="app", valid_from=_iso(800), created_at=_iso(800))
    rows = [("f1", _p("Alice ha una polizza vita", "finance", [], **old)),
            ("a1", _p("Alice ha un box", "asset", [], **{**old, "valid_from": _iso(900), "created_at": _iso(900)})),
            ("f2", _p("Alice ha un conto", "finance", [], source_ui="app", valid_from=_iso(30), created_at=_iso(30)))]
    updates = []

    def h(s, p):
        if "payload->>'fact_key' IS NULL" in s:
            return rows
        if s.startswith("UPDATE mem0_memories"):
            updates.append(p)
        return None

    FAKE_DB.handler = h
    r = client.post("/v1/memories/stale/auto-expire?user_id=alice", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["expired"] == 2 and r.json()["by_category"] == {"finance": 1, "asset": 1} and r.json()["dry_run"] and not updates
    r = client.post("/v1/memories/stale/auto-expire?user_id=alice&dry_run=false", headers=H)
    assert r.status_code == 200 and len(updates) == 2
    assert all("expired_unconfirmed" in u[0] for u in updates)
    FAKE_DB.handler = None


def test_still_true_answers(client):
    srv.memory.seed("m1", "alice", "Alice preferisce i treni agli aerei")
    for answer, key in (("yes", "last_evidence_at"), ("later", "still_true_snoozed_until")):
        FAKE_DB.executed.clear()
        r = client.post("/v1/memories/m1/still-true", json={"answer": answer}, headers=H)
        assert r.status_code == 200, r.text
        patch = json.loads([p for s, p in FAKE_DB.executed if "UPDATE mem0_memories SET payload = payload ||" in s][-1][0])
        assert key in patch and patch["still_true_at"]
        assert ("confirmed_at" in patch) == (answer == "yes")
    FAKE_DB.executed.clear()
    r = client.post("/v1/memories/m1/still-true", json={"answer": "no"}, headers=H)
    assert r.json()["status"] == "outdated"
    sqls = [" ".join(s.split()) for s, _ in FAKE_DB.executed]
    assert any("'[\"superseded\"]'" in s for s in sqls) and not any("DELETE" in s.upper() for s in sqls)
    assert client.post("/v1/memories/m1/still-true", json={"answer": "maybe"}, headers=H).status_code == 422
    assert client.post("/v1/memories/m1/still-true", json={"answer": "yes"}, headers=CALLERS["oidc-bob"]).status_code in (403, 404)
