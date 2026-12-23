# SPDX-License-Identifier: MPL-2.0
"""SPEC §925 phase R2: the schema of the raw ledger.

CI has no Postgres for this suite (rule: no live service in a unit test), so two layers:
* STATIC, always run: the SQL text is idempotent, the rollback drops exactly what the schema creates, the triggers cover
  every append-only table, and nothing of the existing `finance` schema is touched.
* LIVE, run only when FINANCE_RAW_PG_TEST_DSN names a THROW-AWAY database (the same pattern as
  scripts/db-migration-rehearsal.sh: docker run --rm postgres, then set the variable): applies the schema twice, then
  the append-only triggers, the purge switch, concurrency, the rollback and a re-apply, for real."""
import asyncio
import os
import re
import threading
from datetime import date
from pathlib import Path

import pytest

from finance_agent.native import dedup, rawcrypto
from finance_agent.native.rawledger import BatchSpec, Decision, PgRawStore, RawInput, RawSink, SCHEMA_RAW_FILE, ROLLBACK_RAW_FILE

UP = SCHEMA_RAW_FILE.read_text(encoding="utf-8")
DOWN = ROLLBACK_RAW_FILE.read_text(encoding="utf-8")
NATIVE = Path(SCHEMA_RAW_FILE).with_name("schema.sql").read_text(encoding="utf-8")
TABLES = {"raw_key", "raw_batch", "raw_transaction", "raw_source", "raw_fingerprint", "raw_match_decision", "account_ref_map"}
APPEND_ONLY = {"raw_key", "raw_transaction", "raw_source", "raw_fingerprint", "raw_match_decision"}


def code(sql):
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


def test_schema_is_idempotent_and_creates_exactly_the_documented_tables():
    c = code(UP)
    assert set(re.findall(r"CREATE TABLE IF NOT EXISTS finance\.(\w+)", c)) - {"schema_version"} == TABLES
    assert "CREATE TABLE finance" not in c and c.count("CREATE TABLE") == c.count("CREATE TABLE IF NOT EXISTS")
    assert c.count("CREATE INDEX") == c.count("CREATE INDEX IF NOT EXISTS")
    assert c.count("CREATE VIEW") == 0 and c.count("CREATE OR REPLACE VIEW") == 1
    assert "ON CONFLICT DO NOTHING" in c                                              # the schema_version row
    assert not re.search(r"\bALTER TABLE\b|\bDROP TABLE\b|\bDELETE FROM\b|\bUPDATE finance\.", c)   # never touches what exists


def test_the_existing_native_schema_is_not_modified_by_the_raw_one():
    assert "raw_" not in NATIVE.replace("raw_transactions", "")                       # §904's schema.sql knows nothing of it
    assert "finance.transaction" not in code(UP)


def test_the_rollback_drops_everything_the_schema_creates_and_nothing_else():
    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS finance\.(\w+)", code(UP))) - {"schema_version"}
    dropped = set(re.findall(r"DROP TABLE IF EXISTS finance\.(\w+)", code(DOWN)))
    assert created == dropped
    assert "DROP VIEW IF EXISTS finance.raw_record_state" in DOWN and "DROP FUNCTION IF EXISTS finance.raw_guard()" in DOWN
    assert "DELETE FROM finance.schema_version WHERE version = 2" in DOWN and "DROP TABLE IF EXISTS finance.schema_version" not in DOWN
    assert dropped.isdisjoint({"transaction", "account", "connection", "data_health", "audit"})
    assert "finance.raw_transactions" not in UP + DOWN                                # never the operator's feed table


def test_every_append_only_table_has_row_and_truncate_triggers_and_the_batch_is_bookkeeping():
    c = code(UP)
    m = re.search(r"ARRAY\[([^\]]+)\]", c)
    assert set(re.findall(r"'(\w+)'", m.group(1))) == APPEND_ONLY
    assert "BEFORE UPDATE OR DELETE" in c and "FOR EACH ROW" in c and "BEFORE TRUNCATE" in c and "FOR EACH STATEMENT" in c
    assert "raw_batch" not in m.group(1)                                              # counts and state are updated by design
    assert "finance.raw_purge" in c and "payload IS NULL" in c


def test_the_unique_keys_of_the_contract_are_in_the_schema():
    c = re.sub(r"\s+", " ", code(UP))
    assert "UNIQUE (person, account_ref, fp, occurrence)" in c
    assert "UNIQUE (person, provider, account_ref, provider_txn_id, status, payload_sha256)" in c
    assert "payload bytea" in c and "payload_sha256 text NOT NULL" in c


# -- live ---------------------------------------------------------------------------------------------------------

DSN = os.environ.get("FINANCE_RAW_PG_TEST_DSN", "")
live = pytest.mark.skipif(not DSN, reason="FINANCE_RAW_PG_TEST_DSN (a throw-away Postgres) is not set")
D1 = date(2026, 10, 12)


def run(c):
    return asyncio.run(c)


async def sql(q, params=None, fetch=False):
    import psycopg
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        async with c.cursor() as cur:
            await cur.execute(q, params)
            return await cur.fetchall() if fetch else None


async def fails(q, params=None):
    try:
        await sql(q, params)
    except Exception as e:  # noqa: BLE001
        return str(e)
    return ""


@pytest.fixture
def pg(tmp_path):
    run(sql(DOWN))
    store = PgRawStore(DSN)
    run(store.ensure_schema())
    key = tmp_path / "k"
    rawcrypto.genkey(str(key))
    env = {rawcrypto.KEY_FILE_ENV: str(key)}
    return RawSink(store, master=lambda: rawcrypto.load_master(env)), store


def row(txn="t1", desc="Coffee House", amount=-3.5, payload=None, ref="ar1_x", status="booked"):
    return RawInput(dedup.Row(ref, D1, amount, "EUR", desc, provider="enable_banking", txn_id=txn, status=status), payload=payload)


@live
def test_live_schema_applies_twice_and_the_rollback_then_a_reapply_work(pg):
    sink, store = pg
    run(store.ensure_schema())                                                        # twice: no error, no change
    run(sink.append("alice", BatchSpec("enable_banking"), [row(payload={"a": 1})]))
    run(sql(DOWN))
    assert run(sql("SELECT count(*) FROM pg_tables WHERE schemaname='finance' AND tablename LIKE 'raw_%'", fetch=True))[0][0] == 0
    assert run(sql("SELECT count(*) FROM finance.schema_version WHERE version = 2", fetch=True))[0][0] == 0
    run(store.ensure_schema())
    run(store.ensure_schema())


@live
def test_live_append_is_idempotent_and_the_payload_is_encrypted_and_readable_only_with_the_key(pg):
    sink, _ = pg
    payload = {"creditor": "ZZ-MARKER-COUNTERPARTY", "id": "t1"}
    a = run(sink.append("alice", BatchSpec("enable_banking"), [row(payload=payload), row("t2", "Grocer", -9.0)]))
    b = run(sink.append("alice", BatchSpec("enable_banking"), [row(payload=payload), row("t2", "Grocer", -9.0)]))
    assert a.counts["new"] == 2 and b.counts["new"] == 0 and b.counts["present"] == 2 and b.stats["sightings_added"] == 0
    blob = run(sql("SELECT payload FROM finance.raw_source WHERE provider_txn_id = 't1'", fetch=True))[0][0]
    assert b"ZZ-MARKER" not in bytes(blob)
    rid = run(sql("SELECT id FROM finance.raw_transaction WHERE description = 'Coffee House'", fetch=True))[0][0]
    assert run(sink.read_payloads("alice", rid))[0]["payload"] == payload
    assert run(sink.read_payloads("bob", rid)) == []                                  # another person's ledger is empty
    assert run(sql("SELECT count(*), sum(inserted), sum(matched) FROM finance.raw_batch", fetch=True))[0] == (2, 2, 2)
    assert run(sql("SELECT state FROM finance.raw_record_state WHERE raw_id = %s", (rid,), fetch=True))[0][0] == "booked"


@live
def test_live_pending_then_booked_with_a_new_id_is_one_record_in_the_database(pg):
    sink, _ = pg
    run(sink.append("alice", BatchSpec("enable_banking"), [row("p1", "HOTEL pre-authorisation", -120.0, status="pending")]))
    r = RawInput(dedup.Row("ar1_x", D1, -120.0, "EUR", "HOTEL", provider="enable_banking", txn_id="b1", pending_link="p1"))
    run(sink.append("alice", BatchSpec("enable_banking"), [r]))
    assert run(sql("SELECT count(*) FROM finance.raw_transaction", fetch=True))[0][0] == 1
    assert run(sql("SELECT state, sightings FROM finance.raw_record_state", fetch=True))[0] == ("booked", 2)


@live
def test_live_the_database_refuses_update_delete_and_truncate_and_the_purge_switch_is_narrow(pg):
    sink, _ = pg
    run(sink.append("alice", BatchSpec("enable_banking"), [row(payload={"a": 1})]))
    run(sql("INSERT INTO finance.raw_match_decision (person, account_ref, incoming_key, raw_id, decision, decided_by) "
            "SELECT person, account_ref, 'k', id, 'same', 'alice' FROM finance.raw_transaction"))
    run(sql("INSERT INTO finance.raw_fingerprint (raw_id, fp_version, fp) SELECT id, 2, 'f' FROM finance.raw_transaction"))
    for q in ("UPDATE finance.raw_transaction SET description = 'x'", "DELETE FROM finance.raw_transaction",
              "TRUNCATE finance.raw_transaction CASCADE", "UPDATE finance.raw_source SET provider = 'x'", "DELETE FROM finance.raw_source",
              "UPDATE finance.raw_source SET payload = NULL", "TRUNCATE finance.raw_source CASCADE", "DELETE FROM finance.raw_key",
              "UPDATE finance.raw_key SET key_id = 'x'", "TRUNCATE finance.raw_fingerprint", "DELETE FROM finance.raw_match_decision"):
        assert "append-only" in run(fails(q)), q

    async def tx(*stmts):
        import psycopg
        async with await psycopg.AsyncConnection.connect(DSN) as c:
            out = []
            async with c.cursor() as cur:
                for s in stmts:
                    try:
                        await cur.execute(s)
                        out.append("ok")
                    except Exception as e:  # noqa: BLE001
                        out.append(str(e)[:40])
                        await c.rollback()
                        break
            await c.rollback()
            return out
    # the switch, SET LOCAL, allows the payload purge and ONLY that
    assert run(tx("SET LOCAL finance.raw_purge = 'on'", "UPDATE finance.raw_source SET payload = NULL")) == ["ok", "ok"]
    assert "append-only" in run(tx("SET LOCAL finance.raw_purge = 'on'", "UPDATE finance.raw_source SET payload = NULL, provider = 'x'"))[1]
    assert "append-only" in run(tx("SET LOCAL finance.raw_purge = 'on'", "UPDATE finance.raw_transaction SET description = 'x'"))[1]
    assert run(tx("SET LOCAL finance.raw_purge = 'on'", "DELETE FROM finance.raw_match_decision", "DELETE FROM finance.raw_fingerprint",
                  "DELETE FROM finance.raw_source", "DELETE FROM finance.raw_transaction")) == ["ok"] * 5
    # and it ends with the transaction: the next one is guarded again
    assert "append-only" in run(tx("SELECT 1", "DELETE FROM finance.raw_source"))[1]
    assert run(sql("SELECT payload IS NOT NULL FROM finance.raw_source", fetch=True)) == [(True,)]      # nothing above was kept
    # the batch table is bookkeeping: updated by design
    assert run(fails("UPDATE finance.raw_batch SET error_class = ''")) == ""


@live
def test_live_two_jobs_at_once_never_duplicate(pg):
    sink, _ = pg
    errs = []

    def job():
        try:
            asyncio.run(sink.append("alice", BatchSpec("enable_banking"), [row(f"t{i}", f"Shop {i}", -1.0 - i) for i in range(6)]))
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    th = [threading.Thread(target=job) for _ in range(4)]
    [t.start() for t in th]
    [t.join() for t in th]
    assert not errs
    assert run(sql("SELECT count(*) FROM finance.raw_transaction", fetch=True))[0][0] == 6
    assert run(sql("SELECT count(*) FROM finance.raw_source", fetch=True))[0][0] == 6


@live
def test_live_a_failed_write_rolls_the_whole_batch_back(pg):
    sink, store = pg
    run(sink.append("alice", BatchSpec("enable_banking"), [row("t1")]))
    bad = RawInput(dedup.Row("ar1_x", D1, -2.0, "EUR", "B", provider="enable_banking", txn_id="t2"), source_meta={"x": object()})
    with pytest.raises(Exception):
        run(sink.append("alice", BatchSpec("enable_banking"), [row("t3", "C", -5.0), bad]))
    assert run(sql("SELECT count(*) FROM finance.raw_transaction", fetch=True))[0][0] == 1
    assert run(sql("SELECT count(*) FROM finance.raw_batch", fetch=True))[0][0] == 1


@live
def test_live_feed_window_follows_the_feed_not_a_file_and_widens_for_pending(pg):
    sink, _ = pg
    today = date(2026, 10, 20)
    assert run(sink.feed_window("alice", "ar1_x", "enable_banking", today)) == date(2026, 7, 22)          # first pass: 90 days
    run(sink.append("alice", BatchSpec("enable_banking"), [row("t1")]))                                  # booked 2026-10-12
    assert run(sink.feed_window("alice", "ar1_x", "enable_banking", today)) == date(2026, 10, 5)           # high water - 7 days
    late = RawInput(dedup.Row("ar1_x", date(2026, 10, 19), -1.0, "EUR", "File row", provider="import:csv"))
    run(sink.append("alice", BatchSpec("import:csv", kind="file"), [late]))
    assert run(sink.feed_window("alice", "ar1_x", "enable_banking", today)) == date(2026, 10, 5)           # a file never moves it
    run(sink.append("alice", BatchSpec("enable_banking"), [row("p1", "Hotel", -50.0, status="pending")]))
    assert run(sink.feed_window("alice", "ar1_x", "enable_banking", today)) == date(2026, 10, 5)
    assert run(sink.feed_window("alice", "ar1_x", "enable_banking", date(2026, 10, 30))) == date(2026, 10, 5)
    assert run(sink.feed_window("alice", "ar1_x", "enable_banking", date(2026, 10, 12))) == date(2026, 9, 28)   # pending: at least 14 days
    assert run(sink.feed_window("bob", "ar1_x", "enable_banking", today)) == date(2026, 7, 22)               # another person: nothing


@live
def test_live_statement_preview_commit_decisions_feed_windows_and_audit(pg):
    """R4 on a real database: the four statements the statement import added (`feed_windows`, `ref_for_uid`, the decision insert,
    the audit row), and that a preview writes nothing. NOT run in CI (no database there); run by hand on a throw-away one."""
    from datetime import timedelta
    sink, _ = pg
    run(sql(NATIVE))                                                                  # `finance.audit` belongs to the native schema
    ref = run(sink.account_ref("alice", "eri-account:acc-1"))
    feed = RawInput(dedup.Row(ref, D1, -20.0, "EUR", "GROCERY MARKET NORD", provider="fake", txn_id="n1", id_stability="session"),
                    payload={"n": 1}, provider_account_uid="uid-1", connection_id="conn-1")
    run(sink.append("alice", BatchSpec("fake", "sync", "conn-1", D1 - timedelta(days=5), D1 + timedelta(days=1)), [feed]))
    assert run(sink.known_account_ref("alice", "uid-1", "conn-1")) == ref and run(sink.known_account_ref("alice", "uid-9", "x")) is None
    file_row = RawInput(dedup.Row(ref, D1 + timedelta(days=1), -20.0, "EUR", "GROCERY MARKET", provider="import:csv", id_stability="none"),
                        payload={"d": 1})
    before = [run(sql(f"SELECT count(*) FROM finance.{t}", fetch=True))[0][0] for t in ("raw_batch", "raw_transaction", "raw_source", "raw_match_decision", "audit")]
    ip = run(sink.preview("alice", [file_row], bind="b"))
    assert (ip.counts["doubtful"], ip.covered) == (1, True)
    assert before == [run(sql(f"SELECT count(*) FROM finance.{t}", fetch=True))[0][0] for t in ("raw_batch", "raw_transaction", "raw_source", "raw_match_decision", "audit")]
    it = ip.plan.doubtful()[0]
    dec = [Decision(it.incoming_key, it.candidates[0], "same")]
    ip2 = run(sink.preview("alice", [file_row], decisions=dec, bind="b"))
    spec = BatchSpec("import:csv", "file", None, D1, D1, "f" * 64)
    res = run(sink.commit("alice", spec, [file_row], expect=ip2.digest, decisions=dec, bind="b", actor="alice"))
    assert (res.decided, res.stats["sightings_added"], res.nothing_to_write) == (1, 1, False)
    assert run(sql("SELECT count(*) FROM finance.raw_match_decision", fetch=True))[0][0] == 1
    assert run(sql("SELECT action FROM finance.audit WHERE scope = 'finance.raw.import'", fetch=True))[0][0].startswith("commit batch=")
    again = run(sink.commit("alice", spec, [file_row], expect=ip2.digest, bind="b", actor="alice"))
    assert again.nothing_to_write is True and run(sql("SELECT count(*) FROM finance.raw_source", fetch=True))[0][0] == 2
