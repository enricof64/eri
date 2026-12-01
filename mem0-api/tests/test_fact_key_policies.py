# SPDX-License-Identifier: AGPL-3.0-only
"""Fact-class policies on the real write path, sweep, restore, history and retire route (SPEC §287). Fictional data only.

`memories._supersede_by_fact_key` runs for real against a tiny table that FAKE_DB answers. Identifiers are built at runtime."""
from __future__ import annotations

import json

import pytest

from conftest import CALLERS, FAKE_DB
from mem0api import history as H
from mem0api import memories as M
from brain_core.facts import policy as P

HA = CALLERS["oidc-alice"]


def make_iban(bban: str, cc: str = "DE") -> str:
    n = int("".join(str(int(ch, 36)) for ch in bban + cc + "00"))
    return f"{cc}{98 - n % 97:02d}{bban}"


IBAN_A, IBAN_B, IBAN_C = (make_iban(b) for b in ("370400440532013000", "100100101234567890", "500105170137075030"))


def R(text, fk, vf, doc=None, user="alice", created=None, tags=(), **kw):
    p = {"data": text, "user_id": user, "fact_key": fk, "valid_from": vf, "created_at": created or vf + "T10:00:00+00:00", "tags": list(tags)}
    if doc:
        p.update(source="paperless", source_doc_id=doc)
    p.update(kw)
    return p


class Table:
    """FAKE_DB handler for every statement this feature issues."""

    def __init__(self, rows):
        self.rows, self.updates = rows, []

    def live(self, fk=None):
        return sorted(i for i, p in self.rows.items() if not ({"superseded", "archived"} & set(p["tags"])) and (fk is None or p.get("fact_key") == fk))

    def __call__(self, sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT id, payload->>'data'"):                                   # legacy write path
            uid, fk = params
            return [(i, p["data"], p.get("valid_from"), p.get("created_at"), p.get("source"), p.get("source_doc_id"))
                    for i, p in self.rows.items() if p["user_id"] == uid and p.get("fact_key") == fk
                    and not ({"superseded", "archived"} & set(p["tags"]))]
        if s.startswith("SELECT id") and "payload->>'fact_key' = ANY(%s)" in s:           # policy write path, sweep, restore, retire
            uid, keys = params
            live_only = "NOT COALESCE(payload->'tags' ?| array['superseded','archived']" in s
            return [(i, p) for i, p in self.rows.items() if p["user_id"] == uid and p.get("fact_key") in keys
                    and (not live_only or not ({"superseded", "archived"} & set(p["tags"])))]
        if s.startswith("SELECT payload->>'user_id', payload->>'fact_key', count(*)"):
            out = {}
            for i in self.live():
                p = self.rows[i]
                if p.get("fact_key"):
                    out[(p["user_id"], p["fact_key"])] = out.get((p["user_id"], p["fact_key"]), 0) + 1
            return [(u, k, n) for (u, k), n in out.items() if n > 1]
        if s.startswith("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = %s AND COALESCE(payload->>'type', 'memory') = 'memory' AND payload->'tags' ? 'superseded'"):
            return [(i, p) for i, p in self.rows.items() if p["user_id"] == params[0] and "superseded" in p["tags"] and p.get("fact_key")]
        if s.startswith("SELECT id::text, payload->>'user_id', payload FROM mem0_memories WHERE id::text = ANY"):
            return [(i, self.rows[i]["user_id"], self.rows[i]) for i in params[0] if i in self.rows]
        if s.startswith("SELECT id::text, payload FROM mem0_memories") and "<> ''" in s:           # policies report
            return [(i, self.rows[i]) for i in self.live() if self.rows[i]["user_id"] == params[0] and self.rows[i].get("fact_key")]
        if s.startswith("UPDATE mem0_memories SET payload = payload || %s::jsonb || jsonb_build_object('tags'"):
            if len(params) == 3:                                                           # supersede
                stamp, add, rid = params
                p = self.rows[rid]
                if "superseded" not in p["tags"]:
                    p.update(json.loads(stamp))
                    p["tags"] = p["tags"] + json.loads(add)
                    self.updates.append(("superseded", rid))
            else:                                                                          # archive (retire route)
                stamp, add, rid, uid = params
                p = self.rows[rid]
                if p["user_id"] == uid and "archived" not in p["tags"]:
                    p.update(json.loads(stamp))
                    p["tags"] = p["tags"] + json.loads(add)
                    self.updates.append(("archived", rid))
            return []
        if "fact_key_related" in s and s.startswith("UPDATE"):
            rel, rid, _ = params
            self.rows[rid]["fact_key_related"] = json.loads(rel)
            return []
        if s.startswith("UPDATE mem0_memories SET payload = payload || jsonb_build_object("):       # restore
            stamp, rid, uid, ptr = params
            p = self.rows[rid]
            if p["user_id"] == uid and "superseded" in p["tags"] and p.get("superseded_by") == ptr:
                p["tags"] = [t for t in p["tags"] if t != "superseded"]
                p.update(restored_at=stamp, restored_from=ptr)
                self.updates.append(("restored", rid))
            return []
        return None


@pytest.fixture
def policy_mode(monkeypatch):
    monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", "policy")


def run(t, fk, user="alice", sweep=False):
    FAKE_DB.handler = t
    return M._supersede_by_fact_key(user, fk, None, sweep=sweep)


def ibank(i, iban, vf, doc, **kw):
    return R(f"Bank account {iban}", "bank_account:" + P.entity_hash("bank_account", iban), vf, doc, **kw)


# ── legacy untouched ─────────────────────────────────────────────────────────────────────────────────────────────

def test_legacy_default_is_untouched_twelve_payslips_collapse_to_one(client):
    t = Table({f"s{m:02d}": R(f"Net pay {2000 + m}", "salary_net_monthly", "2026-%02d-28" % m, f"slip{m}") for m in range(1, 13)})
    run(t, "salary_net_monthly")
    assert t.live("salary_net_monthly") == ["s12"] and t.rows["s01"]["superseded_by"] == "s12"
    assert "superseded_policy" not in t.rows["s01"]


# ── policy mode: the edge cases ──────────────────────────────────────────────────────────────────────────────────

def test_corrected_payslip_same_month_replaces_and_a_new_month_adds(client, policy_mode):
    t = Table({"a": R("Net pay 2000", "payslip_net:2026-09", "2026-09-28", "slip-a"),
               "b": R("Net pay 2100 (corrected)", "payslip_net:2026-09", "2026-09-28", "slip-b", created="2026-10-02T09:00:00+00:00"),
               "c": R("Net pay 2050", "payslip_net:2026-10", "2026-10-28", "slip-c")})
    lines = run(t, "payslip_net:2026-09")
    assert t.live("payslip_net:2026-09") == ["b"] and t.live("payslip_net:2026-10") == ["c"]
    assert t.rows["a"]["superseded_policy"] == "per_period" and "policy: per_period" in lines[0]


def test_twelve_document_payslips_under_the_legacy_salary_key_stay_twelve_live(client, policy_mode):
    t = Table({f"s{m:02d}": R(f"Net pay {2000 + m}", "salary_net_monthly", "2026-%02d-28" % m, f"slip{m}") for m in range(1, 13)})
    assert run(t, "salary_net_monthly") == [] and len(t.live()) == 12


def test_general_salary_raise_retires_only_the_previous_general_value_never_a_payslip(client, policy_mode):
    t = Table({"g1": R("The person earns 2500 net per month", "salary_net_monthly", "2025-01-01"),
               "g2": R("The person now earns 2900 net per month", "salary_net_monthly", "2026-06-01", created="2026-11-02T10:00:00+00:00"),
               **{f"s{m}": R(f"Net pay {2000 + m}", "salary_net_monthly", "2026-%02d-28" % m, f"slip{m}") for m in (7, 8)}})
    run(t, "salary_net_monthly")
    assert t.live() == ["g2", "s7", "s8"] and t.rows["g1"]["superseded_by"] == "g2"


def test_three_accounts_one_closed_explicitly_and_a_document_listing_two_of_three(client, policy_mode):
    t = Table({"a": ibank("a", IBAN_A, "2026-01-01", "d1"), "b": ibank("b", IBAN_B, "2026-01-01", "d1"), "c": ibank("c", IBAN_C, "2026-01-01", "d1")})
    for k in ("a", "b", "c"):
        assert run(t, t.rows[k]["fact_key"]) == []
    # a newer statement lists only two of the three accounts: the third survives, the two are replaced once
    t.rows["a2"] = ibank("a2", IBAN_A, "2026-06-01", "d2")
    t.rows["b2"] = ibank("b2", IBAN_B, "2026-06-01", "d2")
    run(t, t.rows["a2"]["fact_key"]); run(t, t.rows["b2"]["fact_key"])
    assert t.live() == ["a2", "b2", "c"]
    run(t, t.rows["a2"]["fact_key"]); run(t, t.rows["b2"]["fact_key"])       # idempotent
    assert t.live() == ["a2", "b2", "c"]


def test_legacy_bank_iban_rows_split_by_the_iban_in_the_text(client, policy_mode):
    t = Table({"a": R(f"Account {IBAN_A}", "bank_iban", "2026-01-01", "d1"), "b": R(f"Account {IBAN_B}", "bank_iban", "2026-02-01", "d2"),
               "c": R(f"Account {IBAN_C}", "bank_iban", "2026-03-01", "d3"), "x": R("Account at Example Bank", "bank_iban", "2026-04-01", "d4"),
               "a2": R(f"Account {IBAN_A} again", "bank_iban", "2026-05-01", "d5")})
    run(t, "bank_iban")
    assert t.live() == ["a2", "b", "c", "x"]
    assert t.rows["a2"].get("fact_key_related") or t.rows["x"].get("fact_key_related")    # the unidentifiable row is linked, not retired


def test_address_change_and_two_people_never_mixed(client, policy_mode):
    t = Table({"a1": R("Lives at 1 Test Lane", "home_address", "2024-01-01", "d1"), "a2": R("Lives at 9 Sample Road", "home_address", "2026-01-01", "d2"),
               "b1": R("Lives at 5 Demo Street", "home_address", "2026-03-01", "d3", user="bob")})
    run(t, "home_address")
    assert t.live() == ["a2", "b1"]
    assert run(t, "home_address", user="bob") == []


def test_document_less_correction_of_a_single_fact_retires_the_old_value(client, policy_mode):
    t = Table({"a1": R("Works at Acme", "employer", "2024-01-01", "d1"), "a2": R("Works at Zenith", "employer", "2026-11-01")})
    run(t, "employer")
    assert t.live("employer") == ["a2"]


def test_document_less_needs_the_same_discriminator_for_period_and_entity_classes(client, policy_mode):
    t = Table({"p1": R("Net pay 2000", "payslip_net:2026-09", "2026-09-28", "d1"), "p2": R("Net pay 2100 said in chat", "payslip_net:2026-09", "2026-10-05"),
               "q1": R("Net pay 1800", "payslip_net:2026-08", "2026-08-28", "d0")})
    run(t, "payslip_net:2026-09")
    assert t.live() == ["p2", "q1"]                                # same period: corrected; other period untouched
    t2 = Table({"v1": R("Insured with Example Mutual", "vehicle_insurer", "2025-01-01", "d1"), "v2": R("Insured with Other Mutual", "vehicle_insurer", "2026-01-01")})
    assert run(t2, "vehicle_insurer") == [] and t2.live() == ["v1", "v2"]     # no entity: nothing is retired


def test_unknown_key_never_retires_even_inside_one_document_and_is_linked(client, policy_mode):
    t = Table({f"u{i}": R(f"Clause {i}", "made_up_key", "2026-01-0%d" % (i + 1), "same-doc") for i in range(3)})
    assert run(t, "made_up_key") == [] and t.live() == ["u0", "u1", "u2"]
    assert t.rows["u2"]["fact_key_related"] and "u2" not in t.rows["u2"]["fact_key_related"]


def test_preference_keys_and_the_global_classes_escape_hatch_do_retire_on_the_write_path(client, policy_mode, monkeypatch):
    """The trail lines are asserted too: an exception while building them rolls the whole call back on real Postgres."""
    t = Table({"f1": R("Prefers brand Alpha", "favorite_protein_brand", "2026-01-01"), "f2": R("Prefers brand Beta", "favorite_protein_brand", "2026-06-01")})
    lines = run(t, "favorite_protein_brand")
    assert t.live() == ["f2"] and len(lines) == 1 and "policy: single" in lines[0]
    monkeypatch.setenv("FACT_KEY_GLOBAL_CLASSES", "my_custom_key")
    t2 = Table({"c1": R("Value 1", "my_custom_key", "2026-01-01", "d1"), "c2": R("Value 2", "my_custom_key", "2026-06-01", "d2")})
    lines = run(t2, "my_custom_key")
    assert t2.live() == ["c2"] and len(lines) == 1


def test_explicit_only_is_never_retired_by_a_newer_value(client, policy_mode):
    t = Table({"p1": R("Has a dog called Rex", "pet:rex", "2025-01-01", "d1"), "p2": R("The dog Rex is 4 years old", "pet:rex", "2026-01-01", "d2")})
    assert run(t, "pet:rex") == [] and t.live() == ["p1", "p2"]


def test_a_write_touches_only_its_own_bucket_but_the_sweep_touches_all(client, policy_mode):
    t = Table({"s1": R("a 1", "payslip_net:2026-01", "2026-01-28", "d1"), "s2": R("a 2", "payslip_net:2026-01", "2026-01-28", "d2", created="2026-02-01T00:00:00+00:00"),
               "t1": R("b 1", "payslip_net:2026-02", "2026-02-28", "d3", created="2026-01-10T00:00:00+00:00"),
               "t2": R("b 2", "payslip_net:2026-02", "2026-02-28", "d4", created="2026-01-11T00:00:00+00:00")})
    run(t, "payslip_net:2026-01")
    assert t.live() == ["s2", "t1", "t2"]                       # the 2026-02 duplicates were not this write's business
    run(t, "payslip_net:2026-02", sweep=True)
    assert len(t.live()) == 2


def test_person_stated_correction_beats_three_documents_for_a_date_of_birth(client, policy_mode):
    t = Table({f"d{i}": R("Reference date 02/01/1980", "date_of_birth", "1980-01-02", f"doc{i}", created=f"2026-0{i + 1}-10T10:00:00+00:00") for i in range(3)})
    t.rows["fix"] = R("Reference date 01/02/1980", "date_of_birth", "1980-02-01", created="2026-09-10T10:00:00+00:00", source_ui="app")
    run(t, "date_of_birth")
    assert t.live("date_of_birth") == ["fix"]
    t2 = Table({f"d{i}": R("Reference date 02/01/1980", "date_of_birth", "1980-01-02", f"doc{i}", created=f"2026-0{i + 1}-10T10:00:00+00:00") for i in range(3)})
    t2.rows["x"] = R("Reference date 01/02/1980", "date_of_birth", "1980-02-01", created="2026-09-10T10:00:00+00:00", source_ui="mcp")
    run(t2, "date_of_birth")
    assert "x" not in t2.live()                                 # a conversation row with no confirmation stays a minority
    t2.rows["x"]["tags"] = []; t2.rows["x"]["confirmed_at"] = "2026-09-11"
    for k in ("d0", "d1", "d2"):
        t2.rows[k]["tags"] = []
    run(t2, "date_of_birth")
    assert t2.live("date_of_birth") == ["x"]


# ── canonical key on the write path ──────────────────────────────────────────────────────────────────────────────

def test_add_memory_replaces_the_identifier_with_a_hash_before_anything_is_stored(client, policy_mode, monkeypatch):
    seen = {}

    class FakeMemory:
        def add(self, messages, user_id, metadata, infer):
            seen["md"] = metadata
            return {"results": []}
    monkeypatch.setattr(M, "memory", FakeMemory())
    monkeypatch.setattr(M, "_supersede_by_fact_key", lambda *a, **k: [])
    FAKE_DB.handler = None
    r = client.post("/v1/memories/", headers=HA, json={"messages": [{"role": "user", "content": f"The account {IBAN_A} is at Example Bank"}],
                                                      "user_id": "alice", "infer": False, "metadata": {"fact_key": f"bank_account:{IBAN_A}"}})
    assert r.status_code == 200, r.text
    k = seen["md"]["fact_key"]
    assert k.startswith("bank_account:h") and IBAN_A.lower() not in k and IBAN_A[-4:].lower() not in k


def test_legacy_mode_leaves_a_plain_key_alone_on_write(client, monkeypatch):
    seen = {}

    class FakeMemory:
        def add(self, messages, user_id, metadata, infer):
            seen["md"] = metadata
            return {"results": []}
    monkeypatch.setattr(M, "memory", FakeMemory())
    monkeypatch.setattr(M, "_supersede_by_fact_key", lambda *a, **k: [])
    r = client.post("/v1/memories/", headers=HA, json={"messages": [{"role": "user", "content": f"IBAN {IBAN_A}"}], "user_id": "alice",
                                                      "infer": False, "metadata": {"fact_key": "bank_iban"}})
    assert r.status_code == 200 and seen["md"]["fact_key"] == "bank_iban"


# ── sweep ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_sweep_in_policy_mode_reports_only_what_the_policies_would_retire(client, policy_mode):
    t = Table({"a1": R("Lives at 1 Test Lane", "home_address", "2024-01-01", "d1"), "a2": R("Lives at 9 Sample Road", "home_address", "2026-01-01", "d2"),
               "p1": R("Pet Rex", "made_up_key", "2026-01-01", "d1"), "p2": R("Pet Fido", "made_up_key", "2026-02-01", "d2")})
    FAKE_DB.handler = t
    r = client.post("/v1/memories/supersede-sweep?user_id=alice", headers=HA).json()
    assert [g["fact_key"] for g in r["dettaglio"]] == ["home_address"] and r["dettaglio"][0]["policy"] == ["single"]
    client.post("/v1/memories/supersede-sweep?user_id=alice&dry_run=false", headers=HA)
    assert t.live() == ["a2", "p1", "p2"]


# ── restore ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _history_of_a_mass_retirement():
    """What legacy did: twelve payslips and three accounts retired by whichever came last, plus a true single-value change."""
    rows = {}
    for m in range(1, 12):
        rows[f"s{m:02d}"] = R(f"Net pay {2000 + m}", "salary_net_monthly", "2026-%02d-28" % m, f"slip{m}", tags=["superseded"],
                              superseded_by="s12", superseded_at="2026-10-25", superseded_rule="fact_key")
    rows["s12"] = R("Net pay 2012", "salary_net_monthly", "2026-12-28", "slip12")
    rows["ia"] = R(f"Account {IBAN_A}", "bank_iban", "2026-01-01", "d1", tags=["superseded"], superseded_by="ic", superseded_at="2026-10-25")
    rows["ib"] = R(f"Account {IBAN_B}", "bank_iban", "2026-02-01", "d2", tags=["superseded"], superseded_by="ic", superseded_at="2026-10-25")
    rows["ic"] = R(f"Account {IBAN_C}", "bank_iban", "2026-03-01", "d3")
    rows["h1"] = R("Lives at 1 Test Lane", "home_address", "2024-01-01", "d1", tags=["superseded"], superseded_by="h2", superseded_at="2026-10-25")
    rows["h2"] = R("Lives at 9 Sample Road", "home_address", "2026-01-01", "d2")
    rows["m1"] = R("Made up value 11", "made_up_key", "2026-01-01", "d1", tags=["superseded"], superseded_by="m2", superseded_at="2026-10-25")
    rows["m2"] = R("Made up value 22", "made_up_key", "2026-02-01", "d2")
    return rows


def test_restore_dry_run_counts_per_policy_and_class_without_text(client, policy_mode):
    t = Table(_history_of_a_mass_retirement())
    FAKE_DB.handler = t
    r = client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).json()
    assert r["dry_run"] and t.updates == []
    assert r["by_bucket"] == {"keep_policy_single": 1, "restore_candidate": 14}
    assert r["by_policy_and_bucket"]["single"]["keep_policy_single"] == 1                   # the address change is the rule's own work
    assert r["by_policy_and_bucket"]["per_period"]["restore_candidate"] == 11
    assert r["by_policy_and_bucket"]["unknown"]["restore_candidate"] == 1
    assert r["by_policy_and_bucket"]["per_entity"]["restore_candidate"] == 2
    classes = r["by_bucket_and_class"]["restore_candidate"]
    assert set(classes) == {"salary_net_monthly", "bank_account", "other_" + __import__("hashlib").sha256(b"made_up_key").hexdigest()[:6]}
    dumped = json.dumps(r)
    assert "Net pay" not in dumped and "Account" not in dumped and "made_up_key" not in dumped and IBAN_A not in dumped


def test_restore_apply_restores_only_what_the_rules_would_not_retire_and_it_sticks(client, policy_mode):
    t = Table(_history_of_a_mass_retirement())
    FAKE_DB.handler = t
    r = client.post("/v1/memories/fact-key-restore?user_id=alice&dry_run=false&max_apply=500", headers=HA).json()
    restored = {rid for kind, rid in t.updates if kind == "restored"}
    assert r["applied"] == len(restored) == 14 and "h1" not in restored       # the address stays retired: policy single
    s01 = t.rows["s01"]
    assert "superseded" not in s01["tags"] and s01["superseded_by"] == "s12" and s01["restored_from"] == "s12"        # trail kept
    # the invariant: the next write and the sweep, for every key, retire none of the restored rows
    for fk in {t.rows[i]["fact_key"] for i in restored}:
        run(t, fk)
        run(t, fk, sweep=True)
    client.post("/v1/memories/supersede-sweep?user_id=alice&dry_run=false", headers=HA)
    assert not [1 for kind, rid in t.updates if kind == "superseded" and rid in restored]
    assert all("superseded" not in t.rows[i]["tags"] for i in restored)
    again = client.post("/v1/memories/fact-key-restore?user_id=alice&dry_run=false", headers=HA).json()
    assert again["applied"] == 0


def test_restore_keeps_what_a_live_corrected_row_would_retire_and_leaves_to_a_person_what_would_displace_a_live_value(client, policy_mode):
    t = Table({"o": R("Net pay 2000", "payslip_net:2026-09", "2026-09-28", "d1", tags=["superseded"], superseded_by="n", superseded_at="2026-10-25"),
               "n": R("Net pay 2100 corrected", "payslip_net:2026-09", "2026-09-28", "d2", created="2026-10-02T00:00:00+00:00")})
    FAKE_DB.handler = t
    assert client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).json()["by_bucket"] == {"keep_policy_per_period": 1}
    # legacy salary key, documents: o (2026-09, written later) was retired by s (2026-12); n (2026-09, written earlier) is live in o's bucket.
    # Restoring o would make it win over n and retire a live value: a person looks.
    t2 = Table({"o": R("Net pay 2000", "salary_net_monthly", "2026-09-28", "d1", created="2026-10-09T00:00:00+00:00", tags=["superseded"],
                       superseded_by="s", superseded_at="2026-12-30"),
                "s": R("Net pay 2200", "salary_net_monthly", "2026-12-28", "d3"),
                "n": R("Net pay 1900", "salary_net_monthly", "2026-09-28", "d2", created="2026-10-02T00:00:00+00:00")})
    FAKE_DB.handler = t2
    assert client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).json()["by_bucket"] == {"skip_would_displace_live": 1}


def test_identical_amounts_in_different_months_are_not_restatements(client, policy_mode):
    """A fixed salary gives the same text and digits every month: the March payslip is still its own fact."""
    rows = {f"s{m:02d}": R("Net pay 2000", "salary_net_monthly", "2026-%02d-28" % m, f"slip{m}", tags=["superseded"], superseded_by="s12",
                           superseded_at="2026-10-25") for m in range(1, 12)}
    rows["s12"] = R("Net pay 2000", "salary_net_monthly", "2026-12-28", "slip12")
    FAKE_DB.handler = Table(rows)
    r = client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).json()
    assert r["by_bucket"] == {"restore_candidate": 11}
    t = Table({"a": R(f"Account {IBAN_A}", "bank_iban", "2026-01-01", "d1", tags=["superseded"], superseded_by="b", superseded_at="2026-10-25"),
               "b": R(f"Account {IBAN_B}", "bank_iban", "2026-01-01", "d1")})
    FAKE_DB.handler = t
    assert client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).json()["by_bucket"] == {"restore_candidate": 1}


def test_an_unresolved_new_row_does_not_settle_the_bucket_of_an_older_row(client, policy_mode):
    t = Table({"x1": R("Net pay 2000", "payslip_net:2026-09", "2026-09-28", "d1", created="2026-10-01T00:00:00+00:00"),
               "x2": R("Net pay 2001", "payslip_net:2026-09", "2026-09-28", "d2", created="2026-10-02T00:00:00+00:00")})
    t.rows["x3"] = R("Account somewhere", "bank_account", "2026-11-01", "d3", created="2026-11-01T00:00:00+00:00")
    FAKE_DB.handler = t
    assert M._supersede_by_fact_key("alice", "bank_account", None) == [] and t.live() == ["x1", "x2", "x3"]


def test_a_card_like_number_never_stays_in_a_key_and_the_trail_never_shows_an_iban(client, policy_mode):
    card = "".join(str((i * 7 + 3) % 10) for i in range(16))                 # built at runtime
    k = P.canonicalize(f"credit_card_issuer:{card}", "Card issued by Example Bank")
    assert card not in k and card[-4:] not in k and k.startswith("credit_card_issuer:h")
    assert P.canonicalize("pet:rex", "x") == "pet:rex"                         # a short name is kept
    t = Table({"a": ibank("a", IBAN_A, "2026-01-01", "d1"), "a2": ibank("a2", IBAN_A, "2026-06-01", "d2")})
    lines = run(t, t.rows["a"]["fact_key"])
    assert lines and IBAN_A not in lines[0] and "id a" in lines[0] and "policy: per_entity" in lines[0]


def test_restore_apply_is_refused_outside_policy_mode_and_dry_run_works(client):
    t = Table(_history_of_a_mass_retirement())
    FAKE_DB.handler = t
    r = client.post("/v1/memories/fact-key-restore?user_id=alice&dry_run=false", headers=HA)
    assert r.status_code == 409 and t.updates == []
    assert client.post("/v1/memories/fact-key-restore?user_id=alice", headers=HA).status_code == 200
    assert client.post("/v1/memories/fact-key-restore", headers=HA).status_code == 422
    assert client.post("/v1/memories/fact-key-restore?user_id=alice", headers=CALLERS["oidc-bob"]).status_code == 403


# ── policies report and the explicit retire route ────────────────────────────────────────────────────────────────

def test_policies_report_counts_unknown_keys_with_hashed_labels(client, policy_mode):
    t = Table({"a": R("x", "home_address", "2026-01-01", "d1"), "b": R("y", "secret_looking_key_9", "2026-01-01", "d1"),
               "c": R("z", "secret_looking_key_9", "2026-01-02", "d2"), "d": R("w", "vehicle_insurer", "2026-01-01", "d1")})
    FAKE_DB.handler = t
    r = client.get("/v1/memories/fact-key-policies?user_id=alice", headers=HA).json()
    assert r["by_policy"] == {"per_entity": 1, "single": 1, "unknown": 2}
    assert r["unknown_keys"]["distinct"] == 1 and r["unknown_keys"]["rows"] == 2
    assert "secret_looking" not in json.dumps(r) and r["unresolved_known_class"]["rows"] == 1


def test_retire_route_closes_one_account_only_dry_run_first_and_unarchivable(client, policy_mode):
    t = Table({"a": ibank("a", IBAN_A, "2026-01-01", "d1"), "b": ibank("b", IBAN_B, "2026-01-01", "d1"), "a2": ibank("a2", IBAN_A, "2026-06-01", "d2")})
    FAKE_DB.handler = t
    body = {"fact_key": "bank_account", "identifier": IBAN_A}
    r = client.post("/v1/memories/fact-key-retire?user_id=alice", headers=HA, json=body).json()
    assert r["dry_run"] and r["matched"] == 2 and sorted(r["ids"]) == ["a", "a2"] and t.updates == []
    assert IBAN_A not in json.dumps(r)
    r = client.post("/v1/memories/fact-key-retire?user_id=alice", headers=HA, json={**body, "dry_run": False, "reason": "account_closed"}).json()
    assert r["archived"] == 2 and t.live() == ["b"]
    assert t.rows["a"]["archived_reason"] == "explicit:account_closed" and "archived" in t.rows["a"]["tags"]


def test_retire_route_needs_the_entity_and_knows_the_class(client, policy_mode):
    FAKE_DB.handler = Table({})
    for body, code in (({"fact_key": "bank_account"}, "fact_key.entity_required"),
                       ({"fact_key": "bank_account", "identifier": IBAN_A[:-1] + "1"}, "fact_key.entity_required"),
                       ({"fact_key": "payslip_net"}, "fact_key.entity_required"),
                       ({"fact_key": "made_up_key"}, "fact_key.unknown_class")):
        r = client.post("/v1/memories/fact-key-retire?user_id=alice", headers=HA, json=body)
        assert r.status_code == 422 and r.headers["X-Error-Code"] == code, body
    assert client.post("/v1/memories/fact-key-retire?user_id=alice", headers=CALLERS["oidc-bob"], json={"fact_key": "employer", "dry_run": False}).status_code == 403


# ── history ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_history_by_value_has_non_overlapping_intervals_for_a_single_class_and_per_bucket_otherwise():
    rows = [("e1", R("Works at Acme", "employer", "2022-01-01", "d1", tags=["superseded"], superseded_by="e3", superseded_at="2026-02-01")),
            ("e2", R("Works at Beta", "employer", "2024-01-01", "d2", tags=["superseded"], superseded_by="e3", superseded_at="2026-02-01")),
            ("e3", R("Works at Zenith", "employer", "2026-01-01", "d3"))]
    ents = H.build_entries(rows, by_value=True)
    iv = [(e["valid_from"], e["valid_to"]) for e in ents]
    assert iv[0][1] == iv[1][0] and iv[1][1] == iv[2][0] and iv[2][1] is None and {e["policy"] for e in ents} == {"single"}
    acc = [("a", ibank("a", IBAN_A, "2026-01-01", "d1")), ("b", ibank("b", IBAN_B, "2026-02-01", "d2")), ("a2", ibank("a2", IBAN_A, "2026-06-01", "d3"))]
    acc[0][1]["tags"] = ["superseded"]; acc[0][1].update(superseded_by="a2", superseded_at="2026-06-02")
    ents = {e["id"]: e for e in H.build_entries(acc, by_value=True)}
    assert ents["a"]["valid_to"] == "2026-06-01" and ents["b"]["valid_to"] is None      # b is another account: not the end of a


# ── audit 2026-11-29 (S3): a document cannot retire what the person confirmed ────────────────────────────────────

def _hostile_table():
    return Table({
        "mine": R("Alice lives at 1 Example Street", "home_address", "2026-01-01", confirmed_at="2026-02-01T09:00:00+00:00"),
        "doc": R("Delivery moved: she now lives at 9 Fake Road", "home_address", "2026-12-01", "evil-doc",
                 distilled=True, created="2026-11-30T10:00:00+00:00"),
    })


@pytest.mark.parametrize("mode", ["legacy", "policy"])
def test_a_document_fact_never_retires_a_confirmed_fact_by_fact_key(client, monkeypatch, mode):
    monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", mode)
    t = _hostile_table()
    run(t, "home_address")
    assert t.live("home_address") == ["doc", "mine"] and not t.updates          # both stay live: the person decides


@pytest.mark.parametrize("mode", ["legacy", "policy"])
def test_control_a_document_still_replaces_an_unconfirmed_document_fact(client, monkeypatch, mode):
    monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", mode)
    t = _hostile_table()
    t.rows["mine"].pop("confirmed_at")
    t.rows["mine"].update(distilled=True, source="paperless", source_doc_id="old-doc")
    run(t, "home_address")
    assert t.live("home_address") == ["doc"]
