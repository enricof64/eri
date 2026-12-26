# SPDX-License-Identifier: MPL-2.0
"""SPEC §925.2 rule 6 (phase P1): the ledger survives a CHANGE of bank-data provider. Provider-independent identity, the account
map (many provider accounts to one ledger account), the overlap window and its merge report, the hand-off of the feed's high
water. Memory store (the reference of the semantics); invented data only."""
import dataclasses
import json
import random
from datetime import date, timedelta

import pytest

from finance_agent.native import dedup, rawmap
from finance_agent.native.rawledger import BatchSpec, Decision, MemoryRawStore, RawInput
from finance_agent.native.rawswitch import AccountSwitch, Tolerance, switch_provider

from raw_switch_support import (OWN_NUMBER, PERSON, eb_entry, eb_inputs, make_sink, pw_entry, pw_inputs, records_of, run, snapshot)

TODAY = date(2026, 12, 20)
MARK = "ZZ-MARKER-DESC"


async def ref_of(sink, key="acct-1"):
    return await sink.account_ref(PERSON, key)


# -- golden fixtures: the same invented movements as two providers format them ----------------------------------------------

DAYS = [(date(2026, 11, 2) + timedelta(days=i)) for i in range(12)]
# (day offset, amount, EB remittance text, Powens wording): the text drifts the way two providers really do
GOLD = [
    (0, -12.50, "CARD PAYMENT CORNER BAKERY 02/11", "card payment corner bakery"),      # case and a date: same after normalising
    (1, -48.90, "DIRECT DEBIT POWER SUPPLIER CONTRACT 7781234", "direct debit power supplier contract"),
    (2, 1500.00, "SALARY NOVEMBER ACME LTD", "salary november acme ltd"),
    (3, -3.20, "CARD PAYMENT COFFEE SHOP", "card payment coffee shop"),
    (3, -3.20, "CARD PAYMENT COFFEE SHOP", "card payment coffee shop"),                  # an identical twin, same day
    (5, -60.00, "TRANSFER TO SAVINGS ACCOUNT", "transfer to savings account jan"),      # a word added: the fuzzy tier
    (6, -9.99, "SUBSCRIPTION STREAMING SERVICE", "subscription streaming services"),   # a plural: the fuzzy tier
]


def eb_list():
    return [eb_entry(f"E{i}", DAYS[d].isoformat(), a, t) for i, (d, a, t, _p) in enumerate(GOLD)]


def pw_list(day_shift=None):
    day_shift = day_shift or {}
    return [pw_entry(f"P{i}", (DAYS[d] + timedelta(days=day_shift.get(i, 0))).isoformat(), a, p) for i, (d, a, _t, p) in enumerate(GOLD)]


def test_the_two_formats_are_read_into_the_same_neutral_rows():
    ref = "ar1_x"
    a, b = eb_inputs(ref, eb_list()), pw_inputs(ref, pw_list())
    assert [(i.row.booked_at, dedup.to_cents(i.row.amount)) for i in a] == [(i.row.booked_at, dedup.to_cents(i.row.amount)) for i in b]
    assert {i.row.provider for i in a} == {"enable_banking"} and {i.row.provider for i in b} == {"powens"}


def test_second_provider_over_the_same_period_adds_no_record_and_every_record_gets_a_second_sighting(tmp_path):
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, eb_list())))
    before = records_of(sink.store)
    assert len(before) == len(GOLD)
    rep = run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-acct-9", pw_inputs(ref, pw_list()), ref)],
                              since=DAYS[0], until=DAYS[-1], dry_run=False))
    after = records_of(sink.store)
    assert len(after) == len(before), "a second provider must not create a second record"
    assert all(n == 2 for *_x, n in after)                         # each record: one sighting per provider (twins included)
    d = rep.as_dict()
    assert d["complete"] and d["accounts"][0]["new"] == 0 and d["accounts"][0]["present"] == len(GOLD)
    assert sum(d["accounts"][0]["tiers"].values()) == len(GOLD)
    assert d["accounts"][0]["tiers"].get("fuzzy", 0) == 2 and d["accounts"][0]["tiers"].get("fingerprint", 0) == 5


def test_date_drift_within_tolerance_still_merges_and_beyond_it_is_a_new_record(tmp_path):
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, eb_list())))
    n = len(records_of(sink.store))
    run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-acct-9", pw_inputs(ref, pw_list({5: 2})), ref)],
                        since=DAYS[0], until=DAYS[-1], dry_run=False))
    assert len(records_of(sink.store)) == n                        # two days apart + a word added: the fuzzy tier (<= 3 days)
    run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-acct-9", pw_inputs(ref, pw_list({5: 9})), ref)],
                        since=DAYS[0], until=DAYS[-1], dry_run=False, tolerance=Tolerance(fuzzy_days=3)))
    assert len(records_of(sink.store)) == n + 1                    # nine days apart is another movement, never a silent merge


def test_a_doubtful_row_is_reported_and_never_written_and_answering_same_settles_it(tmp_path):
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, [eb_entry("E1", "2026-11-04", -25.0, "TRANSFER TO ALICE EXAMPLE SAVINGS GOAL")])))
    inc = pw_inputs(ref, [pw_entry("P1", "2026-11-04", -25.0, "transfer alice savings")])
    rep = run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-acct-9", inc, ref)], since=date(2026, 11, 1), until=TODAY, dry_run=False))
    d = rep.as_dict()
    assert not d["complete"] and d["accounts"][0]["state"] == "waiting" and d["accounts"][0]["doubtful"] == 1
    assert len(records_of(sink.store)) == 1                        # waiting for the person: nothing written for it
    ip = run(sink.preview(PERSON, inc, feed_coverage=False))
    it = ip.plan.doubtful()[0]
    answered = run(sink.preview(PERSON, inc, decisions=[Decision(it.incoming_key, it.candidates[0], "same")], feed_coverage=False))
    assert answered.counts["doubtful"] == 0 and answered.counts["present"] == 1


def test_dry_run_writes_nothing_and_the_report_carries_no_text(tmp_path):
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, [eb_entry("E1", "2026-11-04", -25.0, MARK, party=MARK)])))
    snap = snapshot(sink.store)
    inc = pw_inputs(ref, [pw_entry("P1", "2026-11-04", -25.0, MARK, party=MARK), pw_entry("P2", "2026-11-05", -7.77, MARK + "2")])
    rep = run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-acct-9", inc, ref)], since=date(2026, 11, 1), until=TODAY))
    assert rep.dry_run and snapshot(sink.store) == snap
    text = json.dumps(rep.as_dict())
    assert MARK not in text and "7.77" not in text and "pw-acct-9" not in text and ref not in text


def test_switch_refuses_an_unmapped_account_and_a_mapping_that_would_be_repointed(tmp_path):
    sink = make_sink(tmp_path)
    ref, other = run(ref_of(sink)), run(ref_of(sink, "acct-2"))
    inc = pw_inputs(ref, [pw_entry("P1", "2026-11-04", -25.0, "x")])
    rep = run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-acct-9", inc)], since=DAYS[0], until=TODAY, dry_run=False))
    assert rep.accounts[0].state == "refused" and rep.accounts[0].reason == "no_mapping"
    assert run(sink.map_account(PERSON, "powens", "pw-acct-9", ref, "me")) == "created"
    assert run(sink.map_account(PERSON, "powens", "pw-acct-9", ref, "me")) == "same"
    assert run(sink.map_account(PERSON, "powens", "pw-acct-9", other, "me")) == "conflict"
    rep = run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-acct-9", inc, other)], since=DAYS[0], until=TODAY, dry_run=False))
    assert rep.accounts[0].reason == "mapping_conflict" and records_of(sink.store) == []


# -- the account map: many provider accounts, one ledger account --------------------------------------------------------------

def test_resolution_order_is_map_then_number_then_fallback(tmp_path):
    sink = make_sink(tmp_path)
    by_number = run(rawmap.resolve_ref(sink, PERSON, "enable_banking", "u1", OWN_NUMBER, "eri-account:a1"))
    assert by_number == run(sink.account_ref(PERSON, OWN_NUMBER))
    # the same number through another provider: the same ledger account (the number bridges providers)
    assert run(rawmap.resolve_ref(sink, PERSON, "powens", "p9", OWN_NUMBER, "eri-account:zz")) == by_number
    # a provider that hides the number: the fallback, then the person's confirmation wins for good
    lone = run(rawmap.resolve_ref(sink, PERSON, "powens", "p10", "", "eri-account:a2"))
    assert lone != by_number
    run(sink.map_account(PERSON, "powens", "p11", by_number, "me"))
    assert run(rawmap.resolve_ref(sink, PERSON, "powens", "p11", "", "eri-account:a3")) == by_number
    assert sorted((p, u) for p, u, _r in run(sink.mappings(PERSON))) == [("enable_banking", "u1"), ("powens", "p10"), ("powens", "p11"), ("powens", "p9")]


def test_a_relink_with_a_new_provider_uid_lands_on_the_same_account_through_the_map(tmp_path):
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    run(sink.map_account(PERSON, "enable_banking", "uid-old", ref, "me"))
    run(sink.map_account(PERSON, "enable_banking", "uid-new", ref, "me"))        # re-link: new uid, same account
    assert run(sink.mapped_ref(PERSON, "enable_banking", "uid-new")) == ref
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, eb_list(), uid="uid-old")))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, eb_list(), uid="uid-new")))
    recs = records_of(sink.store)
    assert len(recs) == len(GOLD) and {r[0] for r in recs} == {ref}


def test_suggest_ranks_the_account_whose_history_the_new_account_repeats(tmp_path):
    sink = make_sink(tmp_path)
    a, b = run(ref_of(sink, "acct-1")), run(ref_of(sink, "acct-2"))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(a, eb_list())))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(b, [eb_entry("E9", "2026-11-03", -77.0, "other")] * 1)))
    s = run(rawmap.suggest(sink, PERSON, pw_inputs("ar1_new", pw_list())))
    assert s[0].account_ref == a and s[0].confident and s[0].share == 1.0
    assert not any(x.confident for x in s if x.account_ref == b)


def test_the_migrated_history_is_the_feeds_high_water_so_the_native_feed_does_not_redo_three_months(tmp_path):
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    inc = eb_inputs(ref, eb_list())
    inc = [RawInput(row=dataclasses.replace(i.row, provider="migration:legacy_feed", id_stability=dedup.NONE), payload=i.payload)
           for i in inc]
    run(sink.append(PERSON, BatchSpec("migration:legacy_feed", "migration"), inc))
    since = run(sink.feed_window(PERSON, ref, "enable_banking", TODAY))
    assert since == DAYS[6] - timedelta(days=7)         # the last migrated day, minus the usual week of late bookings


# -- property tests (seeded, no extra dependency) ---------------------------------------------------------------------------

def _rows(rng, n, accounts):
    words = ["bakery", "market", "rent", "fuel", "pharmacy", "salary", "subscription", "train"]
    out = []
    for _ in range(n):
        d = date(2026, 9, 1) + timedelta(days=rng.randrange(0, 60))
        amount = rng.choice([-1, 1]) * rng.choice([3.2, 12.5, 12.5, 40.0, 99.99, 150.0])      # few values: many identical twins
        out.append((rng.choice(accounts), d, amount, f"{rng.choice(words)} {rng.choice(words)}".upper()))
    return out


def _inputs(rows, provider, tag):
    out = []
    for i, (ref, d, amount, text) in enumerate(rows):
        row = dedup.Row(account_ref=ref, booked_at=d, amount=amount, currency="EUR", description=text, provider=provider,
                        txn_id=f"{tag}{i}", id_stability="session")
        out.append(RawInput(row=row, payload={"i": f"{tag}{i}"}, provider_account_uid=tag))
    return out


@pytest.mark.parametrize("seed", range(12))
def test_property_order_invariance_idempotence_twin_counting_and_provider_relabelling(tmp_path, seed):
    rng = random.Random(seed)
    rows = _rows(rng, rng.randrange(5, 40), ["ar1_a", "ar1_b"])
    # (1) a batch applied twice is applied once; (2) the order of the rows does not change the ledger
    s1 = make_sink(tmp_path)
    run(s1.append(PERSON, BatchSpec("p1", "sync"), _inputs(rows, "p1", "a")))
    once = records_of(s1.store)
    run(s1.append(PERSON, BatchSpec("p1", "sync"), _inputs(rows, "p1", "a")))
    assert records_of(s1.store) == once
    shuffled = rows[:]
    rng.shuffle(shuffled)
    other = make_sink(tmp_path, MemoryRawStore())
    run(other.append(PERSON, BatchSpec("p1", "sync"), _inputs(shuffled, "p1", "z")))
    assert [r[:4] for r in records_of(other.store)] == [r[:4] for r in once]
    # (3) twins are counted: one record per row
    assert len(once) == len(rows)
    # (4) a second provider listing the same movements (other ids, other labels) adds sightings and no record; a subset adds nothing
    subset = rng.sample(rows, k=max(1, len(rows) // 2))
    run(s1.append(PERSON, BatchSpec("p2", "backfill"), _inputs(subset, "p2", "b")))
    assert len(records_of(s1.store)) == len(rows)
    run(s1.append(PERSON, BatchSpec("p3", "backfill"), _inputs(rows, "p3", "c")))
    final = records_of(s1.store)
    assert len(final) == len(rows) and all(n >= 2 for *_x, n in final)
    # (5) one more twin than the ledger knows IS a new record (a late booking), never lost
    extra = rows[0]
    run(s1.append(PERSON, BatchSpec("p3", "backfill"), _inputs(rows + [extra], "p3", "c")))
    grown = records_of(s1.store)
    assert len(grown) == len(rows) + 1 and sum(1 for r in grown if r[4] == 1) == 1


def test_overlap_report_counts_what_each_provider_saw_and_what_both_saw(tmp_path):
    from finance_agent.native.rawswitch import overlap_report
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, eb_list())))
    run(sink.append(PERSON, BatchSpec("powens", "backfill"), pw_inputs(ref, pw_list()[:4] + [pw_entry("PZ", "2026-11-10", -1.11, "only new")])))
    rep = run(overlap_report(sink, PERSON, "enable_banking", "powens", DAYS[0], DAYS[-1]))
    assert len(rep) == 1 and (rep[0]["only_a"], rep[0]["only_b"], rep[0]["both"]) == (len(GOLD) - 4, 1, 4)
    assert ref not in json.dumps(rep) and "1.11" not in json.dumps(rep)


def test_realistic_description_drift_is_asked_never_duplicated_and_answering_same_gives_two_sightings(tmp_path):
    """The workflow-style wording and the bank's text differ enough to score below the automatic threshold: the ledger asks."""
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"),
                    eb_inputs(ref, [eb_entry("E1", "2026-11-04", -12.5, "CARD PAYMENT CORNER BAKERY 02/11 REF 4411"),
                                    eb_entry("E2", "2026-11-04", -30.0, "CARD PAYMENT OTHER SHOP")])))
    inc = pw_inputs(ref, [pw_entry("P1", "2026-11-04", -12.5, "carte corner bakery")])
    plan = run(sink.preview(PERSON, inc, feed_coverage=False))
    assert plan.counts["new"] == 0 and plan.counts["doubtful"] == 1                    # asked, not duplicated, not silently merged
    it = plan.plan.doubtful()[0]
    dec = [Decision(it.incoming_key, it.candidates[0], "same")]
    ip = run(sink.preview(PERSON, inc, decisions=dec, bind="x", feed_coverage=True))
    res = run(sink.commit(PERSON, BatchSpec("powens", "file"), inc, expect=ip.digest, decisions=dec, bind="x", actor="me"))
    assert res.decided == 1 and not res.nothing_to_write
    recs = records_of(sink.store)
    assert len(recs) == 2 and sorted(r[4] for r in recs) == [1, 2]                      # the answered one now has two sightings
    again = run(sink.preview(PERSON, inc, feed_coverage=False))
    assert again.counts["doubtful"] == 0 and again.counts["new"] == 0                  # remembered for good


def test_booked_and_value_dates_swapped_between_two_providers_still_merge(tmp_path):
    sink = make_sink(tmp_path)
    ref = run(ref_of(sink))
    eb = eb_inputs(ref, [eb_entry("E1", "2026-11-04", -12.5, "CARD PAYMENT CORNER BAKERY")])
    eb = [dataclasses.replace(i, row=dataclasses.replace(i.row, value_at=date(2026, 11, 5))) for i in eb]
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb))
    pw = pw_inputs(ref, [pw_entry("P1", "2026-11-05", -12.5, "card payment corner bakery")])         # the other provider books on the value day
    pw = [dataclasses.replace(i, row=dataclasses.replace(i.row, value_at=date(2026, 11, 4))) for i in pw]
    ip = run(sink.preview(PERSON, pw, feed_coverage=False))
    assert ip.counts["new"] == 0 and ip.counts["doubtful"] == 0 and ip.counts["present"] == 1
