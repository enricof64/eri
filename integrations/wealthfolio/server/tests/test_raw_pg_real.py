# SPDX-License-Identifier: MPL-2.0
"""The raw ledger against a REAL PostgreSQL (invented data, a throwaway server, never a production database).

Set `ERI_TEST_FINANCE_PG_ADMIN_DSN` to an admin connection of a SCRATCH server (a disposable container, see
docs/operate/finance-migration-from-workflow.md, "Rehearsal"). The module creates its own database and two non-superuser roles
(the finance owner, a SELECT-only legacy reader), runs the real schemas, and drops everything at the end. Without the variable
every test is skipped, so CI is unaffected. These tests run the SQL the memory store only imitates: the unique keys, the
append-only triggers, the mapping table, the hand-off of the high water, the four statements R4 had never run live.
"""
import asyncio
import os
import secrets
from datetime import date, timedelta
from urllib.parse import urlsplit, urlunsplit

import pytest

ADMIN = os.environ.get("ERI_TEST_FINANCE_PG_ADMIN_DSN", "")
pytestmark = pytest.mark.skipif(not ADMIN, reason="ERI_TEST_FINANCE_PG_ADMIN_DSN (a scratch Postgres) is not set")

psycopg = pytest.importorskip("psycopg")

from finance_agent.native import dedup, rawcrypto                                   # noqa: E402
from finance_agent.native.rawledger import (BatchSpec, Decision, PgRawStore, RawInput, RawSink, STATEMENTS)  # noqa: E402
from finance_agent.native.rawswitch import AccountSwitch, switch_provider           # noqa: E402
from finance_agent.native.store import PgStore                                      # noqa: E402

from raw_switch_support import eb_entry, eb_inputs, pw_entry, pw_inputs             # noqa: E402

PERSON = "carol"
MARK = "ZZ-MARKER-PG-TEXT"


def run(c):
    return asyncio.run(c)


def _dsn(base: str, db: str, user: str = "", pw: str = "") -> str:
    u = urlsplit(base)
    host = u.hostname + (f":{u.port}" if u.port else "")
    auth = f"{user}:{pw}@" if user else (f"{u.username}:{u.password}@" if u.username else "")
    return urlunsplit((u.scheme, auth + host, "/" + db, "", ""))


@pytest.fixture(scope="module")
def pg(tmp_path_factory):
    suffix = secrets.token_hex(4)
    db, owner, reader, pw = f"fin_t_{suffix}", f"eri_fin_{suffix}", f"leg_ro_{suffix}", secrets.token_hex(8)
    admin = psycopg.connect(ADMIN, autocommit=True)
    admin.execute(f'CREATE DATABASE "{db}"')
    admin.execute(f"CREATE ROLE \"{owner}\" LOGIN PASSWORD '{pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
    admin.execute(f"CREATE ROLE \"{reader}\" LOGIN PASSWORD '{pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
    adb = psycopg.connect(_dsn(ADMIN, db), autocommit=True)
    adb.execute(f'GRANT CREATE ON DATABASE "{db}" TO "{owner}"')
    adb.execute(f'CREATE SCHEMA finance AUTHORIZATION "{owner}"')
    key = tmp_path_factory.mktemp("k") / "raw.key"
    rawcrypto.genkey(str(key))
    env = {rawcrypto.KEY_FILE_ENV: str(key)}
    ctx = {"admin_db": adb, "dsn": _dsn(ADMIN, db, owner, pw), "reader_dsn": _dsn(ADMIN, db, reader, pw), "db": db,
           "owner": owner, "reader": reader, "master": lambda: rawcrypto.load_master(env)}
    run(PgStore(ctx["dsn"]).ensure_schema())
    store = PgRawStore(ctx["dsn"])
    run(store.ensure_schema())
    run(store.ensure_schema())                                  # twice: idempotent
    ctx["store"] = store
    yield ctx
    adb.close()
    admin.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    admin.execute(f'DROP ROLE IF EXISTS "{owner}"')
    admin.execute(f'DROP ROLE IF EXISTS "{reader}"')
    admin.close()


def sink_of(pg):
    return RawSink(pg["store"], master=pg["master"])


def q(pg, sql, params=()):
    with psycopg.connect(pg["dsn"]) as c:
        return c.execute(sql, params).fetchall()


def test_the_vetted_statements_are_the_only_ones_and_none_updates_a_ledger_row():
    for s in STATEMENTS:
        head = s.lstrip().split()[0].upper()
        assert head in ("SELECT", "INSERT", "UPDATE", "WITH"), s[:40]
        if head == "UPDATE":
            assert "finance.raw_batch" in s


def test_mapping_hand_off_switch_and_the_append_only_guard_on_real_postgres(pg):
    sink = sink_of(pg)
    ref = run(sink.account_ref(PERSON, "acct-pg-1"))
    other = run(sink.account_ref(PERSON, "acct-pg-2"))
    # the mapping: created, same, conflict (never re-pointed), many provider accounts to one ref
    assert run(sink.map_account(PERSON, "enable_banking", "u-old", ref, "me")) == "created"
    assert run(sink.map_account(PERSON, "enable_banking", "u-old", ref, "me")) == "same"
    assert run(sink.map_account(PERSON, "enable_banking", "u-old", other, "me")) == "conflict"
    assert run(sink.map_account(PERSON, "enable_banking", "u-new", ref, "me")) == "created"
    assert run(sink.mapped_ref(PERSON, "enable_banking", "u-new")) == ref
    # a feed writes (the id tier is not trusted for this adapter), a second provider overlaps it
    eb = [eb_entry(f"E{i}", (date(2026, 11, 2) + timedelta(days=i)).isoformat(), -10.0 - i, f"{MARK} {i}") for i in range(6)]
    pw = [pw_entry(f"P{i}", (date(2026, 11, 2) + timedelta(days=i)).isoformat(), -10.0 - i, f"{MARK} {i}".lower()) for i in range(6)]
    run(sink.append(PERSON, BatchSpec("enable_banking", "sync", None, date(2026, 11, 1), date(2026, 11, 20)), eb_inputs(ref, eb)))
    rep = run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-1", pw_inputs(ref, pw, uid="pw-1"), ref)],
                              since=date(2026, 11, 1), until=date(2026, 11, 20), dry_run=False))
    assert rep.as_dict()["complete"]
    assert q(pg, "SELECT count(*) FROM finance.raw_transaction WHERE person = %s", (PERSON,))[0][0] == 6
    assert q(pg, "SELECT count(*) FROM finance.raw_source WHERE person = %s", (PERSON,))[0][0] == 12
    from finance_agent.native.rawswitch import overlap_report
    ov = run(overlap_report(sink, PERSON, "enable_banking", "powens", date(2026, 11, 1), date(2026, 11, 20)))
    assert [(o["only_a"], o["only_b"], o["both"]) for o in ov] == [(0, 0, 6)]
    # again: nothing changes
    run(switch_provider(sink, PERSON, "powens", [AccountSwitch("pw-1", pw_inputs(ref, pw, uid="pw-1"), ref)],
                        since=date(2026, 11, 1), until=date(2026, 11, 20), dry_run=False))
    assert q(pg, "SELECT count(*) FROM finance.raw_source WHERE person = %s", (PERSON,))[0][0] == 12
    # the four statements R4 had not run live: feed windows, ref for a uid, a decision, the audit row
    assert run(sink.feed_window(PERSON, ref, "enable_banking", date(2026, 12, 20))) == date(2026, 11, 7) - timedelta(days=7)
    assert run(sink.known_account_ref(PERSON, "pw-1", None)) == ref
    ip = run(sink.preview(PERSON, pw_inputs(ref, [pw_entry("PX", "2026-11-02", -10.0, "unrelated words entirely")]), feed_coverage=True))
    assert ip.counts["new"] + ip.counts["doubtful"] == 1
    assert q(pg, "SELECT count(*) FROM finance.audit WHERE scope = 'finance.raw.switch'")[0][0] >= 1
    # no text at rest: the ciphertext does not contain the marker, the neutral description column does (by design, SPEC §925.5)
    assert all(MARK.encode() not in bytes(p[0]) for p in q(pg, "SELECT payload FROM finance.raw_source WHERE payload IS NOT NULL"))
    # the database refuses an UPDATE and a DELETE of the ledger, with the application role itself
    for sql in ("UPDATE finance.raw_transaction SET amount = 0", "DELETE FROM finance.raw_source", "TRUNCATE finance.raw_transaction",
                "UPDATE finance.raw_key SET key_id = 'x'"):
        with pytest.raises(psycopg.Error):
            with psycopg.connect(pg["dsn"]) as c:
                c.execute(sql)


def test_the_migration_hand_off_on_real_postgres(pg):
    sink = sink_of(pg)
    ref = run(sink.account_ref(PERSON, "acct-pg-3"))
    rows = eb_inputs(ref, [eb_entry(f"M{i}", (date(2026, 10, 1) + timedelta(days=i)).isoformat(), -5.0 - i, f"old {i}") for i in range(4)])
    import dataclasses
    mig = [RawInput(row=dataclasses.replace(i.row, provider="migration:legacy_feed", id_stability=dedup.NONE), payload=i.payload) for i in rows]
    run(sink.append(PERSON, BatchSpec("migration:legacy_feed", "migration"), mig))
    assert run(sink.feed_window(PERSON, ref, "enable_banking", date(2026, 12, 20))) == date(2026, 10, 4) - timedelta(days=7)

