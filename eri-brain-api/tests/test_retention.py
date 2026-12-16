# SPDX-License-Identifier: MPL-2.0
"""SPEC §822: tiered retention, eri-brain-api side. A tiny in-memory Postgres behind the fake cursor; invented data only."""
from __future__ import annotations

import time

import pytest

from conftest import CALLERS, FAKE_DB
from brain_api import retention as RT
from brain_api.store import memory

H = CALLERS["oidc-alice"]
SVC = CALLERS["service-all"]
NOW = time.time()
D = 86400


def _world(**kw):
    st = {"diary": {}, "graph": {"d-old", "d-undist"}, "events": {("alice", "s-old"): 3}, "sessions": {}, "sms": {},
          "prefs": {}, "order": []}
    st.update(kw)

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT key, value FROM brain_settings"):
            return [(k, v) for k, v in st["prefs"].items() if (params[0] == k or params[0].endswith("%"))]
        if s.startswith("SELECT DISTINCT payload->>'user_id' FROM mem0_memories"):
            return [("alice",)]
        if s.startswith("SELECT id::text, extract(epoch"):            # journal candidates
            return [(i, d["created"], bool(d["summary"]), d["keep"]) for i, d in st["diary"].items()
                    if d["user"] == params[0] and d["created"] < params[1] and not d["purged"]]
        if s.startswith("SELECT payload->>'date', payload->'analysis'->>'summary'"):
            d = st["diary"][params[0]]
            return [(d["day"], d["summary"])]
        if s.startswith("DELETE FROM mem_graph_cache"):
            st["order"].append("graph")
            FAKE_DB.rowcount = 1 if params[0] in st["graph"] else 0
            st["graph"].discard(params[0])
            return []
        if "payload - 'raw_transcript'" in s:
            st["order"].append("marker")
            st["stmt"] = (s, params)
            st["diary"][params[4]]["purged"] = True
            FAKE_DB.rowcount = 1
            return []
        if s.startswith("SELECT DISTINCT user_id FROM capture_events"):
            return [("alice",)]
        if s.startswith("SELECT session_id, extract(epoch"):
            return [(sid, c, sm) for (u, sid), c, sm in st.get("cap_rows", []) if u == params[0] and c < params[1]]
        if s.startswith("DELETE FROM capture_events"):
            FAKE_DB.rowcount = st["events"].pop((params[0], params[1]), 0)
            return []
        if s.startswith("DELETE FROM brain_phone_sms"):
            st["order"].append("sms")
            FAKE_DB.rowcount = 1
            return []
        if s.startswith("SELECT DISTINCT user_id FROM brain_phone_sms"):
            return [("alice",)]
        if s.startswith("SELECT msg_id, ts_ms FROM brain_phone_sms"):
            return [(m, ts) for m, ts in st["sms"].items() if ts < params[1]]
        return None
    FAKE_DB.handler = handler
    return st


def _diary(created_days, summary="short summary", keep=False, purged=False):
    return {"user": "alice", "created": NOW - created_days * D, "summary": summary, "keep": keep, "purged": purged, "day": "2026-01-01"}


def test_journal_gate_age_keep_and_lockstep(monkeypatch):
    st = _world(diary={"d-old": _diary(200), "d-young": _diary(10), "d-undist": _diary(200, summary=""),
                       "d-keep": _diary(200, keep=True)})
    memory.calls.clear()
    rep = RT.R.run_class(RT.ADAPTERS["journal_audio"], {}, "live", now=NOW, retry=False)
    assert (rep.purged, rep.undistilled, rep.kept) == (1, 1, 1)
    assert st["diary"]["d-old"]["purged"] and not st["diary"]["d-young"]["purged"] and not st["diary"]["d-undist"]["purged"]
    assert st["order"] == ["graph", "marker"]                 # graph cache first, the raw text/marker last
    assert ("update", "d-old") not in memory.calls              # mem0's update would rebuild the payload from `data` alone
    sql, params = st["stmt"]
    assert "vector = %s::vector" in sql and "payload - 'raw_transcript'" in sql
    assert params[1] == "[2026-01-01] short summary" and params[0].startswith("[")      # text + a fresh embedding, one statement
    for key in ("type", "tags", "analysis", "date", "source_ui"):
        assert f"'{key}'" not in sql                              # nothing else in the payload is touched (|| merge only)
    assert rep.layers == {"graph_cache": 1, "memory_text": 1}


def test_journal_layer_refuses_without_analysis():
    st = _world(diary={"d-x": _diary(200, summary="")})
    ad = RT.ADAPTERS["journal_audio"]
    with pytest.raises(RuntimeError):
        dict(ad.layers("alice"))["memory_text"]("d-x")
    assert not st["diary"]["d-x"]["purged"]


def test_dry_run_changes_nothing():
    st = _world(diary={"d-old": _diary(200)})
    memory.calls.clear()
    rep = RT.R.run_class(RT.ADAPTERS["journal_audio"], {}, "dry_run", now=NOW)
    assert rep.eligible == 1 and rep.purged == 0 and st["order"] == [] and not memory.calls


def test_capture_gate_and_events_deleted():
    st = _world(cap_rows=[(("alice", "s-old"), NOW - 200 * D, True), (("alice", "s-open"), NOW - 200 * D, False)])
    rep = RT.R.run_class(RT.ADAPTERS["capture"], {}, "live", now=NOW, retry=False)
    assert (rep.purged, rep.undistilled) == (1, 1)
    assert ("alice", "s-old") not in st["events"]
    assert any("UPDATE capture_sessions SET byte_count = 0" in " ".join(q.split()) for q, _ in FAKE_DB.executed)


def test_sms_never_expires_by_default_and_honours_legacy_env(monkeypatch):
    st = _world(sms={"m1": int((NOW - 400 * D) * 1000), "m2": int((NOW - 5 * D) * 1000)})
    monkeypatch.delenv("PHONE_SMS_RETENTION_DAYS", raising=False)
    ad = RT.ADAPTERS["sms"]
    assert RT.R.run_class(ad, {}, "live", now=NOW, legacy=RT._legacy("sms")).purged == 0
    monkeypatch.setenv("PHONE_SMS_RETENTION_DAYS", "30")
    assert RT.R.run_class(ad, {}, "live", now=NOW, legacy=RT._legacy("sms")).purged == 1
    assert RT.R.run_class(ad, {"alice": {"sms": 0}}, "live", now=NOW, legacy=RT._legacy("sms")).purged == 0


def test_routes_get_put_and_preview(client):
    _world(diary={"d-old": _diary(200)}, prefs={"retention:alice": {"days": {"calls": 30}}})
    r = client.get("/v1/retention?preview=true", headers=H)
    assert r.status_code == 200, r.text
    body = r.json()
    byid = {c["id"]: c for c in body["classes"]}
    assert byid["calls"]["days"] == 30 and byid["calls"]["custom"] is True
    assert byid["journal_audio"]["days"] == 90 and byid["sms"]["days"] == 0
    assert byid["journal_audio"]["preview"] == {"eligible": 1, "undistilled": 0, "kept": 0}
    assert body["mode"] in ("off", "dry_run", "live")
    assert client.put("/v1/retention", headers=H, json={"class": "nope", "days": 5}).status_code == 422
    assert client.put("/v1/retention", headers=H, json={"class": "calls", "days": -1}).status_code == 422
    assert client.put("/v1/retention", headers=H, json={"class": "calls", "days": 45}).status_code == 200
    assert any("brain_settings" in q and p and "retention:alice" in p for q, p in FAKE_DB.executed)


def test_a_person_cannot_set_someone_elses(client):
    _world()
    assert client.put("/v1/retention", headers=CALLERS["oidc-bob"], json={"class": "calls", "days": 5, "user_id": "alice"}).status_code in (403, 404)


def test_internal_routes_are_service_only_and_live_needs_both(client, monkeypatch):
    _world(diary={"d-old": _diary(200)})
    assert client.post("/v1/internal/retention/run", headers=H, json={"mode": "live"}).status_code in (401, 403)
    monkeypatch.setenv("RETENTION_MODE", "dry_run")
    r = client.post("/v1/internal/retention/run", headers=SVC, json={"mode": "live"})
    assert r.status_code == 200 and r.json()["mode"] == "dry_run"
    assert all(c.get("purged", 0) == 0 for c in r.json()["classes"])
    monkeypatch.setenv("RETENTION_MODE", "live")
    r = client.post("/v1/internal/retention/run", headers=SVC, json={"mode": "live"})
    assert r.json()["mode"] == "live" and [c for c in r.json()["classes"] if c["class"] == "journal_audio"][0]["purged"] == 1
    assert client.get("/v1/internal/retention/prefs", headers=SVC).status_code == 200


def test_supersession_trail_expires_whole_rows_with_their_graph_cache(monkeypatch):
    """Audit P-6: the change log of replaced facts is a retention class (365 days by default)."""
    assert RT.R.CLASSES["supersession"].default_days == 365 and RT.R.CLASSES["feedback"].default_days == 180
    seen = {"order": []}

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT DISTINCT payload->>'user_id'") and "supersession" in s:
            return [("alice",)]
        if s.startswith("SELECT id::text, extract(epoch") and "supersession" in s:
            return [("t-old", NOW - 400 * D, False), ("t-keep", NOW - 400 * D, True)]
        if s.startswith("DELETE FROM mem_graph_cache"):
            seen["order"].append("graph")
            return []
        if s.startswith("DELETE FROM mem0_memories"):
            seen["order"].append("row")
            return []
        return None
    FAKE_DB.handler = handler
    rep = RT.R.run_class(RT.ADAPTERS["supersession"], {}, "live", now=NOW, retry=False)
    assert (rep.purged, rep.kept) == (1, 1) and seen["order"] == ["graph", "row"]
    dry = RT.R.run_class(RT.ADAPTERS["supersession"], {}, "dry_run", now=NOW)
    assert dry.eligible == 1 and dry.purged == 0
