# SPDX-License-Identifier: MPL-2.0
"""`history purge-duplicates`: only provable duplicates go. Invented data (accounts, days, amounts, ids)."""
import asyncio
import os
import time
from datetime import date

import pytest

from finance_agent.native import history_purge as HP
from finance_agent.native.history_purge import MemoryPurgeStore, PurgeError, Row, purge_duplicates

D = date(2026, 6, 10)
_n = [0]


def row(day=D, cents=-1250, source="legacy:alpha", raw=None, cat=None, cur="EUR", fp=None):
    _n[0] += 1
    return Row(_n[0], day, cents, cur, source, raw, cat, fp or f"{_n[0]:032x}")


def run(c):
    return asyncio.run(c)


@pytest.fixture
def dump(tmp_path):
    p = tmp_path / "dump.sql.gz"
    p.write_bytes(b"x" * 4096)
    return str(p)


def go(rows, other=None, refs=None, **kw):
    store = MemoryPurgeStore({"a1": rows, "a2": other or []}, refs)
    kw.setdefault("accounts", ["a1"])
    res = run(purge_duplicates(store, "nova", person_accounts=["a1", "a2"], **{k: v for k, v in kw.items()}))
    return store, res


def test_cross_provider_twin_is_deleted_and_rerun_deletes_nothing(dump):
    keep, dup = row(source="legacy:beta", raw=7), row(source="legacy:alpha")
    store, res = go([keep, dup], apply=True, dump_confirmed=dump)
    assert (res[0].candidates, res[0].matched, res[0].deleted) == (1, 1, 1)
    assert store.rows["a1"] == [keep] and len(store.audit) == 1 and "deleted=1" in store.audit[0][1]
    res = run(purge_duplicates(store, "nova", ["a1"], ["a1", "a2"], apply=True, dump_confirmed=dump))
    assert res[0].deleted == 0 and len(store.audit) == 1            # no second audit row


def test_dry_run_is_the_default_and_writes_nothing():
    rows = [row(source="legacy:beta", raw=7), row()]
    store, res = go(rows)
    assert res[0].matched == 1 and res[0].deleted == 0 and len(store.rows["a1"]) == 2 and store.audit == []


def test_outflow_on_one_account_and_inflow_on_another_is_not_touched(dump):
    rows = [row(source="legacy:beta", raw=7), row(cents=-5000)]
    other = [row(cents=5000, source="provider")]                   # same day, opposite sign, other account
    store, res = go(rows, other=other, apply=True, dump_confirmed=dump)
    assert res[0].deleted == 0 and res[0].skipped.get("transfer_suspect") == 1
    assert len(store.rows["a1"]) == 2


def test_the_suspect_check_uses_the_candidates_own_amount():
    r1, r2 = row(cents=-5000, source="legacy:beta", raw=7), row(cents=-5000)
    _, res = go([r1, r2], other=[row(cents=-5000, source="provider")])   # same SIGN on the other account: not a transfer
    assert res[0].matched == 1


def test_same_account_opposite_sign_is_not_a_twin(dump):
    _, res = go([row(cents=-900, source="legacy:beta", raw=7), row(cents=900)], apply=True, dump_confirmed=dump)
    assert res[0].deleted == 0 and res[0].skipped == {"no_twin": 1}


def test_other_day_or_currency_is_not_a_twin():
    rows = [row(source="legacy:beta", raw=7), row(day=date(2026, 6, 11)), row(cur="USD")]
    _, res = go(rows)
    assert res[0].matched == 0 and res[0].skipped == {"no_twin": 2}


def test_same_source_pair_is_skipped_by_default_and_matched_when_forced():
    rows = [row(raw=7), row()]
    _, res = go(rows)
    assert res[0].matched == 0 and res[0].skipped == {"same_source": 1}
    _, res = go([row(raw=7), row()], include_same_source=True)
    assert res[0].matched == 1


def test_a_row_with_a_category_or_a_reference_is_skipped():
    tw = row(source="legacy:beta", raw=7)
    c, r = row(cat="food"), row(fp="ab" * 16)
    _, res = go([tw, c, r], refs={"ab" * 6: ["transfer_link"]})
    assert res[0].matched == 0 and res[0].skipped == {"category": 1, "referenced": 1}


def test_surplus_candidates_without_a_twin_are_untouched(dump):
    rows = [row(source="legacy:beta", raw=7), row(), row(), row()]
    store, res = go(rows, apply=True, dump_confirmed=dump)
    assert (res[0].candidates, res[0].matched, res[0].deleted, res[0].skipped) == (3, 1, 1, {"surplus": 2})
    assert len(store.rows["a1"]) == 3


def test_a_twin_is_consumed_once():
    rows = [row(source="legacy:beta", raw=7), row(), row()]            # one twin, two candidates of another provider
    _, res = go(rows)
    assert (res[0].matched, res[0].skipped) == (1, {"surplus": 1})


def test_a_row_without_raw_link_never_serves_as_a_twin():
    _, res = go([row(source="legacy:beta"), row()])
    assert res[0].matched == 0


def test_rows_of_a_non_legacy_source_are_ignored():
    _, res = go([row(source="provider", raw=7), row(source="provider")])
    assert res[0].candidates == 0


def test_apply_needs_an_existing_recent_dump(tmp_path):
    with pytest.raises(PurgeError):
        go([], apply=True)
    with pytest.raises(PurgeError):
        go([], apply=True, dump_confirmed=str(tmp_path / "missing"))
    small = tmp_path / "s"
    small.write_bytes(b"x")
    with pytest.raises(PurgeError):
        go([], apply=True, dump_confirmed=str(small))
    old = tmp_path / "o"
    old.write_bytes(b"x" * 4096)
    os.utime(old, (time.time() - 5 * 86400,) * 2)
    with pytest.raises(PurgeError):
        go([], apply=True, dump_confirmed=str(old))


def test_foreign_or_missing_account_is_refused():
    with pytest.raises(PurgeError):
        go([], accounts=["zz"])
    with pytest.raises(PurgeError):
        go([], accounts=[])


def test_report_lines_carry_counts_and_ids_only():
    _, res = go([row(source="legacy:beta", raw=7), row()])
    assert res[0].line() == "account=a1 candidates=1 matched=1 skipped=0 deleted=0"


def test_statements_are_pinned():
    assert all("%(" in q or q.startswith("SELECT to_regclass") for q in HP.STATEMENTS)
    assert sum(q.startswith("DELETE") for q in HP.STATEMENTS) == 1
    assert "category IS NULL" in HP.SQL_DELETE and "raw_id IS NULL" in HP.SQL_DELETE
    for name, q in HP.REFERENCE_QUERIES:
        assert HP._table_of(q).replace("_", "") and "finance." in q
