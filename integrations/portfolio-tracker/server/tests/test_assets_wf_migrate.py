# SPDX-License-Identifier: MPL-2.0
"""The wrapper -> native asset migration: invented assets (Nova, Luna), an in-memory store, a fake read-only wrapper. No network, no database."""
import json
import os
import stat
from datetime import date

import pytest
from assets_support import run

from finance_agent.assets import wf_migrate as W
from finance_agent.assets.model import AssetRec, Link, Owner, Valuation
from finance_agent.assets.store import MemoryAssets

ENV = {"FINANCE_ASSETS_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1"}


class FakeWf:
    def __init__(self):
        self.reads = []
        self._assets = [
            {"id": "w-house", "kind": "PROPERTY", "name": "Nova House", "quoteCcy": "EUR", "isActive": True},
            {"id": "w-car", "kind": "VEHICLE", "name": "Luna Car", "quoteCcy": "EUR", "isActive": False},
            {"id": "w-coin", "kind": "COLLECTIBLE", "name": "Nova Coin", "quoteCcy": "USD", "isActive": True},
            {"id": "w-loan", "kind": "LIABILITY", "name": "Nova Loan", "quoteCcy": "EUR"},
            {"id": "w-etf", "kind": "INVESTMENT", "name": "Example ETF", "quoteCcy": "EUR"},
            {"id": "w-empty", "kind": "PROPERTY", "name": "No Value", "quoteCcy": "EUR"},
        ]
        self.q = {
            "w-house": [{"timestamp": "2026-01-01T00:00:00Z", "close": "200000.00", "currency": "EUR"},
                        {"timestamp": "2026-06-01T00:00:00Z", "close": "210000.5", "currency": "EUR"}],
            "w-car": [{"timestamp": "2026-03-01T00:00:00Z", "close": "9000", "currency": "EUR"}],
            "w-coin": [{"timestamp": "2026-02-01T00:00:00Z", "close": "100", "currency": "USD"},
                       {"timestamp": "2026-02-02T00:00:00Z", "close": "7", "currency": "EUR"}],      # another currency: refused
            "w-loan": [{"timestamp": "2026-01-01T00:00:00Z", "close": "50000", "currency": "EUR"}],
        }

    async def assets(self):
        self.reads.append("assets")
        return self._assets

    async def quote_history(self, asset_id):
        self.reads.append("quote_history")
        return self.q.get(asset_id, [])


def cli(*argv, source=None, store=None):
    lines = []
    code = run(W.run(list(argv), source=source, store=store, env=ENV, out=lines.append))
    return code, lines


def test_preview_counts_and_writes_nothing():
    src, st = FakeWf(), MemoryAssets()
    plan = run(W.build_plan(src, st, "alice"))
    d = plan.as_dict()
    assert (d["assets_new"], d["valuations_new"], d["assets_present"]) == (3, 4, 0)
    assert d["liabilities_not_imported"] == 1 and d["other_kinds_skipped"] == 1 and d["skipped_no_valuation"] == 1
    assert d["quotes_in_another_currency_refused"] == 1 and d["collectibles_to_review"] == 1
    assert run(st.assets("alice")) == []
    code, lines = cli("preview", "--person", "alice", source=src, store=st)
    assert code == 0 and "assets_new=3" in lines[0]
    assert "Nova" not in " ".join(lines) and "200000" not in " ".join(lines)


def test_commit_is_idempotent_with_provenance_and_exact_cents(tmp_path):
    src, st, rf = FakeWf(), MemoryAssets(), str(tmp_path / "revert.json")
    code, lines = cli("commit", "--person", "alice", "--expect-assets", "3", "--expect-valuations", "4", "--revert-file", rf, source=src, store=st)
    assert code == 0 and json.loads(lines[0]) == {"assets_added": 3, "valuations_added": 4}
    assets = {a.name: a for a in run(st.assets("alice"))}
    assert set(assets) == {"Nova House", "Luna Car", "Nova Coin"}
    house = assets["Nova House"]
    assert house.provider is None and house.attributes["migration"] == W.TAG and house.category == "real_estate" and house.currency == "EUR"
    assert house.scope == "person:alice" and house.owners == (Owner("alice", 100.0),)
    assert assets["Luna Car"].status == "archived" and assets["Nova Coin"].category == "collection" and assets["Nova Coin"].currency == "USD"
    vals = run(st.valuations("alice", house.id))
    assert [(v.on_date, v.amount, v.source, v.kind, v.accepted) for v in vals] == [
        (date(2026, 1, 1), 200000.0, W.SOURCE, "declared", True), (date(2026, 6, 1), 210000.5, W.SOURCE, "declared", True)]
    assert stat.S_IMODE(os.stat(rf).st_mode) == 0o600
    again = run(W.build_plan(src, st, "alice")).as_dict()
    assert (again["assets_new"], again["valuations_new"], again["assets_present"]) == (0, 0, 3)
    code, lines = cli("commit", "--person", "alice", "--expect-assets", "0", "--expect-valuations", "0", "--revert-file", rf, source=src, store=st)
    assert code == 0 and json.loads(lines[0]) == {"assets_added": 0, "valuations_added": 0}
    assert len(run(st.assets("alice"))) == 3


def test_commit_refuses_when_the_numbers_are_not_the_previews(tmp_path):
    code, lines = cli("commit", "--person", "alice", "--expect-assets", "9", "--expect-valuations", "4",
                      "--revert-file", str(tmp_path / "r.json"), source=FakeWf(), store=MemoryAssets())
    assert code == 2 and "preview again" in lines[0]
    code, _ = cli("commit", "--person", "alice", source=FakeWf(), store=MemoryAssets())
    assert code == 2


def test_resume_after_a_partial_run_adds_only_the_rest(tmp_path):
    src, st = FakeWf(), MemoryAssets()
    plan = run(W.build_plan(src, st, "alice"))
    first = plan.assets[0]
    run(st.save_asset("alice", AssetRec(id=first.native_id, scope="person:alice", person="alice", name="x", category=first.category,
                                        currency=first.currency, attributes={"migration": W.TAG}, owners=(Owner("alice", 100.0),))))
    left = run(W.build_plan(src, st, "alice"))
    assert left.new_assets == 2 and left.new_valuations == plan.new_valuations
    res = run(W.commit(st, "alice", left, left.new_assets, left.new_valuations, str(tmp_path / "r.json")))
    assert res["assets_added"] == 2
    assert len(run(st.valuations("alice", first.native_id))) == len(first.valuations)


def test_an_existing_asset_is_never_overwritten(tmp_path):
    src, st = FakeWf(), MemoryAssets()
    run(W.commit(st, "alice", run(W.build_plan(src, st, "alice")), 3, 4, str(tmp_path / "r.json")))
    house = next(a for a in run(st.assets("alice")) if a.category == "real_estate")
    house.name = "Renamed by the person"
    run(st.save_asset("alice", house))
    run(W.commit(st, "alice", run(W.build_plan(src, st, "alice")), 0, 0, str(tmp_path / "r.json")))
    assert next(a for a in run(st.assets("alice")) if a.id == house.id).name == "Renamed by the person"


def test_category_map_overrides_collectibles_and_bad_entries_stop_the_commit(tmp_path):
    src, st = FakeWf(), MemoryAssets()
    h = W.handle("w-coin")
    plan = run(W.build_plan(src, st, "alice", {h: "watch"}))
    assert next(a for a in plan.assets if a.handle == h).category == "watch"
    bad = run(W.build_plan(src, st, "alice", {h: "spaceship"}))
    assert bad.bad_categories == [h]
    with pytest.raises(W.MigrateError):
        run(W.commit(st, "alice", bad, bad.new_assets, bad.new_valuations, str(tmp_path / "r.json")))
    rv = str(tmp_path / "review.json")
    cli("preview", "--person", "alice", "--review-file", rv, source=src, store=st)
    assert stat.S_IMODE(os.stat(rv).st_mode) == 0o600
    assert json.load(open(rv))["collectibles"][0]["handle"] == h


def test_verify_reports_match_then_mismatch_without_amounts(tmp_path):
    src, st = FakeWf(), MemoryAssets()
    run(W.commit(st, "alice", run(W.build_plan(src, st, "alice")), 3, 4, str(tmp_path / "r.json")))
    code, lines = cli("verify", "--person", "alice", source=src, store=st)
    text = "\n".join(lines)
    assert code == 0 and "MISMATCH" not in text and "assets_checked: 3" in text
    src.q["w-house"][1]["close"] = "1"                                   # the wrapper changes after the migration
    code, lines = cli("verify", "--person", "alice", "--json", source=src, store=st)
    res = json.loads(lines[0])
    assert code == 1 and res["latest_value_per_asset"] == "MISMATCH" and res["latest_value_sum_per_currency"] == "MISMATCH"
    assert "210000" not in lines[0] and "Nova" not in lines[0]


def test_revert_removes_only_untouched_migrated_assets(tmp_path):
    src, st, rf = FakeWf(), MemoryAssets(), str(tmp_path / "r.json")
    run(W.commit(st, "alice", run(W.build_plan(src, st, "alice")), 3, 4, rf))
    own = AssetRec(id="ast_manual000001", scope="person:alice", person="alice", name="Mine", category="other", currency="EUR",
                   owners=(Owner("alice", 100.0),))
    run(st.save_asset("alice", own))
    by = {a.category: a for a in run(st.assets("alice"))}
    run(st.add_valuation("alice", Valuation(asset_id=by["vehicle"].id, on_date=date(2026, 9, 1), amount=1.0, currency="EUR")))   # edited since
    run(st.add_link("alice", Link(kind="document", target_id="doc1", asset_id=by["collection"].id)))
    assert run(W.revert(st, "alice", rf, apply=False)) == {"would_remove": 1, "edited_since_kept": 1, "linked_kept": 1}
    assert len(run(st.assets("alice"))) == 4
    assert run(W.revert(st, "alice", rf, apply=True))["removed"] == 1
    left = {a.category for a in run(st.assets("alice"))}
    assert left == {"other", "vehicle", "collection"} and "real_estate" not in left


def test_flag_off_refuses_and_the_wrapper_client_has_no_write_method():
    lines = []
    assert run(W.run(["preview", "--person", "alice"], source=FakeWf(), store=MemoryAssets(), env={}, out=lines.append)) == 2
    rd = W._QuoteReader(object())
    with pytest.raises(AttributeError):
        rd.delete_quote
    with pytest.raises(AttributeError):
        rd.put


def test_cents_is_exact_and_rejects_junk():
    assert W.cents("210000.5") == 21000050 and W.cents(0.1 + 0.2) == 30 and W.cents("x") is None and W.cents("NaN") is None
    assert W.parse_history([{"date": "2026-01-01", "close": "-5"}, {"close": "1"}]) == {}
