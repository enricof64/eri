# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.11, slice P6: the provider-neutral export and its validating importer. Synthetic data only. The round trip is the
no-lock-in proof: export, import into a fresh store, export again, and the two are identical; the derived rows recompute the same."""
import csv
import io
import json
import zipfile
from datetime import date, datetime, timezone

import pytest
from portfolio_store_support import make_backend
from portfolio_switch_support import ACC, CAROL, DAVE, TODAY, on, run, seed

from finance_agent.native.portfolio import export as X
from finance_agent.native.portfolio.recompute import recompute_account
from finance_agent.native.portfolio.store import PortfolioError

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    on(monkeypatch)
    return make_backend(request.param, monkeypatch)


@pytest.fixture
def memory(monkeypatch):
    on(monkeypatch)
    return make_backend("memory", monkeypatch)


def export(b, person=CAROL, **kw):
    return run(X.build_package(b.store, person, now=NOW, **kw))


def derived(b):
    """Everything derived for the account, as sorted texts (the two backends list lots in their own order)."""
    s = b.store
    return {"lots": sorted(repr(x) for x in run(s.lots(CAROL, ACC, open_only=False))),
            "disposals": sorted(repr(x) for x in run(s.disposals(CAROL, ACC))),
            "positions": sorted(repr(x) for x in run(s.positions(CAROL, ACC))),
            "snapshots": sorted(repr(x) for x in run(s.snapshots(CAROL, ACC)))}


def same(a, b):
    return {n: v for n, v in a.items() if n != "manifest.json"} == {n: v for n, v in b.items() if n != "manifest.json"}


def test_the_package_has_exactly_the_documented_files_and_a_checksummed_manifest(memory):
    run(seed(memory))
    pk = export(memory)
    assert set(pk) == set(X.FILES)
    man = json.loads(pk["manifest.json"])
    assert man["format"] == "eri.finance.portfolio.export/v1" and man["exported_at"] == "2026-12-15T09:00:00+00:00"
    assert set(man["files"]) == set(X.FILES) - {"manifest.json"}
    assert man["files"]["activities.ndjson"]["rows"] == 8 and man["files"]["instruments.ndjson"]["rows"] == 2
    assert "carol" not in json.dumps(man) and "carol" not in b"".join(pk.values()).decode()          # the package names nobody


def test_the_ledger_is_complete_corrections_and_voids_included_numbers_are_strings(memory):
    run(seed(memory))
    rows = [json.loads(l) for l in export(memory)["activities.ndjson"].decode().splitlines()]
    assert len(rows) == 8                                                    # 6 facts + the corrected one + the voided one
    assert sum(1 for r in rows if r["voided"]) == 1 and sum(1 for r in rows if r["supersedes"]) == 1
    for r in rows:
        assert set(r) == set(X.ACTIVITY_KEYS)
        for k in ("quantity", "unit_price", "amount", "fee", "tax"):
            assert isinstance(r[k], str) and "e" not in r[k].lower()
    buy = next(r for r in rows if r["unit_price"] == "110.5")
    assert buy["fee"] == "1.5" and buy["instrument"] == "ins-atlw" and len(buy["fingerprint"]) == 64
    pr = list(csv.DictReader(io.StringIO(export(memory)["prices.csv"].decode())))
    assert [(p["listing"], p["day"], p["close"], p["kind"]) for p in pr] == [("ATLW@XAMS", "2026-12-01", "131.25", "manual"),
                                                                             ("inst:ins-art", "2026-11-30", "340.5", "manual")]


def test_two_exports_of_one_state_are_byte_identical_and_the_zip_too(memory):
    run(seed(memory))
    a, b = export(memory), export(memory)
    assert a == b and X.to_zip(a) == X.to_zip(b)
    assert X.from_zip(X.to_zip(a)) == a


@pytest.mark.parametrize("target", ["memory", "pg"])
def test_round_trip_zero_differences_and_the_derived_rows_recompute_the_same(monkeypatch, target):
    on(monkeypatch)
    src = make_backend("memory", monkeypatch)
    run(seed(src))
    first = export(src)
    dst = make_backend(target, monkeypatch)
    run(dst.account(CAROL, ACC))                                 # the account exists in the target (any settings: the package sets them)
    rep = run(X.import_package(dst.store, CAROL, first))
    assert rep.activities_new == 8 and rep.activities_already_there == 0 and rep.accounts == 1 and rep.quotes == 2
    again = export(dst)
    assert same(first, again) and again["manifest.json"] == first["manifest.json"]       # ZERO differences, byte for byte
    run(recompute_account(src.store, CAROL, ACC, TODAY, full=True))
    run(recompute_account(dst.store, CAROL, ACC, TODAY, full=True))
    assert derived(src) == derived(dst) and derived(src)["lots"] and derived(src)["snapshots"]
    assert run(src.store.account(CAROL, ACC)).cost_basis_method == run(dst.store.account(CAROL, ACC)).cost_basis_method


def test_a_second_import_adds_nothing(be):
    run(seed(be))
    pk = export(be)
    rep1 = run(X.import_package(be.store, CAROL, pk))
    rep2 = run(X.import_package(be.store, CAROL, pk))
    assert rep1.activities_new == 0 and rep1.activities_already_there == 8 and rep2.activities_new == 0
    assert same(export(be), pk)


def test_a_dry_run_validates_and_writes_nothing(monkeypatch):
    on(monkeypatch)
    src, dst = make_backend("memory", monkeypatch), make_backend("memory", monkeypatch)
    run(seed(src))
    run(dst.account(CAROL, ACC))
    rep = run(X.import_package(dst.store, CAROL, export(src), dry_run=True))
    assert rep.dry_run and rep.activities_new == 8
    assert run(dst.store.activities(CAROL)) == [] and run(dst.store.instruments(CAROL)) == []


def test_an_export_holds_only_the_callers_rows(monkeypatch):
    on(monkeypatch)
    b = make_backend("memory", monkeypatch)
    run(seed(b, CAROL, "acc-inv"))
    run(seed(b, DAVE, "acc-dave", "-d"))
    rows = [json.loads(l) for l in export(b, DAVE)["activities.ndjson"].decode().splitlines()]
    assert rows and {r["account_id"] for r in rows} == {"acc-dave"}


def test_provider_closes_are_exported_only_on_request_and_never_imported(monkeypatch):
    from decimal import Decimal
    from datetime import datetime as dt
    from finance_agent.native.portfolio.store import StoredPrice
    from finance_agent.native.portfolio.types import PriceKind, PricePoint
    on(monkeypatch)
    src = make_backend("memory", monkeypatch)
    run(seed(src))
    run(src.store.put_prices([StoredPrice(PricePoint("ATLW@XAMS", date(2026, 12, 2), Decimal("130"), "EUR", False, "demo-provider",
                                                      PriceKind.PROVIDER), dt(2026, 12, 2, tzinfo=timezone.utc), False, "")]))
    assert b"demo-provider" not in export(src)["prices.csv"]
    full = export(src, include_provider_prices=True)
    assert b"demo-provider" in full["prices.csv"]
    dst = make_backend("memory", monkeypatch)
    run(dst.account(CAROL, ACC))
    rep = run(X.import_package(dst.store, CAROL, full))
    assert rep.skipped_market_prices == 1 and rep.quotes == 2
    assert run(dst.store.prices("ATLW@XAMS", date(2026, 12, 2), date(2026, 12, 2), CAROL)) == []     # market data is not the person's fact


def _tamper(pk, name, fn):
    out = dict(pk)
    out[name] = fn(out[name])
    man = json.loads(out["manifest.json"])
    import hashlib
    man["files"][name]["sha256"] = hashlib.sha256(out[name]).hexdigest()          # a clever tamperer fixes the checksum: rows must still be valid
    out["manifest.json"] = json.dumps(man).encode()
    return out


@pytest.mark.parametrize("name,fn,msg", [
    ("activities.ndjson", lambda b: b.replace(b'"quantity":"10"', b'"quantity":10'), "never floats"),
    ("activities.ndjson", lambda b: b.replace(b'"type":"BUY"', b'"type":"WHATEVER"', 1), "unknown type"),
    ("activities.ndjson", lambda b: b.replace(b'"account_id":"acc-inv"', b'"account_id":"acc-x"', 1), "not in settings"),
    ("activities.ndjson", lambda b: b + b"{not json}\n", "not JSON"),
    ("activities.ndjson", lambda b: b.replace(b'"instrument":"ins-atlw"', b'"instrument":"ins-ghost"', 1), "unknown instrument"),
    ("activities.ndjson", lambda b: b + b.splitlines(True)[0], "repeated"),
    ("instruments.ndjson", lambda b: b.replace(b'"currency":"EUR"', b'"currency":"eur"', 1), "currency"),
    ("settings.json", lambda b: b.replace(b'"average"', b'"best"'), "cost-basis"),
    ("prices.csv", lambda b: b.replace(b"131.25", b"-1"), "positive"),
    ("prices.csv", lambda b: b.replace(b"listing,", b"symbol,", 1), "header"),
])
def test_the_importer_refuses_a_bad_package_before_writing_anything(monkeypatch, name, fn, msg):
    on(monkeypatch)
    src, dst = make_backend("memory", monkeypatch), make_backend("memory", monkeypatch)
    run(seed(src))
    run(dst.account(CAROL, ACC))
    bad = _tamper(export(src), name, fn)
    with pytest.raises(X.ExportError) as e:
        run(X.import_package(dst.store, CAROL, bad))
    assert msg in str(e.value)
    assert run(dst.store.activities(CAROL)) == [] and run(dst.store.instruments(CAROL)) == []
    assert "carol" not in str(e.value) and "Atlas" not in str(e.value)                      # an error names a place, never a value


def test_a_changed_file_without_a_fixed_checksum_or_another_format_is_refused(monkeypatch):
    on(monkeypatch)
    src, dst = make_backend("memory", monkeypatch), make_backend("memory", monkeypatch)
    run(seed(src))
    run(dst.account(CAROL, ACC))
    pk = export(src)
    with pytest.raises(X.ExportError, match="checksum"):
        X.validate({**pk, "activities.ndjson": pk["activities.ndjson"] + b"\n "}, CAROL)
    man = json.loads(pk["manifest.json"])
    man["format"] = "eri.finance.portfolio.export/v2"
    with pytest.raises(X.ExportError, match="format"):
        X.validate({**pk, "manifest.json": json.dumps(man).encode()}, CAROL)
    with pytest.raises(X.ExportError, match="manifest"):
        X.validate({k: v for k, v in pk.items() if k != "manifest.json"}, CAROL)


def test_a_package_for_an_account_that_is_not_yours_is_refused_and_writes_nothing(monkeypatch):
    on(monkeypatch)
    src, dst = make_backend("memory", monkeypatch), make_backend("memory", monkeypatch)
    run(seed(src))
    with pytest.raises(X.ExportError, match="your investment accounts"):
        run(X.import_package(dst.store, CAROL, export(src)))                 # the account does not exist in the target
    assert run(dst.store.accounts(CAROL)) == [] and run(dst.store.instruments(CAROL)) == []


def test_the_zip_reader_refuses_foreign_names_and_a_huge_unpacked_size(monkeypatch):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("../evil.txt", "x")
    with pytest.raises(X.ExportError, match="does not know"):
        X.from_zip(out.getvalue())
    with pytest.raises(X.ExportError, match="not a zip"):
        X.from_zip(b"nope")
    monkeypatch.setattr(X, "MAX_BYTES", 10)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("prices.csv", "x" * 100)
    with pytest.raises(X.ExportError, match="too large"):
        X.from_zip(out.getvalue())


def test_a_second_person_cannot_import_into_the_first_persons_account(monkeypatch):
    on(monkeypatch)
    b = make_backend("memory", monkeypatch)
    run(seed(b, CAROL, ACC))
    pk = export(b, CAROL)
    with pytest.raises(PortfolioError):
        run(X.import_package(b.store, DAVE, pk))                              # acc-inv is Carol's: refused
    assert run(b.store.activities(DAVE)) == []
