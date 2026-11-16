"""fact_key supersession across DIFFERENT documents (SPEC: fact-key lineage guard). Fictional data only.

The real `memories._supersede_by_fact_key` runs against a tiny table; FAKE_DB answers its SELECT and UPDATE statements."""
from __future__ import annotations

import json

import pytest

from conftest import CALLERS, FAKE_DB
from mem0api import memories as M
from mem0api import factkey_restore as R

HA = CALLERS["oidc-alice"]
SALARY = "salary_net_monthly"


def P(text, fk, doc, vf, user="alice", source="paperless", created=None, tags=(), **kw):
    p = {"data": text, "user_id": user, "fact_key": fk, "valid_from": vf, "created_at": created or vf + "T10:00:00+00:00",
         "tags": list(tags)}
    if doc:
        p.update(source=source, source_doc_id=doc)
    p.update(kw)
    return p


class Table:
    def __init__(self, rows):
        self.rows = rows
        self.log = []

    def live(self, fk=None):
        return sorted(i for i, p in self.rows.items() if "superseded" not in p["tags"] and (fk is None or p.get("fact_key") == fk))

    def __call__(self, sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT id, payload->>'data', payload->>'valid_from', payload->>'created_at', payload->>'source'"):
            uid, fk = params
            return [(i, p["data"], p.get("valid_from"), p.get("created_at"), p.get("source"), p.get("source_doc_id"))
                    for i, p in self.rows.items() if p["user_id"] == uid and p.get("fact_key") == fk
                    and not ({"superseded", "archived"} & set(p["tags"]))]
        if s.startswith("UPDATE mem0_memories SET payload = payload || %s::jsonb || jsonb_build_object('tags'"):
            stamp, add, rid = params
            p = self.rows[rid]
            if "superseded" not in p["tags"]:
                p.update(json.loads(stamp))
                p["tags"] = p["tags"] + json.loads(add)
            return []
        if "fact_key_related" in s and s.startswith("UPDATE"):
            rel, rid, _ = params
            self.rows[rid]["fact_key_related"] = json.loads(rel)
            return []
        return None


def run(t, user, fk, doc, source="paperless"):
    FAKE_DB.handler = t
    lineage = (source, doc) if doc else None
    return M._supersede_by_fact_key(user, fk, lineage)


@pytest.fixture
def lineage_mode(monkeypatch):
    monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", "lineage")


def payslips():
    return Table({f"s{m:02d}": P(f"Net salary of month {m} is {2000 + m * 10} euro", SALARY, f"slip-{m:02d}", f"2026-{m:02d}-28")
                  for m in range(1, 13)})


def test_legacy_default_collapses_twelve_payslips_to_one(client):
    t = payslips()
    run(t, "alice", SALARY, "slip-12")
    assert t.live(SALARY) == ["s12"]


def test_lineage_mode_keeps_twelve_payslips_live_and_links_them(client, lineage_mode):
    t = payslips()
    for m in range(1, 13):
        run(t, "alice", SALARY, f"slip-{m:02d}")
    assert len(t.live(SALARY)) == 12
    assert set(t.rows["s12"]["fact_key_related"]) <= set(t.rows) - {"s12"} and len(t.rows["s12"]["fact_key_related"]) == M._lineage.RELATED_CAP
    assert all("superseded" not in p["tags"] for p in t.rows.values())


def test_allowlisted_salary_class_restores_the_historic_behaviour(client, lineage_mode, monkeypatch):
    monkeypatch.setenv("FACT_KEY_GLOBAL_CLASSES", "salary_net_monthly")
    t = payslips()
    run(t, "alice", SALARY, "slip-12")
    assert t.live(SALARY) == ["s12"]
    assert t.rows["s01"]["superseded_by"] == "s12" and t.rows["s01"]["superseded_rule"] == "fact_key"


def test_global_class_from_another_document_still_supersedes(client, lineage_mode):
    t = Table({"a1": P("Home address is 1 Test Lane", "contact_home_address", "d1", "2024-01-01"),
               "a2": P("Home address is 9 Sample Road", "home_address", "d2", "2026-01-01"),
               "a3": P("Home address is 5 Demo Street", "home_address", "d3", "2025-01-01")})
    t.rows["a1"]["fact_key"] = "home_address"
    run(t, "alice", "home_address", "d2")
    assert t.live("home_address") == ["a2"]


def test_same_document_lineage_supersedes_even_for_a_non_global_class(client, lineage_mode):
    t = Table({"x1": P("Account ref 111", "mandate_reference", "doc-1", "2026-03-01"),
               "x2": P("Account ref 222", "mandate_reference", "doc-1", "2026-03-02"),
               "y1": P("Account ref 333", "mandate_reference", "doc-2", "2026-03-03")})
    run(t, "alice", "mandate_reference", "doc-1")
    assert t.live("mandate_reference") == ["x2", "y1"]       # only the doc-1 pair collapsed
    assert t.rows["x1"]["superseded_by"] == "x2"


def test_unknown_new_lineage_never_retires_a_non_global_class(client, lineage_mode):
    t = Table({"x1": P("Pet name Rex", "pet_name", "doc-1", "2026-03-01"), "x2": P("Pet name Fido", "pet_name", None, "2026-03-02")})
    run(t, "alice", "pet_name", None)
    assert t.live("pet_name") == ["x1", "x2"]


def test_first_ingest_bulk_scenario_retires_nothing_across_documents(client, lineage_mode):
    t = Table({f"b{i}": P(f"Mandate number {i}", "direct_debit_mandate_reference", f"doc-{i}", "2026-02-01") for i in range(40)})
    for i in range(40):
        run(t, "alice", "direct_debit_mandate_reference", f"doc-{i}")
    assert len(t.live("direct_debit_mandate_reference")) == 40


def test_people_never_mix(client, lineage_mode):
    t = Table({"a": P("Employer Acme", "employer", "d1", "2025-01-01"), "b": P("Employer Zenith", "employer", "d2", "2026-01-01", user="bob")})
    assert run(t, "alice", "employer", "d1") == []
    assert t.live("employer") == ["a", "b"]


def test_sweep_ignores_non_global_classes_in_lineage_mode(client, lineage_mode):
    t = Table({"p1": P("Pet Rex", "pet_name", "d1", "2026-01-01"), "p2": P("Pet Fido", "pet_name", "d2", "2026-02-01"),
               "e1": P("Employer A", "employer", "d1", "2025-01-01"), "e2": P("Employer B", "employer", "d2", "2026-01-01")})

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT payload->>'user_id', payload->>'fact_key', count(*)"):
            return [("alice", "pet_name", 2), ("alice", "employer", 2)]
        if s.startswith("SELECT id, payload->>'data', payload->>'valid_from', payload->>'created_at' FROM"):
            uid, fk = params
            return [(i, p["data"], p["valid_from"], p["created_at"]) for i, p in t.rows.items() if p.get("fact_key") == fk]
        return None
    FAKE_DB.handler = handler
    r = client.post("/v1/memories/supersede-sweep?user_id=alice", headers=HA)
    assert [g["fact_key"] for g in r.json()["dettaglio"]] == ["employer"]


# ── dry-run / restore ───────────────────────────────────────────────────────────

def test_buckets_cover_every_case():
    L = M._lineage
    lin = L.lineage_of
    cases = [
        (("Rate 100", "Rate 200", lin("p", "1"), lin("p", "2"), "mandate_reference"), "restore_candidate"),
        (("Rate 100", "Rate 100", lin("p", "1"), lin("p", "2"), "mandate_reference"), "keep_same_text"),
        (("Rate 100 per month", "Monthly rate is 100", lin("p", "1"), lin("p", "2"), "mandate_reference"), "keep_same_digits"),
        (("Pet Rex", "Pet Fido", lin("p", "1"), lin("p", "2"), "pet_name"), "undecidable_no_digits"),
        (("Rate 100", "Rate 200", lin("p", "1"), lin("p", "1"), "mandate_reference"), "keep_same_lineage"),
        (("Address 1", "Address 2", lin("p", "1"), lin("p", "2"), "contact_home_address"), "keep_global_class"),
        (("Rate 100", None, None, None, "mandate_reference"), "skip_survivor_missing"),
    ]
    for args, want in cases:
        assert L.restore_bucket(*args) == want
    assert L.restore_bucket("Rate 1", "Rate 2", None, None, "mandate_reference", same_person=False) == "skip_cross_person"
    assert L.restore_bucket("a", "b", None, None, "mandate_reference", classes=["mandate_reference"]) == "keep_global_class"


def test_class_label_hides_keys_outside_the_prompt_vocabulary():
    L = M._lineage
    assert L.class_label("contact_home_address") == "home_address"
    lab = L.class_label("property_owner_12_example_street")
    assert lab.startswith("other_") and "street" not in lab


def _restore_table():
    rows = {
        "s1": P("Mandate 111", "direct_debit_mandate_reference", "d1", "2026-01-01", tags=["superseded"], superseded_by="s9", superseded_at="2026-10-25"),
        "s2": P("Mandate 222", "direct_debit_mandate_reference", "d2", "2026-01-02", tags=["superseded"], superseded_by="s9", superseded_at="2026-10-25"),
        "s3": P("Home 1", "home_address", "d1", "2025-01-01", tags=["superseded"], superseded_by="s8", superseded_at="2026-10-25"),
        "s4": P("Mandate 999", "direct_debit_mandate_reference", "d4", "2026-01-02", tags=["superseded"], superseded_by="s9", superseded_at="2026-10-25"),
        "s9": P("Mandate 999", "direct_debit_mandate_reference", "d9", "2026-02-01"),
        "s8": P("Home 2", "home_address", "d8", "2026-02-01"),
    }
    return rows


class RestoreTable:
    def __init__(self, rows):
        self.rows, self.updates = rows, []

    def __call__(self, sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s AND COALESCE(payload->>'type'"):
            return [(i, p) for i, p in self.rows.items() if p["user_id"] == params[0] and "superseded" in p["tags"]]
        if s.startswith("SELECT id::text, payload->>'user_id', payload FROM mem0_memories WHERE id::text = ANY"):
            return [(i, self.rows[i]["user_id"], self.rows[i]) for i in params[0] if i in self.rows]
        if s.startswith("UPDATE mem0_memories SET payload = payload || jsonb_build_object("):
            stamp, rid, uid, ptr = params
            p = self.rows[rid]
            if p["user_id"] == uid and "superseded" in p["tags"] and p.get("superseded_by") == ptr:
                p["tags"] = [t for t in p["tags"] if t != "superseded"]
                p.update(restored_at=stamp, restored_from=ptr)
                self.updates.append(rid)
            return []
        return None


def test_restore_dry_run_counts_only_and_apply_is_soft_and_idempotent(client, lineage_mode):
    t = RestoreTable(_restore_table())
    FAKE_DB.handler = t
    r = client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).json()
    assert r["dry_run"] and r["by_bucket"] == {"keep_global_class": 1, "keep_same_text": 1, "restore_candidate": 2}
    assert r["restore_candidates_by_day"] == {"2026-10-25": 2} and t.updates == []
    assert "Mandate" not in json.dumps(r) and "Home" not in json.dumps(r)
    r = client.post("/v1/memories/fact-key-restore?user_id=alice&dry_run=false", headers=HA).json()
    assert r["applied"] == 2 and sorted(t.updates) == ["s1", "s2"]
    s1 = t.rows["s1"]
    assert "superseded" not in s1["tags"] and s1["superseded_by"] == "s9" and s1["restored_from"] == "s9"      # trail kept
    again = client.post("/v1/memories/fact-key-restore?user_id=alice&dry_run=false", headers=HA).json()
    assert again["applied"] == 0


def test_restore_compare_and_set_does_not_touch_a_row_that_moved(client, lineage_mode):
    rows = _restore_table()
    t = RestoreTable(rows)
    FAKE_DB.handler = t
    orig = t.__call__

    def moved(sql, params):
        if sql.lstrip().startswith("UPDATE") and params[1] == "s1":
            rows["s1"]["superseded_by"] = "other"       # someone re-pointed it between the plan and the write
        return orig(sql, params)
    FAKE_DB.handler = moved
    r = client.post("/v1/memories/fact-key-restore?user_id=alice&dry_run=false", headers=HA).json()
    assert "s1" not in t.updates and "superseded" in rows["s1"]["tags"] and "s2" in t.updates


def test_apply_is_refused_while_the_server_is_in_legacy_mode_but_dry_run_works(client):
    t = RestoreTable(_restore_table())
    FAKE_DB.handler = t
    r = client.post("/v1/memories/fact-key-restore?user_id=alice&dry_run=false", headers=HA)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "fact_key.restore_needs_lineage_mode" and t.updates == []
    assert client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).status_code == 200


def test_a_row_retired_by_another_path_is_never_a_candidate(client):
    rows = _restore_table()
    rows["s9"]["fact_key"] = "some_other_key"                 # survivor does not share the key: not this rule's retirement
    FAKE_DB.handler = RestoreTable(rows)
    r = client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).json()
    assert r["by_bucket"].get("restore_candidate", 0) == 0 and r["by_bucket"]["skip_other_path"] == 3


def test_years_and_dates_do_not_make_a_value_different():
    L = M._lineage
    assert L.digit_signature("Born 02/01/2000, in office since 2024") == L.digit_signature("Born 2000-01-02")
    assert L.restore_bucket("Rent 900 since 2023", "Rent 900 since 2024", None, None, "rent_monthly") == "keep_same_digits"
    assert L.restore_bucket("Rent 900", "Rent 950", None, None, "rent_monthly") == "restore_candidate"


def test_restore_requires_a_person_and_is_bound_to_it(client):
    assert client.post("/v1/memories/fact-key-restore", headers=HA).status_code == 422
    assert client.post("/v1/memories/fact-key-restore?user_id=alice", headers=CALLERS["oidc-bob"]).status_code == 403
