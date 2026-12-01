# SPDX-License-Identifier: AGPL-3.0-only
"""History of a fact, the supersession report and the chain flattening (SPEC §256). Fictional data only.

FAKE_DB answers the statements of mem0api/history.py over a small table of payloads, so the routes run for real."""
from __future__ import annotations


import pytest

from conftest import CALLERS, FAKE_DB, srv
from mem0api import history as H

HA = CALLERS["oidc-alice"]
HB = CALLERS["oidc-bob"]


def P(text, user="alice", fk="employer", vf=None, created="2026-05-01T10:00:00+00:00", tags=(), **kw):
    p = {"data": text, "user_id": user, "created_at": created, "tags": list(tags)}
    if fk:
        p["fact_key"] = fk
    if vf:
        p["valid_from"] = vf
    p.update(kw)
    return p


class Table:
    def __init__(self, rows):
        self.rows = rows            # id -> payload
        self.updates = []

    def __call__(self, sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT id::text, payload FROM mem0_memories") and "payload->>'fact_key' = %s" in s:
            uid, fk, _ = params
            return [(i, p) for i, p in self.rows.items() if p["user_id"] == uid and p.get("fact_key") == fk]
        if s.startswith("SELECT id::text, payload FROM mem0_memories") and "id::text = ANY(%s)" in s:
            uid, ids = params
            return [(i, self.rows[i]) for i in ids if i in self.rows and self.rows[i]["user_id"] == uid]
        if s.startswith("SELECT id::text, payload FROM mem0_memories") and "superseded_by' = ANY(%s)" in s:
            uid, ids, _ = params
            return [(i, p) for i, p in self.rows.items() if p["user_id"] == uid
                    and (p.get("superseded_by") in ids or p.get("superseded_via") in ids)]
        if "FROM mem0_memories WHERE COALESCE(payload->>'type', 'memory') = 'memory'" in s and s.startswith("SELECT id::text"):
            return [(i, p["user_id"], p.get("superseded_by"), "superseded" in p["tags"], "archived" in p["tags"])
                    for i, p in self.rows.items()]
        if s.startswith("UPDATE mem0_memories SET payload = payload || jsonb_build_object('superseded_via'"):
            term, stamp, rid, uid, old = params
            p = self.rows[rid]
            if p["user_id"] == uid and p.get("superseded_by") == old:
                p.setdefault("superseded_via", p["superseded_by"])
                p["superseded_by"], p["flattened_at"] = term, stamp
                self.updates.append(rid)
            return []
        if "count(*) FILTER (WHERE payload ? 'fact_key')" in s:
            out = {}
            for p in self.rows.values():
                if "superseded" in p["tags"] and p.get("superseded_at", "") >= params[0] and (len(params) < 2 or p["user_id"] == params[1]):
                    k = (p["superseded_at"], p["user_id"])
                    n, nk, no = out.get(k, (0, 0, 0))
                    out[k] = (n + 1, nk + (1 if "fact_key" in p else 0), no + (1 if "outdated_at" in p else 0))
            return [(d, u, n, nk, no) for (d, u), (n, nk, no) in sorted(out.items())]
        return None


@pytest.fixture
def table():
    rows = {
        "e1": P("Alice works at Nordwick Labs.", vf="2025-01-10", tags=["superseded"], superseded_by="e2", superseded_at="2025-09-05"),
        "e2": P("Alice works at Helix Orchard.", vf="2025-09-01", tags=["superseded"], superseded_by="e3", superseded_at="2026-03-10",
                provenance={"kind": "stated"}),
        "e3": P("Alice works at Brightmill.", vf="2026-03-01", tags=[], distilled=True, confidence=0.9, source_doc_id="d1",
                created="2026-03-05T08:00:00+00:00"),
        "b1": P("Bob works at Quarzo Systems.", user="bob", vf="2025-02-01"),
    }
    t = Table(rows)
    FAKE_DB.handler = t
    srv.memory.seed("e1", "alice", "x")
    srv.memory.seed("e2", "alice", "x")
    srv.memory.seed("e3", "alice", "x")
    srv.memory.seed("b1", "bob", "x")
    return t


def test_fact_history_is_ordered_and_dates_say_where_they_come_from(client, table):
    r = client.get("/v1/memories/history?user_id=alice&fact_key=employer", headers=HA)
    assert r.status_code == 200, r.text
    es = r.json()["entries"]
    assert [e["id"] for e in es] == ["e1", "e2", "e3"]
    assert [e["state"] for e in es] == ["superseded", "superseded", "live"]
    # valid_to: the successor's valid_from when both are reliable, else the day ERI learned of the change
    assert (es[0]["valid_to"], es[0]["valid_to_source"]) == ("2025-09-01", "successor_valid_from")
    assert (es[1]["valid_to"], es[1]["valid_to_source"]) == ("2026-03-01", "successor_valid_from")
    assert es[2]["valid_to"] is None and es[2]["valid_to_source"] is None
    assert es[0]["valid_from_source"] == "payload" and es[0]["superseded_path"] == "fact_key"
    assert es[1]["provenance"]["kind"] == "stated" and es[1]["provenance"]["inferred"] is False
    assert es[2]["provenance"]["kind"] == "document"
    assert "RECORDED" in r.json()["note"]
    assert all(p[0] == "alice" for _, p in FAKE_DB.executed if p)


def test_ingestion_stamp_is_not_a_reliable_start_and_falls_back_to_superseded_at(client, table):
    table.rows["e3"]["valid_from"] = "2026-03-05"          # equals the creation day of a DISTILLED row
    r = client.get("/v1/memories/history?user_id=alice&fact_key=employer", headers=HA)
    es = {e["id"]: e for e in r.json()["entries"]}
    assert es["e3"]["valid_from_reliable"] is False
    assert (es["e2"]["valid_to"], es["e2"]["valid_to_source"]) == ("2026-03-10", "superseded_at")


def test_equal_text_is_flagged_not_claimed_as_a_change(client, table):
    table.rows["e2"]["data"] = table.rows["e1"]["data"]
    es = client.get("/v1/memories/history?user_id=alice&fact_key=employer", headers=HA).json()["entries"]
    assert [e["same_text_as_previous"] for e in es] == [False, True, False]


def test_history_never_mixes_people_and_a_member_cannot_read_another_scope(client, table):
    es = client.get("/v1/memories/history?user_id=bob&fact_key=employer", headers=HB).json()["entries"]
    assert [e["id"] for e in es] == ["b1"]
    assert client.get("/v1/memories/history?user_id=alice&fact_key=employer", headers=HB).status_code == 403
    assert client.get("/v1/memories/e1/history", headers=HB).status_code == 403
    assert client.get("/v1/memories/history?user_id=alice", headers=HA).status_code == 422


def test_chain_by_id_walks_both_ways_and_stops_at_the_person_boundary(client, table):
    # the middle node: predecessor e1 and successor e3 are both found
    es = client.get("/v1/memories/e2/history", headers=HA).json()["entries"]
    assert [e["id"] for e in es] == ["e1", "e2", "e3"]
    # a link to another person's row is never followed
    table.rows["e3"]["superseded_by"] = "b1"
    table.rows["e3"]["tags"] = ["superseded"]
    es = client.get("/v1/memories/e2/history", headers=HA).json()["entries"]
    assert [e["id"] for e in es] == ["e1", "e2", "e3"]
    assert "b1" not in {e["id"] for e in es}
    # a link to a missing row ends the chain without an error
    table.rows["e3"]["superseded_by"] = "gone"
    assert client.get("/v1/memories/e1/history", headers=HA).status_code == 200


# ── flattening ─────────────────────────────────────────────────────────────────

def _chain(n, user="alice"):
    """c0 -> c1 -> ... -> c{n-1}, the last one live."""
    rows = {f"c{i}": (user, f"c{i + 1}", True, False) for i in range(n - 1)}
    rows[f"c{n - 1}"] = (user, None, False, False)
    return rows


def test_plan_flatten_chains_and_edge_cases():
    rows = _chain(4)
    pl = H.plan_flatten(rows)
    assert {(a, c, h) for a, _, c, h in pl["candidates"]} == {("c0", "c3", 3), ("c1", "c3", 2)}
    assert pl["direct"] == 1 and pl["max_hops"] == 3
    rows["m0"] = ("alice", "nowhere", True, False)
    rows["x0"] = ("alice", "o0", True, False)
    rows["o0"] = ("bob", None, False, False)
    rows["y0"], rows["y1"] = ("alice", "y1", True, False), ("alice", "y0", True, False)
    rows["a0"], rows["a1"] = ("alice", "a1", True, False), ("alice", None, False, True)
    pl = H.plan_flatten(rows)
    sk = pl["skipped"]
    assert sk["missing"] == ["m0"] and sk["cross_person"] == ["x0"] and sorted(sk["cycle"]) == ["y0", "y1"]
    assert sk["terminal_not_live"] == ["a0"]
    assert all(c[0] not in {"m0", "x0", "y0", "y1", "a0"} for c in pl["candidates"])
    # another person is never planned
    assert H.plan_flatten(rows, "bob")["candidates"] == []


def test_plan_flatten_depth_cap():
    pl = H.plan_flatten(_chain(H.MAX_HOPS + 5))
    assert pl["skipped"]["depth_cap"], "a chain longer than the cap is reported, not followed"


def _chain_table():
    rows = {f"c{i}": P(f"v{i}", fk=None, tags=["superseded"], superseded_by=f"c{i + 1}", superseded_at="2026-01-01") for i in range(4)}
    rows["c4"] = P("v4", fk=None)
    t = Table(rows)
    FAKE_DB.handler = t
    return t


def test_flatten_dry_run_writes_nothing_and_counts(client):
    t = _chain_table()
    r = client.post("/v1/memories/flatten-chains?user_id=alice", headers=HA)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["dry_run"] is True and j["chained"] == 3 and j["superseded_direct"] == 1 and j["max_hops"] == 4
    assert t.updates == [] and not [s for s, _ in FAKE_DB.executed if s.lstrip().upper().startswith("UPDATE")]


def test_flatten_apply_keeps_the_old_pointer_is_capped_and_idempotent(client):
    t = _chain_table()
    r = client.post("/v1/memories/flatten-chains?user_id=alice&dry_run=false&max_apply=2", headers=HA)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 2 and r.json()["remaining"] == 1
    assert t.rows["c0"]["superseded_by"] == "c4" and t.rows["c0"]["superseded_via"] == "c1"
    r = client.post("/v1/memories/flatten-chains?user_id=alice&dry_run=false", headers=HA)
    assert r.json()["applied"] == 1 and r.json()["remaining"] == 0
    again = client.post("/v1/memories/flatten-chains?user_id=alice&dry_run=false", headers=HA).json()
    assert again["chained"] == 0 and again["applied"] == 0
    # nothing deleted, the text is untouched, and the history still shows the immediate successor
    assert len(t.rows) == 5 and t.rows["c0"]["data"] == "v0"
    srv.memory.seed("c0", "alice", "x")
    es = {e["id"]: e for e in client.get("/v1/memories/c0/history", headers=HA).json()["entries"]}
    assert es["c0"]["superseded_by"] == "c1" and es["c0"]["superseded_by_terminal"] == "c4"


def test_flatten_apply_needs_write_on_the_person(client):
    t = _chain_table()
    assert client.post("/v1/memories/flatten-chains?user_id=alice&dry_run=false", headers=HB).status_code == 403
    assert t.updates == []


# ── report ─────────────────────────────────────────────────────────────────────

def test_report_counts_per_day_and_trips_the_alarm(client):
    rows = {f"r{i}": P("t", tags=["superseded"], superseded_by="z", superseded_at="2026-11-10") for i in range(5)}
    rows.update({f"s{i}": P("t", fk=None, tags=["superseded"], superseded_by="z", superseded_at="2026-11-12", outdated_at="x")
                 for i in range(2)})
    FAKE_DB.handler = Table(rows)
    r = client.get("/v1/memories/supersession-report?user_id=alice&days=3650&threshold=4", headers=HA).json()
    assert [d["date"] for d in r["daily"]] == ["2026-11-10", "2026-11-12"]
    assert r["daily"][0]["total"] == 5 and r["daily"][0]["with_fact_key"] == 5
    assert r["daily"][1]["outdated_by_person"] == 2
    assert r["alarm"] == {"threshold": 4, "days_over": ["2026-11-10"], "tripped": True}
    assert r["total"] == 7
    ok = client.get("/v1/memories/supersession-report?user_id=alice&days=3650&threshold=10", headers=HA).json()
    assert ok["alarm"]["tripped"] is False


# ── walks, late arrivals, stale pointers ──────────────────────────────────────

def test_chain_from_the_terminal_returns_every_predecessor_and_fan_in(client):
    """A chain of 6 queried from its LIVE end, plus two rows that both point at one node (production is mostly trees)."""
    rows = {f"k{i}": P(f"v{i}", fk=None, tags=["superseded"], superseded_by=f"k{i + 1}", superseded_at="2026-01-01") for i in range(5)}
    rows["k5"] = P("v5", fk=None)
    rows["f1"] = P("fan1", fk=None, tags=["superseded"], superseded_by="k2", superseded_at="2026-01-01")
    rows["f2"] = P("fan2", fk=None, tags=["superseded"], superseded_by="k2", superseded_at="2026-01-01")
    rows["other"] = P("not mine", user="bob", fk=None, tags=["superseded"], superseded_by="k5", superseded_at="2026-01-01")
    FAKE_DB.handler = Table(rows)
    for rid in rows:
        srv.memory.seed(rid, rows[rid]["user_id"], "x")
    es = client.get("/v1/memories/k5/history", headers=HA).json()["entries"]
    assert {e["id"] for e in es} == {"k0", "k1", "k2", "k3", "k4", "k5", "f1", "f2"}
    # from a leaf the whole connected component is found too
    assert {e["id"] for e in client.get("/v1/memories/k0/history", headers=HA).json()["entries"]} == \
        {"k0", "k1", "k2", "k3", "k4", "k5", "f1", "f2"}


def test_late_arriving_old_value_does_not_overlap_the_value_in_between(client, table):
    """v0 is retired by the CURRENT winner (e3), not by v1: its interval must still end where v1 starts."""
    table.rows["e1"]["superseded_by"] = "e3"
    es = {e["id"]: e for e in client.get("/v1/memories/history?user_id=alice&fact_key=employer", headers=HA).json()["entries"]}
    assert (es["e1"]["valid_to"], es["e1"]["valid_to_source"]) == ("2025-09-01", "successor_valid_from")
    assert es["e1"]["valid_to"] <= es["e2"]["valid_from"]
    # and exactly one value covers any date
    covering = [e["id"] for e in es.values() if e["valid_from"] <= "2025-12-01" and (not e["valid_to"] or "2025-12-01" < e["valid_to"])]
    assert covering == ["e2"]


def test_a_row_put_back_alive_does_not_show_a_successor(client, table):
    table.rows["e1"]["tags"] = []                       # re-livened by a fact-key reassignment; the pointers stay
    es = {e["id"]: e for e in client.get("/v1/memories/history?user_id=alice&fact_key=employer", headers=HA).json()["entries"]}
    assert es["e1"]["superseded_by"] is None and es["e1"]["state"] == "live"
    ids = [e["id"] for e in client.get("/v1/memories/e2/history", headers=HA).json()["entries"]]
    assert "e1" not in ids                              # e1 no longer points at e2 as a retired value


def test_flatten_apply_needs_an_explicit_person(client):
    t = _chain_table()
    r = client.post("/v1/memories/flatten-chains?dry_run=false", headers=CALLERS["service-all"])
    assert r.status_code == 422 and t.updates == []
