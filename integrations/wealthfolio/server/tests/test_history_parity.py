# SPDX-License-Identifier: MPL-2.0
"""SPEC §934: the parity report on invented data: golden vectors, tiers, boundary, privacy."""
import asyncio
import json
from datetime import date

import pytest
from history_fixtures import BOUNDARY, SECRET_WORDS, legacy_rows, native_store

from finance_agent.native import history as H
from finance_agent.native import parity as P
from finance_agent.native.boundary import Boundary
from finance_agent.native.model import FeedTransaction, with_fingerprints
from finance_agent.native.rawdb import MemoryLegacySource

B = Boundary(BOUNDARY)
D = date


def S(day, cents, ident="", ref="", origin="feed"):
    return P.SideRow(day, cents, ident, ref, origin)


def acct(legacy, native, **kw):
    return P.compare_account("a", legacy, native, B, **kw)


def kinds(a):
    return sorted((d.kind, d.day, d.amount) for d in a.differences)


def test_identical_sides_pass():
    rows = [S(D(2026, 7, 2), -100), S(D(2026, 7, 2), -100), S(D(2026, 7, 3), 500)]
    a = acct(rows, rows)
    assert a.differences == [] and a.matched == 3 and a.legacy_sum == a.native_sum


def test_missing_extra_and_wrong_sum_are_each_reported():
    legacy = [S(D(2026, 7, 2), -100), S(D(2026, 7, 3), -200), S(D(2026, 7, 4), 300)]
    native = [S(D(2026, 7, 2), -100), S(D(2026, 7, 4), 350), S(D(2026, 7, 20), -5)]
    a = acct(legacy, native)
    assert kinds(a) == [("extra", "2026-07-04", "3.50"), ("extra", "2026-07-20", "-0.05"),
                        ("missing", "2026-07-03", "-2.00"), ("missing", "2026-07-04", "3.00")]
    assert a.legacy_sum != a.native_sum
    rep = P.build_report(B, (D(2026, 7, 1), D(2026, 7, 31)), {"a": legacy}, {"a": native})
    assert not rep.passed and rep.open_differences == 4


def test_identical_twins_count_one_to_one():
    a = acct([S(D(2026, 7, 2), -100)] * 2, [S(D(2026, 7, 2), -100)])
    assert kinds(a) == [("missing", "2026-07-02", "-1.00")]


def test_date_shift_single_candidate_is_reported_for_signoff_never_silent():
    a = acct([S(D(2026, 7, 2), -4321)], [S(D(2026, 7, 4), -4321)])
    assert [d.kind for d in a.differences] == ["date_shift"] and a.matched == 1
    far = acct([S(D(2026, 7, 2), -4321)], [S(D(2026, 7, 20), -4321)])
    assert sorted(d.kind for d in far.differences) == ["extra", "missing"]


def test_ambiguous_candidates_are_not_matched():
    a = acct([S(D(2026, 7, 2), -100)], [S(D(2026, 7, 3), -100), S(D(2026, 7, 4), -100)])
    assert a.matched == 0 and sorted(d.kind for d in a.differences) == ["extra", "extra", "missing"]


def test_amount_is_never_fuzzy():
    a = acct([S(D(2026, 7, 2), -1000)], [S(D(2026, 7, 2), -1001)])
    assert a.matched == 0 and len(a.differences) == 2


def test_entry_reference_matches_across_days_and_descriptions_are_irrelevant():
    a = acct([S(D(2026, 7, 2), -100, ref="r1")], [S(D(2026, 7, 15), -100, ref="r1")])
    assert a.matched == 1 and [d.kind for d in a.differences] == ["date_shift"]
    b = acct([S(D(2026, 7, 2), -100, ref="r1")], [S(D(2026, 7, 2), -100, ref="r2")])      # tier B still pairs same day/amount
    assert b.differences == []


def test_signoff_clears_a_difference_and_stale_ones_are_counted():
    legacy, native = [S(D(2026, 7, 2), -100, "x")], []
    rep = P.build_report(B, (D(2026, 7, 1), D(2026, 7, 31)), {"a": legacy}, {"a": native})
    did = rep.accounts[0].differences[0].id
    rep2 = P.build_report(B, (D(2026, 7, 1), D(2026, 7, 31)), {"a": legacy}, {"a": native}, signoff={did: "bank fee, checked", "zzz": "old"})
    assert rep2.passed and rep2.stale_signoffs == 1 and rep2.accounts[0].differences[0].signed_off
    assert rep.accounts[0].differences[0].id == did                     # ids are stable between runs


def test_months_days_and_boundary_violations():
    legacy = [S(D(2026, 6, 30), -100, origin="legacy"), S(D(2026, 7, 1), -200)]
    native = [S(D(2026, 6, 30), -100, origin="feed"), S(D(2026, 7, 1), -200, origin="feed")]
    a = acct(legacy, native)
    assert [d.kind for d in a.differences] == ["boundary_violation"]    # a feed row before the boundary is on both sides
    assert [m["month"] for m in a.months] == ["2026-06", "2026-07"] and all(m["equal"] for m in a.months)
    assert [x["day"] for x in a.days] == ["2026-06-30", "2026-07-01"] and not any(x["differs"] for x in a.days)
    late = acct([S(D(2026, 7, 1), -1)], [S(D(2026, 7, 1), -1, origin="legacy")])
    assert [d.kind for d in late.differences] == ["boundary_violation"]


def test_per_month_sums_expose_a_cross_month_shift():
    a = acct([S(D(2026, 7, 31), -100)], [S(D(2026, 8, 1), -100)])
    assert [m["equal"] for m in a.months] == [False, False] and a.differences[0].kind == "date_shift"


# ── end to end through the store ────────────────────────────────────────────

def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def boundaries_file(tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCE_HISTORY_BOUNDARIES_FILE", str(tmp_path / "b.json"))


async def imported():
    store = await native_store()
    aliases = H.MemoryAliasStore()
    await aliases.set("carol", "L-1", "acc-1")
    src = MemoryLegacySource(legacy_rows())
    plan = await H.build_plan(src, store, aliases, "carol", B, ["L-1"])
    await H.commit(store, plan, plan.new, plan.doubtful)
    return src, store, aliases


def parity(src, store, aliases, dal=D(2026, 1, 1), al=D(2026, 6, 30)):
    return run(H.run_parity(src, store, aliases, "carol", B, dal, al, ["L-1"], 3, {}))


def test_history_import_has_parity_except_the_one_doubtful_row():
    rep = parity(*run(imported()))
    a = rep.accounts[0]
    # legacy rows: 8 before the boundary minus the zero-amount trade = 7 cash rows; one of them is the duplicated id
    assert a.legacy_rows == 7 and a.native_rows == 6
    assert [(d.kind, d.amount) for d in a.differences] == [("missing", "-9.99")]
    assert rep.open_differences == 1 and rep.as_dict()["verdict"] == "fail"


def test_overlap_days_native_feed_against_the_workflow_table():
    src, store, aliases = run(imported())
    run(store.add_transactions("acc-1", "enable_banking", with_fingerprints("acc-1", [
        FeedTransaction(account_uid="u", booked_at=D(2026, 7, 1), amount=-7.0, description="OTHER WORDING"),
        FeedTransaction(account_uid="u", booked_at=D(2026, 7, 5), amount=-8.0, description="OTHER WORDING"),
        FeedTransaction(account_uid="u", booked_at=D(2026, 7, 6), amount=-1.0, description="NOT IN THE TABLE")])))
    rep = parity(src, store, aliases, D(2026, 7, 1), D(2026, 7, 31))
    a = rep.accounts[0]
    assert a.matched == 2 and [(d.kind, d.day) for d in a.differences] == [("extra", "2026-07-06")]    # different text, same match


def test_unmapped_account_is_listed_not_compared():
    src, store, aliases = run(imported())
    rep = run(H.run_parity(src, store, aliases, "carol", B, D(2026, 1, 1), D(2026, 6, 30), ["L-1", "L-9"], 3, {}))
    assert rep.unmapped_legacy == ["L-9"] and len(rep.accounts) == 1


def test_report_never_contains_descriptions_or_raw_ids():
    src, store, aliases = run(imported())
    rep = parity(src, store, aliases)
    blob = json.dumps(rep.as_dict(full=True)) + P.render_text(rep)
    for w in SECRET_WORDS + ("OTHER WORDING", "CAFE", "RENT", "PAYROLL"):
        assert w not in blob
    for tid in ("t1", "t6", "e1"):
        assert f'"{tid}"' not in blob and f" {tid} " not in blob


def test_parity_asks_only_for_the_mapped_accounts_and_window():
    src, store, aliases = run(imported())
    src.asked.clear()
    parity(src, store, aliases, D(2026, 6, 1), D(2026, 6, 30))
    _, accounts, dal, until = src.asked[0]
    assert accounts == ("L-1",) and dal == D(2026, 6, 1) and until == D(2026, 7, 1)
