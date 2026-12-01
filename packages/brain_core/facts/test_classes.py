# SPDX-License-Identifier: AGPL-3.0-only
"""The fact class registry and the policy rules (pure; synthetic data; identifiers are built at runtime)."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from brain_core.facts import classes as C
from brain_core.facts import lineage as L
from brain_core.facts import policy as P


def make_iban(bban: str, cc: str = "DE") -> str:
    n = int("".join(str(int(ch, 36)) for ch in bban + cc + "00"))
    return f"{cc}{98 - n % 97:02d}{bban}"


IBAN_A, IBAN_B, IBAN_C = (make_iban(b) for b in ("370400440532013000", "100100101234567890", "500105170137075030"))


def row(i, key, text, vf, doc=None, created=None, **kw):
    p = {"fact_key": key, "data": text, "valid_from": vf, "created_at": created or vf + "T10:00:00+00:00", "tags": []}
    if doc:
        p.update(source="paperless", source_doc_id=doc)
    p.update(kw)
    return (i, p)


def retired(items, target=None, person=None):
    return sorted((lo, w) for lo, w, _, _ in P.plan(items, person or set(), target).retire)


def test_every_class_has_one_policy_and_names_are_unique():
    assert {c.policy for c in C.CLASSES} == set(C.POLICIES)
    assert len(C._BY_NAME) == sum(1 + len(c.aliases) for c in C.CLASSES)
    for c in C.CLASSES:
        assert (c.policy == C.PER_PERIOD) == (c.disc == "period"), c.name
        if c.policy in (C.PER_ENTITY, C.EXPLICIT_ONLY):
            assert c.disc in ("entity", "iban", "id"), c.name


def test_mode_names(monkeypatch):
    monkeypatch.delenv("FACT_KEY_SUPERSEDE_MODE", raising=False)
    assert L.mode() == L.MODE_LEGACY
    for v in ("policy", "lineage", "POLICY"):
        monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", v)
        assert L.mode() == L.MODE_POLICY
    monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", "boh")
    assert L.mode() == L.MODE_LEGACY


def test_resolve_policies_and_area_prefix():
    assert P.resolve("contact_home_address").bucket == ("home_address",)
    assert P.resolve("Home Address").policy == C.SINGLE
    assert P.resolve("favorite_protein_brand").policy == C.SINGLE
    assert P.resolve("payslip_net:2026-09").bucket == ("payslip_net", "2026-09")
    assert P.resolve("payslip_net:2026-9").bucket is None            # not a period
    assert P.resolve("brand_new_thing_42").policy == C.UNKNOWN and not P.resolve("brand_new_thing_42").competes
    assert P.resolve("pet:rex").policy == C.EXPLICIT_ONLY and not P.resolve("pet:rex").competes
    assert P.resolve("pet_name:rex").bucket == ("pet", "rex")          # legacy alias


def test_a_discriminator_on_a_single_class_is_ignored():
    assert P.resolve("home_address:paris").bucket == ("home_address",)
    assert P.canonicalize("home_address:paris") == "home_address"


def test_secret_entity_keys_carry_a_hash_never_the_identifier():
    text = f"Account with IBAN {IBAN_A} at Example Bank"
    k = P.canonicalize(f"bank_account:{IBAN_A}", text)
    assert re.fullmatch(r"bank_account:h[0-9a-f]{10}", k) and IBAN_A.lower() not in k and IBAN_A[-4:].lower() not in k
    assert P.canonicalize(k, text) == k                              # idempotent
    spaced = " ".join(IBAN_A[i:i + 4] for i in range(0, len(IBAN_A), 4))
    assert P.canonicalize("bank_account:" + spaced, f"IBAN {spaced}") == k   # same account, written with spaces
    assert P.canonicalize("bank_iban", text) == k                    # legacy alias is proven by the text
    assert P.canonicalize("bank_iban", text, rewrite_aliases=False) == "bank_iban"


def test_unverifiable_identifiers_are_dropped_not_kept():
    text = f"Account with IBAN {IBAN_A}"
    assert P.canonicalize(f"bank_account:{IBAN_B}", text) == "bank_account"      # key disagrees with the text
    assert P.canonicalize(f"bank_account:{IBAN_A[-4:]}", text) == "bank_account"  # a last-4 is never an identity
    assert P.canonicalize(f"bank_account:{IBAN_A}", "an account, number not written here") == "bank_account"
    assert P.canonicalize(f"bank_account:{IBAN_A}", f"two accounts {IBAN_A} and {IBAN_B}") == "bank_account"
    assert P.resolve("bank_account", text).bucket is not None             # the bare class + the proof in the text identifies the account
    assert P.resolve("bank_account:" + IBAN_A[-4:].lower(), text).bucket is None
    bad = IBAN_A[:-1] + ("0" if IBAN_A[-1] != "0" else "1")                   # fails mod 97
    assert P.extract_iban(f"IBAN {bad}") is None
    assert P.canonicalize("vehicle_plate:ab-123-cd", "The car plate is AB-123-CD").startswith("vehicle_plate:h")
    assert P.canonicalize("vehicle_plate:ab12", "plate AB12") == "vehicle_plate"          # too short to be an identity
    assert P.canonicalize("mystery_class:" + "x" * 20) == "mystery_class"                  # unknown class: no long id kept


def test_legacy_iban_rows_resolve_by_the_text_and_a_new_account_adds():
    a = row("a", "bank_iban", f"Account {IBAN_A}", "2026-01-01", "d1")
    b = row("b", "bank_iban", f"Account {IBAN_B}", "2026-02-01", "d2")
    c = row("c", "bank_iban", f"Account {IBAN_C}", "2026-03-01", "d3")
    nokey = row("n", "bank_iban", "Account at Example Bank, number not written", "2026-04-01", "d4")
    assert retired([a, b, c, nokey]) == []                            # three accounts and an unidentifiable row coexist
    a2 = row("a2", "bank_account:" + P.entity_hash("bank_account", IBAN_A), f"Account {IBAN_A} (statement)", "2026-05-01", "d5")
    assert retired([a, b, c, a2]) == [("a", "a2")]                    # the SAME account re-extracted replaces, once


def test_new_document_listing_two_of_three_accounts_does_not_touch_the_third():
    rows = [row(k, "bank_iban", f"Account {x}", "2026-01-01", "d1") for k, x in (("a", IBAN_A), ("b", IBAN_B), ("c", IBAN_C))]
    rows += [row("a2", "bank_iban", f"Account {IBAN_A}", "2026-06-01", "d2"), row("b2", "bank_iban", f"Account {IBAN_B}", "2026-06-01", "d2")]
    assert retired(rows) == [("a", "a2"), ("b", "b2")] and "c" not in {w for _, w in retired(rows)} | {a for a, _ in retired(rows)}


def test_payslips_per_period_and_corrections():
    slips = [row(f"s{m}", "payslip_net:2026-%02d" % m, f"Net pay {2000 + m}", "2026-%02d-28" % m, f"slip{m}") for m in range(1, 10)]
    assert retired(slips) == []
    fix = row("fix", "payslip_net:2026-09", "Net pay 2999 (corrected)", "2026-09-28", "slip9b", created="2026-10-02T09:00:00+00:00")
    assert retired(slips + [fix]) == [("s9", "fix")]
    no_period = row("np", "payslip_net", "Net pay 2100", "2026-10-28", "slip10")        # period from valid_from
    assert P.resolve_payload(no_period[1]).bucket == ("payslip_net", "2026-10")
    no_doc = row("nd", "payslip_net", "Net pay 2100", "2026-10-28")                      # no document: no period, no bucket
    assert P.resolve_payload(no_doc[1]).bucket is None


def test_legacy_salary_key_is_single_without_a_document_and_per_period_with_one():
    docs = [row(f"p{m}", "salary_net_monthly", f"Net pay {2000 + m}", "2026-%02d-28" % m, f"slip{m}") for m in range(1, 13)]
    assert retired(docs) == []
    old = row("g1", "salary_net_monthly", "I earn 2500 net per month", "2025-01-01", created="2025-01-01T10:00:00+00:00")
    new = row("g2", "salary_net_monthly", "I now earn 2900 net per month", "2026-06-01")
    assert retired(docs + [old, new]) == [("g1", "g2")]            # the raise retires ONLY the previous reference value


def test_single_replaces_across_documents_and_without_a_document():
    a1 = row("a1", "home_address", "Lives at 1 Test Lane", "2024-01-01", "d1")
    a2 = row("a2", "home_address", "Lives at 9 Sample Road", "2026-01-01", "d2")
    a3 = row("a3", "contact_home_address", "Moved to 5 Demo Street", "2026-09-01")      # said in conversation, no document
    a3[1]["fact_key"] = "home_address"
    assert retired([a1, a2, a3]) == [("a1", "a3"), ("a2", "a3")]


def test_unknown_and_explicit_only_never_retire_even_in_the_same_document():
    unk = [row(f"u{i}", "invented_key_x", f"Clause {i}", "2026-01-01", "same-doc") for i in range(3)]
    assert retired(unk) == [] and len(P.plan(unk).unlinked) == 3
    pets = [row("p1", "pet:rex", "Has a dog called Rex", "2025-01-01", "d1"), row("p2", "pet:rex", "The dog Rex is 4", "2026-01-01", "d2")]
    assert retired(pets) == []


def test_entities_without_a_discriminator_coexist():
    v = [row("v1", "vehicle_insurer", "Insured with Example Mutual", "2025-01-01", "d1"),
         row("v2", "vehicle_insurer", "Insured with Other Mutual", "2026-01-01", "d2")]
    assert retired(v) == []


def test_a_write_touches_only_its_own_bucket():
    rows = [row("s1", "payslip_net:2026-01", "a 1", "2026-01-28", "d1"), row("s2", "payslip_net:2026-01", "a 2", "2026-01-28", "d2", created="2026-02-01T00:00:00+00:00"),
            row("t1", "payslip_net:2026-02", "b 1", "2026-02-28", "d3", created="2026-01-10T00:00:00+00:00"), row("t2", "payslip_net:2026-02", "b 2", "2026-02-28", "d4", created="2026-01-15T00:00:00+00:00")]
    assert P.newest_buckets(rows) == {("payslip_net", "2026-01")}
    assert retired(rows, P.newest_buckets(rows)) == [("s1", "s2")]
    assert retired(rows) == [("s1", "s2"), ("t2", "t1")] or retired(rows) == [("s1", "s2"), ("t1", "t2")]


def test_person_statement_beats_the_consensus_of_documents_for_a_dated_fact():
    docs = [row(f"d{i}", "date_of_birth", "Reference date 02/01/1980", "1980-01-02", f"doc{i}", created=f"2026-0{i + 1}-10T10:00:00+00:00") for i in range(3)]
    fix = row("fix", "date_of_birth", "Reference date 01/02/1980", "1980-02-01", created="2026-09-10T10:00:00+00:00")
    assert retired(docs + [fix]) == sorted([("d0", "d2"), ("d1", "d2"), ("fix", "d2")])      # without the rule the person loses
    assert retired(docs + [fix], person={"fix"}) == sorted([("d0", "fix"), ("d1", "fix"), ("d2", "fix")])


def test_two_people_are_the_callers_job_but_buckets_hold_no_person():
    assert P.resolve("employer").bucket == ("employer",)        # callers pass ONE person's rows; the bucket never names a person


def test_class_label_and_known_keys_never_show_discriminators():
    assert C.class_label("bank_account:h1234567890") == "bank_account"
    assert C.class_label("payslip_net:2026-09") == "payslip_net"
    assert C.class_label("casa_somecity").startswith("other_") and "somecity" not in C.class_label("casa_somecity")
    assert C.class_names_only(["bank_account:ha", "bank_account:hb", "payslip_net:2026-09", "home_address", "home_address"]) == \
        ["bank_account", "payslip_net", "home_address"]


def test_variants_cover_aliases_and_area_prefixes():
    v = P.variants("bank_account:habc")
    assert "bank_iban" in v and "finance_bank_iban" in v and "bank_account:habc" in v
    assert "home_address" in P.variants("contact_home_address") and "contact_home_address" in P.variants("home_address")


def test_global_classes_env_stays_an_escape_hatch(monkeypatch):
    monkeypatch.setenv("FACT_KEY_GLOBAL_CLASSES", "payslip_net, my_custom_key")
    assert P.resolve("payslip_net:2026-09").bucket == ("payslip_net",)        # every period collapses: the historic behaviour
    assert P.resolve("my_custom_key").policy == C.SINGLE


# ── the prompt and the server read the same registry ───────────────────────────────────────────────────────────────

def test_rendered_vocabulary_names_every_class_and_only_registry_classes():
    block = C.render_prompt_vocabulary() + "\n" + C.render_prompt_rules()
    for c in C.CLASSES:
        assert c.name in block, c.name
    for p in C.POLICIES:
        assert p in block
    shapes = set(re.findall(r"`([a-z_]+):<", block))
    assert shapes and all(C.lookup(s) is not None for s in shapes)
    for s in shapes:
        assert C.lookup(s).policy in (C.PER_PERIOD, C.PER_ENTITY, C.EXPLICIT_ONLY)


def test_two_accounts_in_one_text_are_never_read_as_one():
    assert P.extract_iban(f"Accounts: {IBAN_A} and {IBAN_B}") is None
    assert P.extract_iban(f"IBAN {IBAN_A}, then more text 2026 {IBAN_A}") == P._alnum(IBAN_A)
    spaced = " ".join(IBAN_A[i:i + 4] for i in range(0, len(IBAN_A), 4))
    assert P.extract_iban(f"Pay to {spaced} before Friday") == P._alnum(IBAN_A)


def test_the_conversation_memory_prompt_uses_registry_classes_only():
    """brain-assist cannot import the registry (its image copies one file of brain_core), so its list is checked here."""
    import ast
    import pytest
    src = os.path.join(os.path.dirname(__file__), "..", "..", "..", "brain-assist", "assist", "memory_end.py")
    if not os.path.exists(src):
        pytest.skip("brain-assist is not next to packages/ in this checkout")
    tree = ast.parse(open(src, encoding="utf-8").read())
    keys = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", "") == "CANONICAL_KEYS" for t in n.targets))
    for k in keys:
        r = P.resolve(k)
        assert r.cls is not None and r.policy == C.SINGLE, k          # a conversation write has no document: only single classes
