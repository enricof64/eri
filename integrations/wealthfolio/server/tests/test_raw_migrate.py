# SPDX-License-Identifier: MPL-2.0
"""SPEC §925.3 (phase R5): the migration of the workflow's feed into the encrypted raw ledger and its parity check. Memory store;
every row is invented. The real-Postgres run (read-only role, SQL aggregates, a killed process) is test_raw_pg_real.py."""
import copy
import json
import random
from datetime import date, timedelta

import pytest

from finance_agent.native import rawcrypto
from finance_agent.native.rawdb import LegacyRow
from finance_agent.native.rawledger import MemoryRawStore
from finance_agent.native.rawmigrate import (AccountSpec, Cursor, MemoryMigrationSource, MigrationError, Plan, load_plan, parity, refs_for, run)

from raw_switch_support import PERSON, make_sink, records_of, snapshot
from raw_switch_support import run as arun

MARK = "ZZ-MARKER-LEGACY-TEXT"


def lrow(account, day, cents, desc, provider="enable_banking", tid="", kind="", src="bank-acct-1", cur="EUR", raw=True):
    return LegacyRow(provider, src, account, tid, day, cents, cur, desc, kind, "", raw)


def feed(seed=0, n=120, accounts=("w-1", "w-2")):
    """An invented table shaped like the workflow's: two sources, signed and unsigned amounts, zero-amount trades, twins, duplicate ids."""
    rng = random.Random(seed)
    rows, payloads = [], {}
    base = date(2026, 1, 1)
    for i in range(n):
        acc = rng.choice(accounts)
        day = base + timedelta(days=rng.randrange(0, 330))
        prov = rng.choice(["enable_banking", "wealthfolio_backfill"])
        c = rng.choice([1250, 1250, 4000, 9999, 15000])
        kind = rng.choice(["", "", "DEPOSIT", "WITHDRAWAL", "FEE"])
        rows.append(lrow(acc, day, c, f"{rng.choice(['bakery', 'rent', 'fuel', 'salary', 'train'])} {rng.choice(['a', 'b'])}", prov,
                         f"t{i}" if rng.random() < 0.7 else "", kind, src="bank-" + acc if prov == "enable_banking" else ""))
        payloads[len(rows) - 1] = {"i": i, "note": "orig"}
    rows.append(lrow("w-1", date(2026, 2, 3), 0, "buy trade", "wealthfolio_backfill", "tz", "BUY", src=""))             # not cash flow
    rows.append(lrow("w-1", date(2026, 3, 3), 700, "dup id one", "enable_banking", "DUPID", src="bank-w-1"))                          # one id twice
    rows.append(lrow("w-1", date(2026, 3, 9), 800, "dup id two", "enable_banking", "DUPID", src="bank-w-1"))
    rows.append(lrow("w-2", date(2026, 3, 9), 333, MARK, "enable_banking", "twin-a", src="bank-w-2"))
    rows.append(lrow("w-2", date(2026, 3, 9), 333, MARK, "enable_banking", "twin-b", src="bank-w-2"))                                   # an identical twin
    return rows, payloads


def plan_of(*accs):
    return Plan(PERSON, tuple(AccountSpec(a) for a in accs))


def world(tmp_path, seed=0, n=120):
    rows, pl = feed(seed, n)
    return make_sink(tmp_path), MemoryMigrationSource(rows, pl), plan_of("w-1", "w-2"), rows


def test_migration_then_parity_passes_and_every_cash_row_is_a_sighting(tmp_path):
    sink, src, plan, rows = world(tmp_path)
    rep = arun(run(sink, src, plan, dry_run=False))
    cash = [r for r in rows if r.cents != 0]
    assert not rep.halted and rep.rows == len(cash) and rep.non_cash == 1 and rep.id_collisions == 2
    assert sum(1 for s in sink.store.sources if s["provider"].startswith("migration:")) == len(cash)
    par = arun(parity(sink, src, plan))
    assert par.passed, par.as_dict()
    assert par.as_dict()["source_rows"] == len(cash) == par.as_dict()["ledger_sightings"]


def test_twins_and_the_two_legacy_sources_of_one_movement_are_kept_distinct_and_joined_correctly(tmp_path):
    sink, src, plan, _ = world(tmp_path)
    arun(run(sink, src, plan, dry_run=False))
    twins = [r for r in records_of(sink.store) if r[1] == date(2026, 3, 9) and r[2] == 333]
    assert len(twins) == 2                                           # two identical payments are two records
    # the same movement in the two legacy sources: one record, two sightings (never a fuzzy merge of neighbouring days)
    sink2 = make_sink(tmp_path, MemoryRawStore())
    rows = [lrow("w-1", date(2026, 5, 1), 2500, "coffee shop", "enable_banking", "e1"),
            lrow("w-1", date(2026, 5, 1), 2500, "coffee shop", "wealthfolio_backfill", "b1", src=""),
            lrow("w-1", date(2026, 5, 2), 2500, "coffee shop", "enable_banking", "e2")]      # next day, same text: NOT merged
    src2 = MemoryMigrationSource(rows)
    arun(run(sink2, src2, plan_of("w-1"), dry_run=False))
    recs = records_of(sink2.store)
    assert sorted((r[1], r[4]) for r in recs) == [(date(2026, 5, 1), 2), (date(2026, 5, 2), 1)]
    assert arun(parity(sink2, src2, plan_of("w-1"))).passed


def test_rerun_adds_nothing_and_dry_run_writes_nothing(tmp_path):
    sink, src, plan, _ = world(tmp_path)
    snap0 = snapshot(sink.store)
    dry = arun(run(sink, src, plan, dry_run=True))
    assert dry.dry_run and dry.new > 0 and snapshot(sink.store) == snap0          # no key, no batch, no record
    arun(run(sink, src, plan, dry_run=False))
    first = records_of(sink.store)
    rep = arun(run(sink, src, plan, dry_run=False))                                # no cursor: every window planned again
    assert records_of(sink.store) == first and rep.new == 0
    n_src = sum(1 for s in sink.store.sources)
    arun(run(sink, src, plan, dry_run=False))
    assert sum(1 for s in sink.store.sources) == n_src


@pytest.mark.parametrize("kill_after", [1, 3, 7])
def test_kill_and_resume_gives_the_same_ledger_as_an_uninterrupted_run(tmp_path, kill_after):
    rows, pl = feed(3)
    ref_sink = make_sink(tmp_path, MemoryRawStore())
    arun(run(ref_sink, MemoryMigrationSource(rows, pl), plan_of("w-1", "w-2"), dry_run=False))
    expected = sorted(r[1:] for r in records_of(ref_sink.store))      # the salt of a ref is per store: compare without it

    store = MemoryRawStore()
    sink = make_sink(tmp_path, store)
    src = MemoryMigrationSource(rows, pl)
    cur_path = str(tmp_path / "cursor.json")
    plan = plan_of("w-1", "w-2")
    count = {"n": 0}

    class Killed(BaseException):
        pass

    def die(_w):
        count["n"] += 1
        if count["n"] == kill_after:
            raise Killed()

    with pytest.raises(Killed):
        arun(run(sink, src, plan, cursor=Cursor(cur_path, plan.sha()), dry_run=False, after_window=die))
    done = json.loads(open(cur_path).read())["done"]
    assert len(done) == kill_after
    # a second kill BETWEEN the commit and the cursor write: the cursor loses its last window, the ledger already has it
    cur = json.loads(open(cur_path).read())
    cur["done"] = cur["done"][:-1]
    open(cur_path, "w").write(json.dumps(cur))
    rep = arun(run(sink, src, plan, cursor=Cursor(cur_path, plan.sha()), dry_run=False))
    assert not rep.halted
    assert sorted(r[1:] for r in records_of(store)) == expected
    assert arun(parity(sink, src, plan)).passed


def test_parity_finds_a_missing_row_an_extra_row_a_wrong_sum_and_a_swapped_day(tmp_path):
    sink, src, plan, rows = world(tmp_path)
    arun(run(sink, src, plan, dry_run=False))
    st = sink.store

    def bad(mutate):
        s2 = MemoryRawStore()
        s2.__dict__.update(copy.deepcopy(st.__dict__))
        mutate(s2)
        sk = make_sink(tmp_path, s2)
        return arun(parity(sk, src, plan)).as_dict()

    def missing(s2):
        sid = next(i for i, s in enumerate(s2.sources) if s["provider"].startswith("migration:"))
        del s2.sources[sid]
    r = bad(missing)
    assert not r["passed"] and any(a["status"] in ("count", "missing_in_ledger") for a in r["not_matching"])

    def wrong_sum(s2):
        rid = next(iter(s2.records))
        s2.records[rid]["cents"] += 1
    r = bad(wrong_sum)
    assert not r["passed"] and any(a["status"] == "sum" for a in r["not_matching"])

    def swapped_day(s2):                                        # same count, same sum, different day inside the month
        rid = next(iter(s2.records))
        d = s2.records[rid]["booked_at"]
        s2.records[rid]["booked_at"] = d.replace(day=2 if d.day != 2 else 3)
    r = bad(swapped_day)
    assert not r["passed"] and any(a["status"] == "checksum" for a in r["not_matching"])

    def extra(s2):
        s2.sources.append(dict(next(s for s in s2.sources if s["provider"].startswith("migration:")), id=99999, txn_id="zzz", sha="zz"))
    r = bad(extra)
    assert not r["passed"]


def test_a_ledger_account_outside_the_plan_fails_parity_and_an_empty_ledger_is_all_missing(tmp_path):
    sink, src, plan, _ = world(tmp_path)
    assert not arun(parity(sink, src, plan)).passed                  # nothing migrated yet
    arun(run(sink, src, plan, dry_run=False))
    assert arun(parity(sink, src, plan)).passed
    assert not arun(parity(sink, src, plan_of("w-1"))).passed        # w-2's buckets are outside this plan: refused as incomplete


def test_reports_carry_no_text_no_single_amount_and_no_id(tmp_path):
    sink, src, plan, _ = world(tmp_path)
    out = json.dumps(arun(run(sink, src, plan, dry_run=False)).as_dict()) + json.dumps(arun(parity(sink, src, plan)).as_dict())
    assert MARK not in out and "bank-w-1" not in out and "twin-a" not in out and "DUPID" not in out


def test_the_payload_is_the_encrypted_original_and_a_row_without_raw_json_still_migrates(tmp_path):
    rows = [lrow("w-1", date(2026, 5, 1), 2500, "x", "enable_banking", "e1"), lrow("w-1", date(2026, 5, 2), 100, "y", "enable_banking", "e2", raw=False)]
    sink = make_sink(tmp_path)
    src = MemoryMigrationSource(rows, {0: {"secret": MARK}})
    arun(run(sink, src, plan_of("w-1"), dry_run=False))
    blobs = [s["payload"] for s in sink.store.sources]
    assert sum(b is not None for b in blobs) == 1 and all(MARK.encode() not in b for b in blobs if b)
    assert arun(parity(sink, src, plan_of("w-1"))).passed


def test_legacy_account_ids_become_aliases_and_a_second_run_is_stable(tmp_path):
    sink, src, plan, _ = world(tmp_path)
    arun(run(sink, src, plan, dry_run=False))
    maps = arun(sink.mappings(PERSON))
    assert ("enable_banking", "bank-w-1") in {(p, u) for p, u, _r in maps}
    refs = arun(refs_for(sink, plan))
    assert {r for _p, _u, r in maps} <= set(refs.values())
    rep = arun(run(sink, src, plan, dry_run=False))
    assert rep.map_conflicts == 0


def test_the_account_number_file_gives_the_ref_any_provider_would_give(tmp_path):
    f = tmp_path / "n"
    f.write_text("FR76 0000 1000 0200 0000 0000 150\n")
    f.chmod(0o600)
    sink = make_sink(tmp_path)
    plan = Plan(PERSON, (AccountSpec("w-1", number_file=str(f)),))
    assert arun(refs_for(sink, plan))["w-1"] == arun(sink.account_ref(PERSON, "FR7600001000020000000000150"))
    f.chmod(0o644)
    with pytest.raises(MigrationError) as e:
        arun(refs_for(sink, plan))
    assert e.value.code == "number_file_not_private"


def test_cursor_refuses_another_plan_and_a_damaged_file_and_is_written_atomically(tmp_path):
    p = str(tmp_path / "c.json")
    Cursor(p, "aaa").mark("w-1|2026-01")
    assert Cursor(p, "aaa").has("w-1|2026-01")
    with pytest.raises(MigrationError) as e:
        Cursor(p, "bbb")
    assert e.value.code == "cursor_for_another_plan"
    open(p, "w").write("{not json")
    with pytest.raises(MigrationError) as e:
        Cursor(p, "aaa")
    assert e.value.code == "cursor_unreadable"
    assert [x for x in tmp_path.iterdir() if x.name.startswith(".cursor-")] == []


def test_load_plan_and_a_staged_run_with_a_limit(tmp_path):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"person": PERSON, "accounts": {"w-1": {}, "w-2": {"key": "label-2"}}}))
    plan = load_plan(str(f))
    assert [a.legacy_id for a in plan.accounts] == ["w-1", "w-2"]
    f.write_text("[]")
    with pytest.raises(MigrationError):
        load_plan(str(f))
    sink, src, plan, _ = world(tmp_path)
    rep = arun(run(sink, src, plan, dry_run=False, limit=2))
    assert rep.windows_done == 2
    assert not arun(parity(sink, src, plan)).passed                 # a staged run is not a finished one
    arun(run(sink, src, plan, cursor=Cursor(None, plan.sha()), dry_run=False))
    assert arun(parity(sink, src, plan)).passed


def test_a_legacy_account_id_that_points_at_two_ledger_accounts_is_counted_and_left_alone(tmp_path):
    rows = [lrow("w-1", date(2026, 5, 1), 100, "a", "enable_banking", "e1", src="shared-id"),
            lrow("w-2", date(2026, 5, 1), 200, "b", "enable_banking", "e2", src="shared-id")]
    sink, src = make_sink(tmp_path), MemoryMigrationSource(rows)
    rep = arun(run(sink, src, plan_of("w-1", "w-2"), dry_run=False))
    assert rep.map_conflicts == 1 and len(arun(sink.mappings(PERSON))) == 1


def test_the_source_statements_are_a_fixed_list_of_selects_and_nothing_else_runs():
    import asyncio
    import re
    from finance_agent.native import rawmigrate
    from finance_agent.native.rawdb import SourceError
    for sql in rawmigrate.STATEMENTS[-3:]:                 # the three of this module (the legacy ones are pinned by their own tests)
        assert sql.lstrip().upper().startswith("SELECT"), sql[:30]
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|CREATE|GRANT)\b", sql, re.I)
    src = rawmigrate.PgMigrationSource("postgresql://nobody@127.0.0.1:1/none")
    with pytest.raises(SourceError):
        asyncio.run(src._run("DELETE FROM raw_transactions", {}))
    with pytest.raises(SourceError):
        asyncio.run(src._run("SELECT 1", {}))


def _eb_original(ref, day, amount, text, party="Acme Shop"):
    from raw_switch_support import eb_entry
    return eb_entry(ref, day, amount, text, party)


def test_the_overlap_week_at_the_swap_merges_with_the_native_feed_instead_of_duplicating(tmp_path):
    """The workflow's own wording differs from the bank's remittance text; the migration reads the stored original through the
    adapter's parser, so the native download of the same days finds the same fingerprints (no new, no doubtful)."""
    from finance_agent.native.rawledger import BatchSpec
    from raw_switch_support import eb_inputs
    originals = [_eb_original("E1", "2026-12-10", -12.5, "CARD PAYMENT CORNER BAKERY 10/12"),
                 _eb_original("E2", "2026-12-11", -48.9, "DIRECT DEBIT POWER SUPPLIER CONTRACT 7781234"),
                 _eb_original("E3", "2026-12-12", 1500.0, "SALARY DECEMBER ACME LTD")]
    rows = [lrow("w-1", date(2026, 12, 10), 1250, "wf: bakery", "enable_banking", "E1", "WITHDRAWAL", src="bank-w-1"),
            lrow("w-1", date(2026, 12, 11), 4890, "wf: power bill", "enable_banking", "E2", "WITHDRAWAL", src="bank-w-1"),
            lrow("w-1", date(2026, 12, 12), 150000, "wf: salary", "enable_banking", "E3", "DEPOSIT", src="bank-w-1")]
    sink = make_sink(tmp_path)
    src = MemoryMigrationSource(rows, {0: originals[0], 1: originals[1], 2: originals[2]})
    arun(run(sink, src, plan_of("w-1"), dry_run=False))
    ref = arun(refs_for(sink, plan_of("w-1")))["w-1"]
    before = records_of(sink.store)
    native = eb_inputs(ref, originals, uid="bank-w-1")                  # what the native sync lists for the same days
    ip = arun(sink.preview(PERSON, native, feed_coverage=False))
    assert ip.counts["new"] == 0 and ip.counts["doubtful"] == 0 and ip.counts["present"] == 3
    res = arun(sink.append(PERSON, BatchSpec("enable_banking", "sync"), native))
    assert res.counts["new"] == 0 and records_of(sink.store) == [(*r[:4], 2) for r in before]
    # the column's own wording would NOT have merged: that is why the original is read (the control group)
    other = make_sink(tmp_path, MemoryRawStore())
    src2 = MemoryMigrationSource(rows)                                   # no original object stored: the column text is used
    arun(run(other, src2, plan_of("w-1"), dry_run=False))
    ref2 = arun(refs_for(other, plan_of("w-1")))["w-1"]
    ip2 = arun(other.preview(PERSON, eb_inputs(ref2, originals, uid="bank-w-1"), feed_coverage=False))
    assert ip2.counts["new"] + ip2.counts["doubtful"] > 0


def test_a_ledger_account_a_feed_already_wrote_to_is_refused_unless_said_otherwise(tmp_path):
    from finance_agent.native.rawledger import BatchSpec
    from raw_switch_support import eb_entry, eb_inputs
    sink, src, plan, _ = world(tmp_path)
    ref = arun(refs_for(sink, plan))["w-1"]
    arun(sink.append(PERSON, BatchSpec("enable_banking", "sync"), eb_inputs(ref, [eb_entry("N1", "2026-12-01", -9.0, "native text")])))
    with pytest.raises(MigrationError) as e:
        arun(run(sink, src, plan, dry_run=True))
    assert e.value.code == "account_has_native_data"
    assert arun(run(sink, src, plan, dry_run=True, allow_native_data=True)).rows > 0


def test_the_plan_prints_an_opaque_label_per_account_so_a_rehearsal_and_the_real_run_can_be_compared(tmp_path):
    sink, src, plan, _ = world(tmp_path)
    rep = arun(run(sink, src, plan, dry_run=True))
    assert set(rep.accounts) == {"w-1", "w-2"} and all(len(v) == 8 for v in rep.accounts.values())


def test_parity_split_agrees_for_a_transfer_out_row_and_fails_when_the_ledger_loses_its_kind(tmp_path):
    """A TRANSFER_OUT row is a transfer on the source side; the ledger side must classify it the same way, not as spending."""
    rows = [lrow("w-1", date(2026, 5, 2), 12000, "Nova salary", "enable_banking", "t1", "DEPOSIT", src="bank-w-1"),
            lrow("w-1", date(2026, 5, 9), 5000, "to Luna savings", "enable_banking", "t2", "TRANSFER_OUT", src="bank-w-1"),
            lrow("w-1", date(2026, 5, 11), -2500, "example.org shop", "enable_banking", "t3", "", src="bank-w-1")]
    src = MemoryMigrationSource(rows, {})
    plan = plan_of("w-1")
    sink = make_sink(tmp_path)
    arun(run(sink, src, plan, dry_run=False))
    par = arun(parity(sink, src, plan))
    assert par.passed and not par.totals_differences, par.as_dict()
    # the ledger keeps the kind in its source meta; without it the same row would count as spending on one side only
    s2 = MemoryRawStore()
    s2.__dict__.update(copy.deepcopy(sink.store.__dict__))
    for s in s2.sources:
        s["meta"].pop("legacy_kind", None)
    bad = arun(parity(make_sink(tmp_path, s2), src, plan))
    assert not bad.passed and bad.totals_differences and not bad.as_dict()["not_matching"]
