# SPDX-License-Identifier: MPL-2.0
"""ERI Finance on a real Postgres (marker `finance_realdb`): every statement the unit suites answer with a double, run for real.

* the schema of every finance module applies twice on an empty database, as a non-superuser owner;
* the native store: round trip, de-duplication by fingerprint, one person's rows never in another's, a superuser role refused;
* the raw ledger: encrypted append, the same row seen twice is one record, the same row for another person is another record,
  append-only triggers, another person's payloads unreadable;
* the call ledger's atomic reservation and the per-person read audit (own rows only, retention);
* the view routes over the real store with two people: isolation, and the household's «never zero» rule.
Invented people and amounts only."""
from __future__ import annotations

# ruff: noqa: F811  (pytest fixtures imported by name are used as arguments)
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from finance_harness import finance_db  # noqa: F401  (fixture)

pytestmark = pytest.mark.finance_realdb
pytest.importorskip("psycopg")
pytest.importorskip("cryptography")

TODAY = date(2026, 10, 12)
NOW = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)


def run(c):
    return asyncio.run(c)


def _models():
    from finance_agent.native import model
    return model


def test_every_schema_applies_twice_as_a_non_superuser(finance_db):
    import psycopg
    from finance_agent import readaudit
    from finance_agent.native import budget, person_setting, rawledger
    from finance_agent.native.store import PgStore
    stores = [PgStore(finance_db.owner_dsn), budget.PgLedger(finance_db.owner_dsn), rawledger.PgRawStore(finance_db.owner_dsn),
              person_setting.PgSettingStore(finance_db.owner_dsn), readaudit.PgReadAudit(finance_db.owner_dsn)]
    for _ in range(2):
        for s in stores:
            run(s.ensure_schema())
    with psycopg.connect(finance_db.owner_dsn) as c:
        have = {r[0] for r in c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'finance'")}
    assert {"connection", "account", "transaction", "data_health", "household_share", "call_ledger", "raw_transaction",
            "raw_fingerprint", "read_audit"} <= have


def test_a_superuser_role_is_refused_by_the_store(finance_db):
    from finance_agent.native.store import PgStore, StoreError
    run(PgStore(finance_db.owner_dsn).ensure_schema())
    with pytest.raises(StoreError, match="superuser"):
        run(PgStore(finance_db.admin_dsn).accounts("carol"))


def test_store_roundtrip_dedupe_and_isolation(finance_db):
    M = _models()
    from finance_agent.native.store import PgStore
    st = PgStore(finance_db.owner_dsn)
    run(st.ensure_schema())

    async def go():
        for p in ("carol", "dave"):
            await st.save_connection(M.Connection(id=f"sess-{p}", provider="fake", institution_id="XX:Bank", institution_name="Example Bank",
                                                  person=p, consent_expires_at=NOW + timedelta(days=30)))
            await st.save_account(M.StoredAccount(id=f"{p}-main", person=p, name=f"{p} current", titolari=(p,), connection_id=f"sess-{p}",
                                                  source_uid=f"uid-{p}", balance=100.0, balance_at=TODAY))
        rows = lambda uid: [M.FeedTransaction(account_uid=uid, booked_at=TODAY, amount=-5.0, description="COFFEE"),
                            M.FeedTransaction(account_uid=uid, booked_at=TODAY, amount=-5.0, description="COFFEE"),     # two identical: both stay
                            M.FeedTransaction(account_uid=uid, booked_at=TODAY, amount=900.0, description="SALARY")]
        first = await st.add_transactions("carol-main", "fake", M.with_fingerprints("carol-main", rows("uid-carol")))
        again = await st.add_transactions("carol-main", "fake", M.with_fingerprints("carol-main", rows("uid-carol")))
        await st.add_transactions("dave-main", "fake", M.with_fingerprints("dave-main", rows("uid-dave")))
        return (first, again, await st.accounts("carol"), await st.accounts("dave"), await st.connections("dave"),
                await st.transactions(["carol-main"], TODAY, TODAY), await st.transactions(["dave-main"], TODAY, TODAY),
                await st.health(["carol-main"]))
    first, again, carol, dave, dave_conn, tc, td, health = run(go())
    assert first == (3, 0) and again == (0, 3)
    assert [a.id for a in carol] == ["carol-main"] and [a.id for a in dave] == ["dave-main"]
    assert [c.person for c in dave_conn] == ["dave"]
    assert len(tc) == 3 and len(td) == 3 and health == []


def test_raw_ledger_dedupe_isolation_and_append_only(finance_db, tmp_path):
    import psycopg
    from finance_agent.native import dedup, rawcrypto
    from finance_agent.native.rawledger import BatchSpec, PgRawStore, RawInput, RawSink
    key = tmp_path / "raw.key"
    rawcrypto.genkey(str(key))
    store = PgRawStore(finance_db.owner_dsn)
    run(store.ensure_schema())
    sink = RawSink(store, master=lambda: rawcrypto.load_master({rawcrypto.KEY_FILE_ENV: str(key)}))
    payload = {"remittance": "ZZ-RAW-MARKER", "amount": "-3.50"}

    def inp():
        return RawInput(dedup.Row("ar1_x", TODAY, -3.5, "EUR", "Coffee House", provider="enable_banking", txn_id="t1"), payload=payload)
    first = run(sink.append("carol", BatchSpec("enable_banking"), [inp()]))
    again = run(sink.append("carol", BatchSpec("enable_banking"), [inp()]))
    other = run(sink.append("dave", BatchSpec("enable_banking"), [inp()]))
    assert first.counts["new"] == 1 and again.counts["new"] == 0 and again.counts["present"] == 1
    assert other.counts["new"] == 1                                   # the same row for another person is another record
    assert run(sink.read_payloads("carol", 1))[0]["payload"] == payload
    assert run(sink.read_payloads("dave", 1)) == []                   # record 1 is carol's
    with psycopg.connect(finance_db.owner_dsn) as c:
        stored = c.execute("SELECT count(*) FROM finance.raw_transaction").fetchone()[0]
        assert stored == 2
        blob = b"".join(bytes(r[0]) for r in c.execute("SELECT payload FROM finance.raw_source WHERE payload IS NOT NULL"))
        assert b"ZZ-RAW-MARKER" not in blob                           # encrypted at rest
        for sql in ("UPDATE finance.raw_transaction SET description = 'x'", "DELETE FROM finance.raw_transaction",
                    "TRUNCATE finance.raw_transaction"):
            with pytest.raises(psycopg.Error):
                c.execute(sql)
            c.rollback()


def test_call_ledger_reservation_is_atomic_and_capped(finance_db):
    from finance_agent.native.budget import PgLedger
    led = PgLedger(finance_db.owner_dsn)
    run(led.ensure_schema())

    async def go():
        got = [await led.reserve("c1", "u1", TODAY, "transactions", 2, NOW) for _ in range(3)]
        return got, await led.used("c1", "u1", TODAY), await led.used("c2", "u1", TODAY)
    got, used, other = run(go())
    assert got == [True, True, False] and used == 2 and other == 0


def test_read_audit_is_own_rows_only_ordered_and_purged(finance_db):
    from finance_agent.readaudit import PgReadAudit, ReadRecord
    a = PgReadAudit(finance_db.owner_dsn)

    async def go():
        for i, p in enumerate(("carol", "dave", "carol", "carol")):
            await a.add(ReadRecord(p, f"/r{i}", params=["dal"], status=200, rows_bucket="1-9", at=NOW - timedelta(days=i * 200)))
        mine = await a.list("carol", 10, None)
        page = await a.list("carol", 1, None)
        older = await a.list("carol", 10, page[0]["id"])
        purged = await a.purge(NOW - timedelta(days=365))
        return mine, page, older, purged, await a.list("carol", 10, None), await a.list("dave", 10, None)
    mine, page, older, purged, left, dave = run(go())
    assert [r["route"] for r in mine] == ["/r3", "/r2", "/r0"] and all("dave" not in json.dumps(r, default=str) for r in mine)
    assert page[0]["route"] == "/r3" and [r["route"] for r in older] == ["/r2", "/r0"]
    assert purged == 2 and [r["route"] for r in left] == ["/r0"]       # r2 (400 days) and r3 (600 days) are gone
    assert [r["route"] for r in dave] == ["/r1"]                       # dave's only row (200 days) is kept, and carol never sees it


def test_sync_status_store_and_lock_on_postgres(finance_db):
    syncjob = pytest.importorskip("finance_agent.native.syncjob", reason="the scheduled sync is not in this tree")
    s = syncjob.PgSyncStatus(finance_db.owner_dsn)

    async def go():
        await s.ensure_schema()
        await s.ensure_schema()
        row = dict(connection_id="c1", person="carol", provider="fake", last_run_at=NOW, last_success_at=None, last_result="provider_error",
                   last_error_class="provider_error", failure_streak=2, next_run_at=NOW + timedelta(hours=12))
        await s.put(row)
        await s.put({**row, "failure_streak": 3})
        await s.alarm_mark("c1", "consent", "7:2026-10-19", NOW)
        await s.alarm_mark("c1", "consent", "7:2026-10-19", NOW)          # twice: one row
        await s.pass_end(NOW, 1, 1, 1)
        async with s.lock() as a:
            async with syncjob.PgSyncStatus(finance_db.owner_dsn).lock() as b:
                held = (a, b)
        async with s.lock() as again:
            pass
        return (await s.get("c1"), await s.rows("dave"), await s.alarm_sent("c1", "consent", "7:2026-10-19"),
                await s.alarm_sent("c1", "consent", "3:2026-10-19"), (await s.last_pass())["failed"], held, again)
    row, dave, sent, other, failed, held, again = run(go())
    assert row["failure_streak"] == 3 and dave == [] and sent and not other and failed == 1 and held == (True, False) and again


@pytest.fixture
def served(finance_db, monkeypatch):
    """The real finance service over the real store: two people in one household, unsigned identity (the signed one is tested in
    brain-assist/tests/test_finance_e2e.py)."""
    from fastapi.testclient import TestClient
    from finance_agent import app as appmod
    from finance_agent import identity, scopes
    from finance_agent.native.store import PgStore
    M = _models()
    st = PgStore(finance_db.owner_dsn)
    run(st.ensure_schema())
    for k, v in (("FINANCE_ALLOW_UNSIGNED_IDENTITY", "1"), ("FINANCE_VIEW_ENABLED", "1"), ("FINANCE_NATIVE_ENABLED", "1"),
                 ("FINANCE_NATIVE_USERS", "carol,dave"), ("FINANCE_TODAY", TODAY.isoformat()), ("FINANCE_READ_AUDIT", "0"),
                 ("FINANCE_SCOPES", json.dumps({"households": {"home": ["carol", "dave"]}}))):
        monkeypatch.setenv(k, v)
    for k in ("FINANCE_API_KEY", "FINANCE_API_KEY_FILE", "FINANCE_BROKER_JWKS", "FINANCE_SCOPES_FILE", "WEALTHFOLIO_URL"):
        monkeypatch.delenv(k, raising=False)
    identity.reset()
    appmod.reset_caches()

    async def seed():
        for p, bal in (("carol", 2000.0), ("dave", 1500.0)):
            await st.save_account(M.StoredAccount(id=f"{p}-main", person=p, name=f"{p.title()} private current", titolari=(p,), balance=bal,
                                                  balance_at=TODAY, manual=True))
        await st.add_transactions("dave-main", "import:csv", M.with_fingerprints("dave-main", [
            M.FeedTransaction(account_uid="dave-main", booked_at=date(2026, 10, 3), amount=-61.0, description="SECRET HOBBY SHOP")]))
    run(seed())
    appmod.app.state.native_store = st
    with TestClient(appmod.app) as c:
        yield c
    appmod.app.state.native_store = None
    scopes.bind({})


H = lambda u: {"X-Brain-User": u, "X-Brain-Connectors": ""}  # noqa: E731
P = "/app/view/v1"


def test_routes_over_the_real_store_isolate_two_people(served):
    c = served
    carol = c.get(P + "/accounts", headers=H("carol"))
    dave = c.get(P + "/accounts", headers=H("dave"))
    assert carol.status_code == dave.status_code == 200
    assert "Carol" in carol.text and "Dave" not in carol.text and "Dave" in dave.text and "Carol" not in dave.text
    assert c.get(P + "/accounts/dave-main/bank", headers=H("carol")).status_code in (403, 404)
    for path in ("/cashflow?dal=2026-10-01&al=2026-10-31", "/accounts/carol-main/bank", "/overview"):
        assert "HOBBY" not in c.get(P + path, headers=H("carol")).text.upper(), path
    assert "HOBBY" in c.get(P + "/accounts/dave-main/bank", headers=H("dave")).text.upper()


def test_household_over_the_real_store_never_shows_a_non_sharing_member_as_zero(served):
    c = served
    seen = c.get(P + "/household", headers=H("carol")).json()
    assert all(m["shared"] is False and m["total"] is None for m in seen["members"])
    assert c.put(P + "/household/consent", headers=H("dave"), json={"include": True}).status_code == 200
    seen = c.get(P + "/household", headers=H("carol")).json()
    dave = next(m for m in seen["members"] if m["person"] == "dave")
    carol = next(m for m in seen["members"] if m["person"] == "carol")
    assert dave["shared"] is True and dave["total"] == 1500 and carol["shared"] is False and carol["total"] is None
    assert "HOBBY" not in json.dumps(seen).upper() and "PRIVATE CURRENT" not in json.dumps(seen).upper()
    assert c.put(P + "/household/consent", headers=H("dave"), json={"include": False}).status_code == 200
    gone = next(m for m in c.get(P + "/household", headers=H("carol")).json()["members"] if m["person"] == "dave")
    assert gone["shared"] is False and gone["total"] is None          # switching off deletes the figures: not a zero


def _shape(dsn: str):
    """Every column and constraint of the `finance` schema, as plain data."""
    import psycopg
    with psycopg.connect(dsn) as c:
        cols = sorted(c.execute("SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_schema = 'finance'").fetchall())
        cons = sorted(c.execute("SELECT conrelid::regclass::text, conname, contype FROM pg_constraint WHERE connamespace = 'finance'::regnamespace").fetchall())
    return cols, cons


def test_the_plan_schema_applies_twice_and_its_rollbacks_return_to_the_same_shape(finance_db, monkeypatch):
    """`FINANCE_PLAN_ENABLED` makes `ensure_schema` apply every plan file (b1-b4, cf0-cf5). Nothing else ever ran them on a real
    Postgres: twice must be a no-op, and the rollbacks (newest first) followed by a new apply must come back to the same shape."""
    from pathlib import Path

    import psycopg
    from finance_agent.native import store as nstore
    from finance_agent.native.store import PgStore
    for k in ("FINANCE_VIEW_ENABLED", "FINANCE_NATIVE_ENABLED", "FINANCE_PLAN_ENABLED"):
        monkeypatch.setenv(k, "1")
    files = nstore.plan_schema_files()
    assert len(files) >= 10, files
    run(PgStore(finance_db.owner_dsn).ensure_schema())
    first = _shape(finance_db.owner_dsn)
    run(PgStore(finance_db.owner_dsn).ensure_schema())
    assert _shape(finance_db.owner_dsn) == first
    tables = {r[0] for r in first[0]}
    assert {"debt_terms", "goal"} <= tables or {"debt_terms"} <= tables            # the newest slice (cf5) is really there
    base = Path(nstore.__file__).parent
    with psycopg.connect(finance_db.owner_dsn) as c:
        for f in reversed(files):
            back = base / f.name.replace(".sql", "_rollback.sql")
            if back.exists():
                c.execute(back.read_text())
                c.execute(back.read_text())                                         # a rollback is idempotent too
    assert _shape(finance_db.owner_dsn) != first                                    # the rollbacks did something
    run(PgStore(finance_db.owner_dsn).ensure_schema())
    run(PgStore(finance_db.owner_dsn).ensure_schema())
    assert _shape(finance_db.owner_dsn) == first
