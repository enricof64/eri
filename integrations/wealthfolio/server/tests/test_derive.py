# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 C8-a: `finance.transaction` is a COPY derived from the raw ledger. Invented data; memory stores (the contract), plus
a live Postgres block that runs only when FINANCE_DERIVE_PG_TEST_DSN names a throw-away database."""
import asyncio
import copy
import os
import re
from datetime import date

import pytest

from native_fixtures import tx

from finance_agent.native import derive as D, dedup, rawcrypto
from finance_agent.native.model import Connection, StoredAccount, with_fingerprints
from finance_agent.native.rawledger import MemoryRawStore, RawInput, RawSink, BatchSpec, STATEMENTS as RAW_STATEMENTS, SQL_BOOKED
from finance_agent.native.store import MemoryStore

REF = "ar-main"
DAY = date(2026, 10, 1)


def run(c):
    return asyncio.run(c)


@pytest.fixture
def world(tmp_path):
    key = tmp_path / "k"
    rawcrypto.genkey(str(key))
    env = {rawcrypto.KEY_FILE_ENV: str(key)}
    raw = MemoryRawStore()
    sink = RawSink(raw, master=lambda: rawcrypto.load_master(env))
    store = MemoryStore()

    async def setup():
        await store.save_connection(Connection("sess-1", "fake", "XX:Bank", "Example Bank", "carol"))
        await store.save_account(StoredAccount(id="acc-main", person="carol", name="Main", titolari=("carol",),
                                               connection_id="sess-1", source_uid="uid-main", institution="Example Bank"))
    run(setup())
    return store, raw, sink, D.MemoryDeriveStore(store)


def put(sink, rows, ref=REF, provider="fake", uid="uid-main", status="booked", conn="sess-1"):
    """rows = [(day, amount, description, txn_id)] appended through the real funnel."""
    ins = [RawInput(dedup.Row(ref, d, a, "EUR", desc, provider=provider, txn_id=t, status=status), payload={"id": t},
                    provider_account_uid=uid, connection_id=conn) for d, a, desc, t in rows]
    return run(sink.append("carol", BatchSpec(provider, "sync", conn, DAY, DAY), ins))


def derive(world, apply=False, **kw):
    store, _raw, sink, ds = world
    return run(D.derive_person(store, ds, sink, "carol", apply=apply, **kw))


def native(world):
    store = world[0]
    return {fp: dict(r) for fp, r in store._tx.get("acc-main", {}).items()}


ROWS = [(date(2026, 10, 1), 3000.0, "SALARY ACME CORP", "t1"), (date(2026, 10, 5), -950.0, "RENT AGENCY", "t2"),
        (date(2026, 10, 9), -82.30, "GROCERY MARKET", "t3")]


def test_preview_writes_nothing_and_apply_copies_the_booked_records_once(world):
    put(world[2], ROWS)
    before = native(world)
    p = derive(world)
    assert (p.applied, p.totals()["insert"], p.totals()["attach"]) == (False, 3, 0) and native(world) == before
    a = derive(world, apply=True)
    assert a.totals()["insert"] == 3 and len(native(world)) == 3
    again = derive(world, apply=True)
    assert again.totals()["insert"] == 0 and again.totals()["already"] == 3 and len(native(world)) == 3
    row = next(iter(native(world).values()))
    assert row["raw_id"] and row["normaliser_version"] == D.NORMALISER_VERSION and row["provider"] == "fake"
    assert row["transaction_id"] == f"raw:{row['raw_id']}"


def test_the_ledger_is_only_read(world):
    put(world[2], ROWS)
    snap = copy.deepcopy((world[1].records, world[1].sources, world[1].batches, world[1].decided))
    derive(world, apply=True)
    derive(world, apply=True)
    assert (world[1].records, world[1].sources, world[1].batches, world[1].decided) == snap


def test_pending_only_records_are_not_derived_until_they_book(world):
    put(world[2], [(date(2026, 10, 2), -5.0, "COFFEE", "p1")], status="pending")
    assert derive(world, apply=True).totals()["raw_booked"] == 0 and native(world) == {}
    put(world[2], [(date(2026, 10, 2), -5.0, "COFFEE", "p1")], status="booked")
    assert derive(world, apply=True).totals()["insert"] == 1 and len(native(world)) == 1


def test_rows_already_in_the_native_store_are_attached_not_duplicated_and_keep_their_category(world):
    store = world[0]
    legacy = with_fingerprints("acc-main", [tx("uid-main", d, a, t) for d, a, t, _ in ROWS]
                               + [tx("uid-main", date(2026, 9, 1), -1.0, "OLD IMPORT ONLY")])
    run(store.add_transactions("acc-main", "fake", legacy))
    for r in store._tx["acc-main"].values():
        r["category"] = "mine"                                  # the person's own correction
    put(world[2], ROWS)
    p = derive(world)
    assert (p.totals()["attach"], p.totals()["insert"], p.totals()["legacy_only"]) == (3, 0, 1)
    derive(world, apply=True)
    rows = native(world)
    assert len(rows) == 4 and sum(1 for r in rows.values() if r.get("raw_id")) == 3
    assert all(r["category"] == "mine" for r in rows.values())            # nothing overwritten
    assert any(r.get("raw_id") is None for r in rows.values())             # the legacy-only row is kept, never deleted
    assert derive(world, apply=True).totals()["insert"] == 0


def test_identical_twins_are_a_multiset_two_attach_the_third_is_new(world):
    store = world[0]
    twin = [tx("uid-main", DAY, -4.0, "CAFE"), tx("uid-main", DAY, -4.0, "CAFE")]
    run(store.add_transactions("acc-main", "fake", with_fingerprints("acc-main", twin)))
    put(world[2], [(DAY, -4.0, "CAFE", f"c{i}") for i in range(3)])
    t = derive(world, apply=True).totals()
    assert (t["attach"], t["insert"]) == (2, 1) and len(native(world)) == 3


def test_a_ref_claimed_by_two_active_accounts_is_not_derived_and_is_reported(world):
    store, _raw, sink, _ = world
    run(store.save_account(StoredAccount(id="acc-new", person="carol", name="Main (relinked)", titolari=("carol",),
                                         connection_id="sess-2", source_uid="uid-new")))
    run(store.save_connection(Connection("sess-2", "fake", "XX:Bank", "Example Bank", "carol")))
    put(sink, ROWS)
    run(sink.map_account("carol", "fake", "uid-new", REF, "test"))            # the same ledger account, a new session
    rep = derive(world, apply=True)
    assert rep.ambiguous_refs == 1 and rep.totals()["insert"] == 0 and native(world) == {}


def test_narrowing_to_one_account_does_not_hide_the_ambiguity(world):
    store, _raw, sink, _ = world
    run(store.save_account(StoredAccount(id="acc-dup", person="carol", name="Same bank account", titolari=("carol",),
                                         connection_id="sess-1", source_uid="uid-main")))
    put(sink, ROWS)
    rep = derive(world, apply=True, account_ids=["acc-main"])
    assert rep.ambiguous_refs == 1 and native(world) == {}


def test_an_account_the_ledger_does_not_know_and_a_ref_nobody_claims_are_counted(world):
    put(world[2], ROWS)
    put(world[2], [(DAY, -1.0, "STRANGER", "z1")], ref="ar-other", uid="uid-other")
    rep = derive(world)
    assert rep.unmapped_refs == 1 and rep.totals()["insert"] == 3


def test_a_statement_import_lands_on_the_account_through_its_own_id(world):
    store, _raw, sink, _ = world
    run(store.save_account(StoredAccount(id="acc-file", person="carol", name="From a file", titolari=("carol",))))
    ref = run(sink.account_ref("carol", "eri-account:acc-file"))
    run(sink.append("carol", BatchSpec("import:csv", "file"), [RawInput(dedup.Row(ref, DAY, -9.0, "EUR", "BOOKSHOP", provider="import:csv"), payload=None)]))
    rep = derive(world, apply=True, account_ids=["acc-file"])
    assert rep.totals()["insert"] == 1 and len(world[0]._tx["acc-file"]) == 1


def test_only_the_owner_derives_into_the_owners_accounts(world):
    store, _raw, sink, ds = world
    put(sink, ROWS)
    rep = run(D.derive_person(store, ds, sink, "mallory", apply=True))
    assert rep.accounts == [] and native(world) == {}


def test_the_report_is_counts_only(world):
    put(world[2], ROWS)
    text = D.render(derive(world))
    assert "GROCERY" not in text and "SALARY" not in text and "3000" not in text and "82" not in text


def test_the_flags_all_three_are_needed():
    on = {"FINANCE_DERIVE_ENABLED": "1", "FINANCE_RAW_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1"}
    assert D.derive_enabled(on) and not D.derive_enabled({}) and not D.derive_enabled({**on, "FINANCE_RAW_ENABLED": "0"})
    assert not D.derive_enabled({"FINANCE_DERIVE_ENABLED": "1"})


# -- static checks of the SQL --------------------------------------------------------------------------------------

def code(sql):
    return "\n".join(l for l in sql.splitlines() if not l.lstrip().startswith("--"))


def test_the_schema_is_additive_idempotent_and_has_a_rollback_that_removes_only_the_link():
    up, down = code(D.SCHEMA_DERIVE_FILE.read_text()), code(D.ROLLBACK_DERIVE_FILE.read_text())
    assert "ADD COLUMN IF NOT EXISTS raw_id bigint" in up and "ADD COLUMN IF NOT EXISTS normaliser_version smallint" in up
    assert "DROP TABLE" not in up and "DROP" not in up and "REFERENCES" not in up
    assert "CREATE UNIQUE INDEX IF NOT EXISTS transaction_raw_id_idx" in up and "WHERE raw_id IS NOT NULL" in up
    assert "DROP COLUMN IF EXISTS raw_id" in down and "DROP TABLE" not in down and "DELETE FROM finance.transaction" not in down


def test_no_statement_of_the_deriver_writes_a_raw_table_and_the_ledger_read_is_registered():
    for q in D.STATEMENTS:
        if re.match(r"\s*(INSERT|UPDATE|DELETE)", q):
            assert "finance.transaction" in q and "finance.raw_" not in q.replace("FROM finance.transaction x", "")
    assert SQL_BOOKED in RAW_STATEMENTS and SQL_BOOKED.lstrip().upper().startswith("SELECT") and "status = 'booked'" in SQL_BOOKED
    assert "category" not in D.SQL_ATTACH and "category" not in D.SQL_INSERT           # a correction is never overwritten


# -- live ----------------------------------------------------------------------------------------------------------

DSN = os.environ.get("FINANCE_DERIVE_PG_TEST_DSN", "")
live = pytest.mark.skipif(not DSN, reason="FINANCE_DERIVE_PG_TEST_DSN (a throw-away Postgres) is not set")


@live
def test_live_attach_insert_idempotence_and_the_category_survives(tmp_path):
    import secrets

    import psycopg
    from finance_agent.native.rawledger import PgRawStore
    from finance_agent.native.store import PgStore
    tag = secrets.token_hex(3)
    person, acc, conn = f"carol{tag}", f"acc-{tag}", f"sess-{tag}"

    def sql(q, p=None, fetch=False):
        with psycopg.connect(DSN, autocommit=True) as c:
            cur = c.execute(q, p)
            return cur.fetchall() if fetch else None
    store, rs, ds = PgStore(DSN), PgRawStore(DSN), D.PgDeriveStore(DSN)
    run(store.ensure_schema()); run(rs.ensure_schema()); run(ds.ensure_schema()); run(ds.ensure_schema())      # twice
    key = tmp_path / "k"
    rawcrypto.genkey(str(key))
    env = {rawcrypto.KEY_FILE_ENV: str(key)}
    sink = RawSink(rs, master=lambda: rawcrypto.load_master(env))
    run(store.save_connection(Connection(conn, "fake", "XX:Bank", "Example Bank", person)))
    run(store.save_account(StoredAccount(id=acc, person=person, name="Main", titolari=(person,), connection_id=conn, source_uid="uid-main")))
    run(store.add_transactions(acc, "fake", with_fingerprints(acc, [tx("uid-main", d, a, t) for d, a, t, _ in ROWS[:2]])))
    sql("UPDATE finance.transaction SET category = 'mine' WHERE account_id = %s", (acc,))
    ins = [RawInput(dedup.Row("ar-" + tag, d, a, "EUR", desc, provider="fake", txn_id=t), payload={"id": t},
                    provider_account_uid="uid-main", connection_id=conn) for d, a, desc, t in ROWS]
    run(sink.append(person, BatchSpec("fake", "sync", conn, DAY, DAY), ins))
    rep = run(D.derive_person(store, ds, sink, person, apply=True))
    assert (rep.totals()["attach"], rep.totals()["insert"]) == (2, 1)
    rep = run(D.derive_person(store, ds, sink, person, apply=True))
    assert (rep.totals()["attach"], rep.totals()["insert"], rep.totals()["already"]) == (0, 0, 3)
    got = sql("SELECT count(*), count(raw_id), count(*) FILTER (WHERE category = 'mine') FROM finance.transaction WHERE account_id = %s", (acc,), fetch=True)[0]
    assert tuple(got) == (3, 3, 2)
    assert sql("SELECT count(*) FROM finance.raw_transaction WHERE person = %s", (person,), fetch=True)[0][0] == 3     # the ledger is untouched
    assert sql("SELECT count(*) FROM finance.raw_source WHERE person = %s", (person,), fetch=True)[0][0] == 3
