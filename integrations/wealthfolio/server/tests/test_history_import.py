# SPDX-License-Identifier: MPL-2.0
"""SPEC §934: history import (preview / commit) against synthetic legacy rows and the in-memory native store."""
import asyncio
import json
from datetime import date

import pytest
from history_fixtures import BOUNDARY, SECRET_WORDS, legacy_rows, lrow, native_store

from finance_agent.native import history as H
from finance_agent.native.boundary import Boundary
from finance_agent.native.model import FeedTransaction, with_fingerprints
from finance_agent.native.rawdb import MemoryLegacySource


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def boundaries_file(tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCE_HISTORY_BOUNDARIES_FILE", str(tmp_path / "boundaries.json"))
    return tmp_path / "boundaries.json"


async def setup(rows=None):
    store = await native_store()
    aliases = H.MemoryAliasStore()
    await aliases.set("carol", "L-1", "acc-1")
    await aliases.set("carol", "L-2", "acc-2")
    return MemoryLegacySource(rows if rows is not None else legacy_rows()), store, aliases


def plan_of(src, store, aliases, accts=("L-1",)):
    return run(H.build_plan(src, store, aliases, "carol", Boundary(BOUNDARY), list(accts)))


def test_preview_counts_and_flags():
    src, store, aliases = run(setup())
    p = plan_of(src, store, aliases)
    a = p.accounts[0]
    # 7 rows before the boundary: t1 t2 t3 t4 t5(not cash) t6 t6-dup, plus the id-less one = 8 rows listed
    assert (a.rows, a.new, a.doubtful, a.not_cash, a.present) == (8, 6, 1, 1, 0)
    assert a.without_id == 1 and a.without_raw_json == 1 and a.cross_account_ids == 0
    assert (a.first, a.last) == ("2026-05-02", "2026-06-22")
    assert p.unmapped == [] and p.refusals == []
    # nothing was written by the preview
    assert run(store.transactions(["acc-1"], date(1900, 1, 1), date(2999, 1, 1))) == []


def test_cross_account_ids_are_reported_not_merged():
    src, store, aliases = run(setup())
    p = plan_of(src, store, aliases, ("L-1", "L-2"))
    assert p.new == 7                                   # t1 on L-2 is its own movement: imported on its account
    assert sum(a.cross_account_ids for a in p.accounts) >= 1


def test_unmapped_account_is_reported_and_commit_refuses():
    src, store, aliases = run(setup())
    p = plan_of(src, store, aliases, ("L-1", "L-9"))
    assert p.unmapped == ["L-9"] and p.refusals
    with pytest.raises(H.HistoryError, match="no alias"):
        run(H.commit(store, p, p.new, p.doubtful))
    assert run(store.transactions(["acc-1"], date(1900, 1, 1), date(2999, 1, 1))) == []


def test_commit_applies_exactly_the_plan_and_rerun_adds_nothing():
    src, store, aliases = run(setup())
    p = plan_of(src, store, aliases)
    res = run(H.commit(store, p, p.new, p.doubtful))
    assert res["added"] == 6
    rows = run(store.transactions(["acc-1"], date(1900, 1, 1), date(2999, 1, 1)))
    assert len(rows) == 6 and {r["provider"] for r in rows} == {"legacy:bankfeed", "legacy:wealthfolio_backfill"}
    assert all(r["date"] < BOUNDARY for r in rows)                     # the boundary day and later stay out
    by = {r["description"]: [] for r in rows}
    for r in rows:
        by[r["description"]].append(r["amount"])
    assert sorted(by["ZEBRA CAFE"]) == [-12.5, -12.5, -4.5, -3.0]      # the twins stay two; the duplicated id is not imported
    assert -800.0 in [r["amount"] for r in rows if r["description"] == "QUOKKA RENT"]      # positive + WITHDRAWAL kind -> negative
    p2 = plan_of(src, store, aliases)
    assert (p2.new, p2.doubtful, p2.accounts[0].present) == (0, 1, 6)
    assert run(H.commit(store, p2, 0, p2.doubtful))["added"] == 0
    assert len(run(store.transactions(["acc-1"], date(1900, 1, 1), date(2999, 1, 1)))) == 6


def test_commit_needs_the_preview_counts_and_refuses_a_changed_plan():
    src, store, aliases = run(setup())
    p = plan_of(src, store, aliases)
    with pytest.raises(H.HistoryError, match="--expect-new"):
        run(H.commit(store, p, None, None))
    with pytest.raises(H.HistoryError, match="plan changed"):
        run(H.commit(store, p, p.new + 1, p.doubtful))
    assert run(store.transactions(["acc-1"], date(1900, 1, 1), date(2999, 1, 1))) == []


def test_plan_sha_changes_with_the_rows_and_the_boundary():
    src, store, aliases = run(setup())
    a = plan_of(src, store, aliases).sha
    assert a == plan_of(src, store, aliases).sha
    src2 = MemoryLegacySource(legacy_rows() + [lrow("L-1", date(2026, 6, 25), -5, "t10")])
    assert plan_of(src2, store, aliases).sha != a
    other = run(H.build_plan(src, store, aliases, "carol", Boundary(date(2026, 6, 2)), ["L-1"]))
    assert other.sha != a


def test_feed_rows_before_the_boundary_block_the_import():
    src, store, aliases = run(setup())
    run(store.add_transactions("acc-1", "enable_banking", with_fingerprints("acc-1", [
        FeedTransaction(account_uid="u", booked_at=date(2026, 6, 10), amount=-3.0, description="x")])))
    p = plan_of(src, store, aliases)
    assert p.refusals and "both sides" in p.refusals[0]
    with pytest.raises(H.HistoryError):
        run(H.commit(store, p, p.new, p.doubtful))


def test_imported_history_after_a_later_boundary_blocks_a_new_run():
    src, store, aliases = run(setup())
    later = run(H.build_plan(src, store, aliases, "carol", Boundary(date(2026, 7, 10)), ["L-1"]))
    run(H.commit(store, later, later.new, later.doubtful))
    p = plan_of(src, store, aliases)                                   # boundary 2026-07-01 < the earlier 07-10
    assert any("on or after the boundary" in r for r in p.refusals)


def test_a_boundary_day_row_is_on_exactly_one_side():
    src, store, aliases = run(setup())
    p = plan_of(src, store, aliases)
    run(H.commit(store, p, p.new, p.doubtful))
    imported = {r["date"] for r in run(store.transactions(["acc-1"], date(1900, 1, 1), date(2999, 1, 1)))}
    assert date(2026, 7, 1) not in imported and date(2026, 7, 5) not in imported


def test_the_plan_report_never_carries_descriptions_or_ids():
    src, store, aliases = run(setup())
    out = json.dumps(plan_of(src, store, aliases).as_dict())
    for w in SECRET_WORDS:
        assert w not in out
    assert '"t1"' not in out and "e1" not in out


def test_idless_rows_are_stable_across_runs():
    rows = [lrow("L-1", date(2026, 6, 1), -100, "", "ZEBRA CAFE"), lrow("L-1", date(2026, 6, 1), -100, "", "ZEBRA CAFE")]
    src, store, aliases = run(setup(rows))
    p = plan_of(src, store, aliases)
    assert p.new == 2 and p.accounts[0].without_id == 2
    run(H.commit(store, p, 2, 0))
    assert plan_of(src, store, aliases).new == 0


def test_alias_must_point_at_the_persons_own_account():
    src, store, aliases = run(setup())
    run(aliases.set("carol", "L-5", "acc-not-mine"))
    p = plan_of(src, store, aliases, ("L-5",))
    assert p.unmapped == ["L-5"]


def test_requires_an_explicit_account():
    src, store, aliases = run(setup())
    with pytest.raises(H.HistoryError, match="--account"):
        plan_of(src, store, aliases, ())


def test_source_only_gets_requested_accounts_and_the_boundary():
    src, store, aliases = run(setup())
    plan_of(src, store, aliases, ("L-1", "L-9"))
    kind, accounts, dal, until = src.asked[0]
    assert accounts == ("L-1",) and until == BOUNDARY             # the other people's accounts are never asked for


def test_alias_sql_is_pinned():
    for sql in (H.SQL_ALIAS_LIST, H.SQL_ALIAS_SET):
        assert "finance.account_alias" in sql and "%(" in sql
    schema = H.SCHEMA_FILE.read_text()
    assert "IF NOT EXISTS finance.account_alias" in schema and "raw_transactions" not in schema.replace("raw_transactions)", "")


def test_commit_records_the_boundary_for_the_feed_and_refuses_a_different_one(boundaries_file):
    from finance_agent.native import boundary as B
    src, store, aliases = run(setup())
    assert B.boundary_for("acc-1") is None                         # nothing recorded: the feed does nothing
    p = plan_of(src, store, aliases)
    assert run(H.commit(store, p, p.new, p.doubtful))["boundaries_recorded"] == 1
    assert B.boundary_for("acc-1") == BOUNDARY and B.boundary_for("acc-2") is None
    assert oct(boundaries_file.stat().st_mode & 0o777) == "0o600"
    run(H.commit(store, plan_of(src, store, aliases), 0, 1))       # a re-run keeps it
    other = run(H.build_plan(src, store, aliases, "carol", Boundary(date(2026, 6, 2)), ["L-1"]))
    assert any("different boundary" in r for r in other.refusals)


def test_commit_without_the_boundary_file_writes_nothing(monkeypatch):
    monkeypatch.delenv("FINANCE_HISTORY_BOUNDARIES_FILE")
    src, store, aliases = run(setup())
    p = plan_of(src, store, aliases)
    with pytest.raises(H.HistoryError, match="FINANCE_HISTORY_BOUNDARIES_FILE"):
        run(H.commit(store, p, p.new, p.doubtful))
    assert run(store.transactions(["acc-1"], date(1900, 1, 1), date(2999, 1, 1))) == []


def test_the_alias_system_matches_what_the_feed_reads():
    assert H.SYSTEM == "wealthfolio" and "ref, person, account_id" in H.SQL_ALIAS_LIST


def test_cross_provider_twins_are_reported_doubtful_and_not_imported():
    rows = [
        lrow("L-1", date(2026, 6, 2), -1250, "e1", "ZEBRA CAFE", provider="bankfeed"),
        lrow("L-1", date(2026, 6, 2), -1250, "w1", "ZEBRA CAFE", provider="wealthfolio_backfill"),   # same movement, second provider
        lrow("L-1", date(2026, 6, 3), 1250, "w2", "ZEBRA CAFE", provider="wealthfolio_backfill"),    # opposite sign: not a twin
        lrow("L-1", date(2026, 6, 4), -300, "e2", "ZEBRA CAFE", provider="bankfeed"),
        lrow("L-1", date(2026, 6, 4), -300, "e3", "ZEBRA CAFE", provider="bankfeed"),                # one provider, two rows: both stay
    ]
    src, store, aliases = run(setup(rows))
    p = plan_of(src, store, aliases)
    assert (p.new, p.doubtful, p.accounts[0].cross_provider_twins) == (4, 1, 1)
    res = run(H.commit(store, p, p.new, p.doubtful))
    assert res["added"] == 4
