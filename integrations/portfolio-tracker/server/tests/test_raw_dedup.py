# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 phase R1: the dedup engine of the raw ledger, with invented golden vectors. No database, no network.

The helper `Ledger` is the reference commit: plan, then apply exactly that plan (what a store must do)."""
from datetime import date, timedelta

import pytest

from finance_agent.native import dedup as D
from finance_agent.native.dedup import (DOUBTFUL, KNOWN, MATCHED, NEW, Record, Row, Sighting, apply_plan, norm_desc,
                                        plan)

ACC = "acct-alice-1"
D1 = date(2026, 10, 12)


def row(desc="COFFEE HOUSE", amount=-3.50, day=D1, provider="enable_banking", txn="", **kw):
    return Row(account_ref=kw.pop("account_ref", ACC), booked_at=day, amount=amount, description=desc,
               provider=provider, txn_id=txn, **kw)


class Ledger:
    def __init__(self, feed_covered=()):
        self.records = []
        self.covered = set(feed_covered)
        self.decisions = {}

    def coverage(self, acc, day):
        return (acc, day) in self.covered

    def preview(self, rows):
        return plan(rows, self.records, decisions=self.decisions, coverage=self.coverage)

    def commit(self, rows):
        p = self.preview(rows)
        before = len(self.records)
        self.records, stats = apply_plan(p, self.records)
        assert stats["records_created"] == p.counts()["new"]          # preview counts equal commit counts
        assert stats["sightings_added"] == p.counts()["sightings_added"]
        assert len(self.records) == before + stats["records_created"]
        return p


# -- the canonical description and the fingerprint -----------------------------------------------------------------

def test_norm_desc_folds_accents_case_punctuation_and_volatile_tokens():
    assert norm_desc("  CAFÉ  de la Gare, 12/10/2026 xxxx1234 ref 123456789 PENDING ") == "cafe de la gare ref"
    assert norm_desc("Café de la Gare 12.10.26") == norm_desc("CAFE DE LA GARE 2026-10-12") == "cafe de la gare"
    assert norm_desc("Card payment ***1234 Shop A / pre-authorisation") == "card payment shop a"
    assert len(norm_desc("x" * 200)) == 80


def test_fingerprint_ignores_provider_id_occurrence_and_noise_but_not_amount_day_or_account():
    a = D.fingerprint(ACC, D1, -350, "eur", "Coffee House 12/10")
    assert a == D.fingerprint(ACC, D1, -350, "EUR", "COFFEE  house")
    assert len({a, D.fingerprint(ACC, D1, -351, "EUR", "Coffee House"), D.fingerprint(ACC, D1 + timedelta(1), -350, "EUR", "Coffee House"),
                D.fingerprint("other", D1, -350, "EUR", "Coffee House"), D.fingerprint(ACC, D1, -350, "USD", "Coffee House")}) == 5
    assert D.to_cents(12.5) == 1250 and D.to_cents("-0.005") == -1 and D.to_cents(0.1 + 0.2) == 30
    with pytest.raises(ValueError):
        D.fingerprint(ACC, D1, 1, "EUR", "x", version=99)


# -- the battery of SPEC §925.4 -------------------------------------------------------------------------------------

def test_feed_and_csv_over_the_same_period_make_one_record_with_two_sightings():
    led = Ledger()
    feed = [row("COFFEE HOUSE", -3.50, D1, txn="f1"), row("GROCER ONE", -42.10, D1 + timedelta(1), txn="f2")]
    assert led.commit(feed).counts()["new"] == 2
    csv = [row("Coffee House", -3.50, D1, provider="import:csv"), row("grocer one", -42.10, D1 + timedelta(1), provider="import:csv")]
    p = led.commit(csv)
    assert p.counts() == {"present": 2, "new": 0, "doubtful": 0, "sightings_added": 2, "total": 2}
    assert {i.tier for i in p.items} == {"fingerprint"}
    assert len(led.records) == 2 and all(len(r.sightings) == 2 for r in led.records)


def test_the_same_file_imported_twice_is_all_present_and_adds_nothing():
    led = Ledger()
    f = [row("A", -1.0, D1, provider="import:csv"), row("B", -2.0, D1, provider="import:csv"),
         row("A", -1.0, D1, provider="import:csv")]
    first = led.commit(f)
    assert first.counts()["new"] == 3
    snapshot = list(led.records)
    again = led.commit(f)
    assert again.counts() == {"present": 3, "new": 0, "doubtful": 0, "sightings_added": 0, "total": 3}
    assert all(i.outcome == KNOWN for i in again.items) and led.records == snapshot
    reordered = led.commit(list(reversed(f)))
    assert reordered.counts()["new"] == 0 and led.records == snapshot


def test_two_providers_on_one_account_match_by_fingerprint_and_sightings_accumulate():
    led = Ledger()
    led.commit([row("RENT OCT", -800.0, D1, provider="provider_a", txn="a-1")])
    p = led.commit([row("Rent Oct", -800.0, D1, provider="provider_b", txn="b-9")])   # other ids, other case
    assert p.items[0].outcome == MATCHED and p.items[0].tier == "fingerprint"
    assert [s.provider for s in led.records[0].sightings] == ["provider_a", "provider_b"]
    # a re-link: the same provider returns the same id under a new connection: the id tier, nothing added
    assert led.commit([row("Rent Oct", -800.0, D1, provider="provider_b", txn="b-9")]).items[0].outcome == KNOWN
    # a provider with session-scoped ids is not trusted on the id: the fingerprint decides
    p = led.commit([row("RENT OCT", -800.0, D1, provider="provider_c", txn="sess-77", id_stability=D.SESSION)])
    assert p.items[0].tier == "fingerprint" and len(led.records) == 1


def test_identical_legitimate_transactions_are_counted_not_collapsed():
    led = Ledger()
    p = led.commit([row("COFFEE HOUSE", -3.50, D1, txn="f1"), row("COFFEE HOUSE", -3.50, D1, txn="f2")])
    assert sorted(i.occurrence for i in p.items) == [1, 2] and len(led.records) == 2
    assert {r.occurrence for r in led.records} == {1, 2}
    # a file with two matches two; with one it adds nothing; with three the third is new (occurrence 3)
    assert led.commit([row("coffee house", -3.50, D1, provider="import:csv")] * 2).counts()["new"] == 0
    assert led.commit([row("coffee house", -3.50, D1, provider="import:qif")]).counts() == \
        {"present": 1, "new": 0, "doubtful": 0, "sightings_added": 1, "total": 1}
    p = led.commit([row("coffee house", -3.50, D1, provider="import:ofx")] * 3)
    assert p.counts()["new"] == 1 and [i.occurrence for i in p.items if i.outcome == NEW] == [3]
    assert len(led.records) == 3


def test_a_file_with_two_identical_rows_against_one_feed_row_asks_when_the_feed_covered_that_day():
    led = Ledger(feed_covered=[(ACC, D1)])
    led.commit([row("COFFEE HOUSE", -3.50, D1, txn="f1")])
    p = led.preview([row("Coffee House", -3.50, D1, provider="import:csv")] * 2)
    assert [i.outcome for i in p.items] == [MATCHED, DOUBTFUL] and p.items[1].tier == "surplus"
    assert p.items[1].candidates == (1,)
    # a day the feed did not cover: the surplus is simply new
    led2 = Ledger()
    led2.commit([row("COFFEE HOUSE", -3.50, D1, txn="f1")])
    assert [i.outcome for i in led2.preview([row("Coffee House", -3.50, D1, provider="import:csv")] * 2).items] == [MATCHED, NEW]
    # and against a ledger that came from a file, never from a feed: new too (a file does not list «everything»)
    led3 = Ledger(feed_covered=[(ACC, D1)])
    led3.commit([row("COFFEE HOUSE", -3.50, D1, provider="import:csv")])
    assert [i.outcome for i in led3.preview([row("Coffee House", -3.50, D1, provider="import:ofx")] * 2).items] == [MATCHED, NEW]


def test_a_doubtful_surplus_is_decided_once_and_remembered():
    led = Ledger(feed_covered=[(ACC, D1)])
    led.commit([row("COFFEE HOUSE", -3.50, D1, txn="f1")])
    f = [row("Coffee House", -3.50, D1, provider="import:csv")] * 2
    d = [i for i in led.preview(f).items if i.outcome == DOUBTFUL][0]
    led.decisions[(d.incoming_key, 1)] = "different"           # «it was really two coffees»
    p = led.commit(f)
    assert p.counts() == {"present": 1, "new": 1, "doubtful": 0, "sightings_added": 1, "total": 2}
    assert led.commit(f).counts()["new"] == 0                  # and the second run asks nothing and adds nothing


def test_pending_then_booked_with_a_new_id_is_one_record_joined_by_the_providers_link():
    led = Ledger()
    led.commit([row("HOTEL EXAMPLE pre-authorisation", -120.0, D1, txn="p-1", status="pending")])
    p = led.commit([row("HOTEL EXAMPLE", -120.0, D1 + timedelta(2), txn="b-1", pending_link="p-1")])
    assert p.items[0].tier == "pending_link" and p.items[0].outcome == MATCHED
    assert len(led.records) == 1 and D.record_state(led.records[0], D1 + timedelta(3)) == "booked"
    assert [s.status for s in led.records[0].sightings] == ["pending", "booked"]


def test_pending_then_booked_without_a_link_joins_by_the_fuzzy_tier_in_the_pending_window():
    led = Ledger()
    led.commit([row("HOTEL EXAMPLE pre-authorisation", -120.0, D1, txn="p-1", status="pending")])
    p = led.commit([row("HOTEL EXAMPLE", -120.0, D1 + timedelta(9), txn="b-1")])     # 9 days: outside +-3, inside 14
    assert p.items[0].outcome == MATCHED and p.items[0].tier == "fuzzy" and len(led.records) == 1
    # a booked row that is NOT a pending one, nine days away: no pending record to join, it is new
    led2 = Ledger()
    led2.commit([row("HOTEL EXAMPLE", -120.0, D1, txn="b-0")])
    assert led2.commit([row("HOTEL EXAMPLE", -120.0, D1 + timedelta(9), txn="b-1")]).counts()["new"] == 1


def test_a_vanished_pending_is_derived_never_stored_or_deleted():
    pend = Record(1, ACC, D1, -12000, "EUR", "fp", 1, sightings=(Sighting("p", "p-1", "pending", seen_on=D1),))
    today = D1 + timedelta(30)
    assert D.record_state(pend, D1 + timedelta(2), last_complete_feed_on=D1 + timedelta(1)) == "pending"
    assert D.record_state(pend, today, last_complete_feed_on=today) == "vanished"
    assert D.record_state(pend, today) == "pending"            # nobody confirmed the feed listed the day: unknown, not vanished


def test_a_change_of_date_format_or_description_between_files_is_the_same_record():
    led = Ledger()
    led.commit([row("Card payment GROCER ONE 12/10 xxxx1234 998877665", -42.10, D1, provider="import:csv")])
    for desc in ("CARD PAYMENT GROCER ONE 12/10/2026", "card payment grocer one 2026-10-12", "Card payment Grocér One 12.10.26 ***4321"):
        p = led.commit([row(desc, -42.10, D1, provider="import:ofx")])
        assert p.items[0].outcome in (MATCHED, KNOWN) and len(led.records) == 1, desc
    # the file gives the value date instead of the booking date (days swapped between the two sources)
    p = led.commit([Row(ACC, D1 + timedelta(1), -42.10, "EUR", "Card payment grocer one", value_at=D1, provider="import:qif")])
    assert p.items[0].outcome == MATCHED and p.items[0].tier == "fuzzy" and len(led.records) == 1


def test_a_small_change_of_wording_and_a_one_day_shift_is_matched_when_certain_and_asked_when_not():
    led = Ledger()
    led.commit([row("SUPERMARKET EXAMPLE PARIS", -25.00, D1, txn="f1")])
    sure = led.preview([row("Supermarket Example Paris 01", -25.00, D1 + timedelta(1), provider="import:csv")])
    assert sure.items[0].outcome == MATCHED
    unsure = led.preview([row("Supermarket exemple store", -25.00, D1 + timedelta(1), provider="import:csv")])
    assert unsure.items[0].outcome == DOUBTFUL and unsure.items[0].candidates == (1,)
    unrelated = led.preview([row("Gym membership", -25.00, D1 + timedelta(1), provider="import:csv")])
    assert unrelated.items[0].outcome == NEW


def test_a_doubtful_pair_decided_once_is_remembered_both_ways():
    led = Ledger()
    led.commit([row("SUPERMARKET EXAMPLE", -25.00, D1, txn="f1")])
    f = [row("Supermarket exemple store", -25.00, D1 + timedelta(1), provider="import:csv")]
    d = led.preview(f).items[0]
    assert d.outcome == DOUBTFUL
    led.decisions[(d.incoming_key, 1)] = "same"
    assert led.preview(f).items[0].outcome == MATCHED and led.preview(f).items[0].tier == "decision"
    led.decisions[(d.incoming_key, 1)] = "different"
    assert led.preview(f).items[0].outcome == NEW


def test_the_amount_is_never_fuzzy():
    led = Ledger()
    led.commit([row("SUPERMARKET EXAMPLE", -12.50, D1, txn="f1")])
    for amount in (-12.51, -12.49, 12.50, -125.0):
        p = led.preview([row("SUPERMARKET EXAMPLE", amount, D1, provider="import:csv")])
        assert p.items[0].outcome == NEW, amount
    assert led.preview([row("SUPERMARKET EXAMPLE", -12.50, D1, provider="import:csv")], ).items[0].outcome == MATCHED
    assert led.preview([row("SUPERMARKET EXAMPLE", -12.50, D1, currency="USD", provider="import:csv")]).items[0].outcome == NEW


def test_the_date_tolerance_is_three_days_and_the_account_must_be_the_same():
    led = Ledger()
    led.commit([row("SUPERMARKET EXAMPLE", -12.50, D1, txn="f1")])
    assert led.preview([row("SUPERMARKET EXAMPLE", -12.50, D1 + timedelta(3), provider="import:csv")]).items[0].outcome == MATCHED
    assert led.preview([row("SUPERMARKET EXAMPLE", -12.50, D1 + timedelta(4), provider="import:csv")]).items[0].outcome == NEW
    assert led.preview([row("SUPERMARKET EXAMPLE", -12.50, D1, provider="import:csv", account_ref="acct-bob-1")]).items[0].outcome == NEW


def test_worst_case_fingerprint_collision_two_different_transactions_never_lose_one():
    # two real purchases that become identical once the volatile tokens are dropped: same day, amount and shop
    a = row("POS SHOP EXAMPLE 111111111 xxxx0001", -9.99, D1, txn="f1")
    b = row("POS SHOP EXAMPLE 222222222 xxxx0002", -9.99, D1, txn="f2")
    assert D.fingerprint(ACC, D1, -999, "EUR", a.description) == D.fingerprint(ACC, D1, -999, "EUR", b.description)
    led = Ledger(feed_covered=[(ACC, D1)])
    p = led.commit([a, b])
    assert sorted(i.occurrence for i in p.items) == [1, 2] and len(led.records) == 2
    # the long common prefix: two descriptions equal in their first 80 characters
    base = "x" * 79
    long_a, long_b = row(base + "ab", -5.0, D1, txn="f3"), row(base + "cd", -5.0, D1, txn="f4")
    assert len(led.commit([long_a, long_b]).items) == 2 and len(led.records) == 4
    # a file that has only ONE of them matches exactly one and, the feed having covered the day, asks about nothing else
    p = led.preview([row("pos shop example", -9.99, D1, provider="import:csv")])
    assert p.items[0].outcome == MATCHED
    # a file that has THREE: two match, the third is a question (the feed should have shown it)
    p = led.preview([row("pos shop example", -9.99, D1, provider="import:csv")] * 3)
    assert [i.outcome for i in p.items] == [MATCHED, MATCHED, DOUBTFUL]
    assert len({i.raw_id for i in p.items if i.raw_id}) == 2              # one to one: never the same record twice


def test_the_id_tier_never_joins_a_record_to_two_rows_of_one_batch_and_flags_a_changed_amount():
    led = Ledger()
    led.commit([row("RENT", -800.0, D1, txn="a-1")])
    p = led.preview([row("RENT", -800.5, D1, txn="a-1", payload_sha256="new")])
    assert p.items[0].outcome == MATCHED and p.items[0].tier == "id" and p.items[0].needs_review
    # same id and same payload hash: nothing to add
    led.commit([row("RENT", -800.0, D1, txn="a-1", payload_sha256="h1")])
    assert led.preview([row("RENT", -800.0, D1, txn="a-1", payload_sha256="h1")]).items[0].outcome == KNOWN
    # same id, another payload: a new sighting of the same record, the first untouched
    p = led.commit([row("RENT corrected", -800.0, D1, txn="a-1", payload_sha256="h2")])
    assert p.items[0].outcome == MATCHED and not p.items[0].needs_review and len(led.records) == 1
    assert [s.payload_sha256 for s in led.records[0].sightings] == ["", "h1", "h2"]


def test_a_second_person_or_account_never_matches_and_occurrences_are_per_account():
    led = Ledger()
    led.commit([row("COFFEE", -3.5, D1, txn="a1", account_ref="acct-alice-1")])
    p = led.commit([row("COFFEE", -3.5, D1, txn="a1", account_ref="acct-bob-1")])
    assert p.items[0].outcome == NEW and p.items[0].occurrence == 1 and len(led.records) == 2


def test_a_new_fingerprint_version_keeps_comparing_with_the_old_one():
    old_fp = D.fingerprint(ACC, D1, -350, "EUR", "Coffee House")
    rec = Record(1, ACC, D1, -350, "EUR", fp="legacy-v0", occurrence=1, description="Coffee House",
                 sightings=(Sighting("p", "p1"),), extra_fps={1: old_fp})
    # the record's primary `fp` is a retired version, the current one lives in extra_fps: still found
    assert plan([row("Coffee House", -3.5, D1, provider="import:csv")], [rec]).items[0].outcome == MATCHED


def test_preview_is_read_only_and_equals_the_commit_and_nothing_is_ever_removed():
    led = Ledger(feed_covered=[(ACC, D1)])
    led.commit([row("COFFEE HOUSE", -3.50, D1, txn="f1"), row("GROCER", -9.0, D1, txn="f2")])
    before = list(led.records)
    f = [row("coffee house", -3.5, D1, provider="import:csv"), row("coffee house", -3.5, D1, provider="import:csv"),
         row("NEW SHOP", -1.0, D1, provider="import:csv"), row("Grocer store", -9.0, D1 + timedelta(1), provider="import:csv")]
    p = led.preview(f)
    assert led.records == before                              # the preview wrote nothing
    c = p.counts()
    assert (c["present"], c["new"], c["doubtful"]) == (1, 1, 2) and c["total"] == 4
    led.commit(f)
    assert {r.raw_id for r in before} <= {r.raw_id for r in led.records}
    assert all(set(r.sightings) <= set(next(x for x in led.records if x.raw_id == r.raw_id).sightings) for r in before)
    assert len(led.records) == 3                              # the doubtful row was NOT applied, it waits for a decision


def test_the_plan_does_not_depend_on_the_order_of_the_rows():
    led = Ledger()
    led.commit([row("A", -1.0, D1, txn="x1"), row("B", -2.0, D1, txn="x2")])
    f = [row("a", -1.0, D1, provider="import:csv"), row("b", -2.0, D1, provider="import:csv"), row("c", -3.0, D1, provider="import:csv")]
    a = led.preview(f)
    b = led.preview(list(reversed(f)))
    key = lambda p: sorted((i.row.description, i.outcome, i.raw_id, i.occurrence) for i in p.items)  # noqa: E731
    assert key(a) == key(b)


def test_random_batches_are_idempotent_and_never_lose_a_row():
    import random
    rnd = random.Random(925)
    shops = ["COFFEE HOUSE", "GROCER ONE", "RENT OCT", "Gym", "Bakery 12/10 xxxx1111", "Bakery 13/10 xxxx2222"]
    for _ in range(40):
        rows = [row(rnd.choice(shops), rnd.choice([-3.5, -9.0, -800.0]), D1 + timedelta(rnd.randint(0, 20)), provider="import:csv")
                for _ in range(rnd.randint(1, 25))]
        led = Ledger()
        led.commit(rows)
        assert len(led.records) == len(rows)         # an empty ledger: every row, identical or not, is a record
        snap = list(led.records)
        again = led.commit(rows)
        assert again.counts()["new"] == 0 and again.counts()["sightings_added"] == 0 and led.records == snap
        led2 = Ledger()
        led2.commit(list(reversed(rows)))
        assert len(led2.records) == len(led.records)


def test_a_row_goes_back_to_the_record_that_already_carries_its_own_sighting():
    # ids are not trusted for the id tier (session), yet the same two identical rows come back on their own records
    led = Ledger()
    a, b = row("COFFEE", -3.5, D1, txn="e1", id_stability=D.SESSION), row("COFFEE", -3.5, D1, txn="e2", id_stability=D.SESSION)
    led.commit([a, b])
    p = led.commit([b, a])
    assert p.counts() == {"present": 2, "new": 0, "doubtful": 0, "sightings_added": 0, "total": 2}
    assert len(led.records) == 2 and all(len(r.sightings) == 1 for r in led.records)


def test_incoming_keys_are_the_keys_a_decision_is_stored_under():
    """R4: a decision about a row with no provider id (a file) is looked up by its derived id, ranked among identical rows."""
    from datetime import date as _d
    rows = [D.Row("r", _d(2026, 10, 1), -5, "EUR", "SHOP", provider="import:csv", id_stability="none") for _ in range(2)]
    rows.append(D.Row("r", _d(2026, 10, 2), -5, "EUR", "SHOP", provider="import:csv", txn_id="F1"))
    keys = D.incoming_keys(rows)
    assert keys[2] == "import:csv|F1" and keys[0] != keys[1] and keys[0].startswith("import:csv|derived:")
    assert {f"{it.row.provider}|{it.txn_id}" for it in D.plan(rows, []).items} == set(keys)
