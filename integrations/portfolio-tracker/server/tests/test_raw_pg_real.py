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


# -- the migration of the workflow's table, read through a SELECT-only role, on real Postgres ------------------------------------

LEGACY_DDL = """
CREATE TABLE public.raw_transactions (
  id serial PRIMARY KEY, provider text, enable_banking_acct_id text, wealthfolio_account_id text, transaction_id text,
  date date, amount numeric(14,2), currency text, description text, raw_json jsonb, imported_at timestamptz DEFAULT now());
"""


def _legacy_rows():
    """Invented: two accounts, two sources, signed amounts and unsigned ones with an activity type, twins, a zero trade, a null raw_json."""
    import random
    rng = random.Random(7)
    rows = []
    for i in range(70):
        acc = rng.choice(["w-1", "w-2"])
        day = date(2026, 1, 1) + timedelta(days=rng.randrange(0, 200))
        prov = rng.choice(["enable_banking", "wealthfolio_backfill"])
        amt = rng.choice([12.5, 12.5, 40.0, 99.99, 150.0])
        kind = rng.choice(["", "DEPOSIT", "WITHDRAWAL", "FEE"])
        raw = None if rng.random() < 0.1 else {"activity_type": kind, "i": i, "free": MARK}
        rows.append((prov, f"bank-{acc}" if prov == "enable_banking" else None, acc, f"t{i}" if i % 3 else None, day, amt, "EUR",
                     rng.choice(["bakery", "rent", "fuel", "train"]) + " card", raw))
    rows.append(("wealthfolio_backfill", None, "w-1", "trade-1", date(2026, 2, 3), 0, "EUR", "buy", {"activity_type": "BUY"}))
    rows.append(("enable_banking", "bank-w-1", "w-1", "DUP", date(2026, 3, 3), 7.0, "EUR", "dup one", {"activity_type": ""}))
    rows.append(("enable_banking", "bank-w-1", "w-1", "DUP", date(2026, 3, 9), 8.0, "EUR", "dup two", {"activity_type": ""}))
    return rows


@pytest.fixture(scope="module")
def legacy(pg):
    import json as _json
    c = pg["admin_db"]
    c.execute(LEGACY_DDL)
    rows = _legacy_rows()
    for r in rows:
        c.execute("INSERT INTO public.raw_transactions (provider, enable_banking_acct_id, wealthfolio_account_id, transaction_id, date, amount, "
                  "currency, description, raw_json) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", (*r[:8], _json.dumps(r[8]) if r[8] is not None else None))
    c.execute(f'GRANT SELECT ON public.raw_transactions TO "{pg["reader"]}"')
    return rows


def test_the_source_role_check_refuses_a_role_that_can_write_and_accepts_the_select_only_one(pg, legacy):
    from finance_agent.native.rawdb import SourceError
    from finance_agent.native.rawmigrate import PgMigrationSource
    run(PgMigrationSource(pg["reader_dsn"]).check())
    pg["admin_db"].execute(f'GRANT INSERT ON public.raw_transactions TO "{pg["reader"]}"')
    try:
        with pytest.raises(SourceError):
            run(PgMigrationSource(pg["reader_dsn"]).check())
    finally:
        pg["admin_db"].execute(f'REVOKE INSERT ON public.raw_transactions FROM "{pg["reader"]}"')


def test_migration_and_parity_on_real_postgres_match_the_memory_reference(pg, legacy, tmp_path):
    from finance_agent.native.rawmigrate import AccountSpec, Cursor, MemoryMigrationSource, Plan, parity, run as mig_run
    from finance_agent.native.rawmigrate import PgMigrationSource
    person = "dave"
    plan = Plan(person, (AccountSpec("w-1"), AccountSpec("w-2")))
    sink = sink_of(pg)
    src = PgMigrationSource(pg["reader_dsn"])
    cur = str(tmp_path / "cur.json")
    dry = run(mig_run(sink, src, plan, dry_run=True))
    assert dry.new > 0 and q(pg, "SELECT count(*) FROM finance.raw_transaction WHERE person = %s", (person,))[0][0] == 0
    rep = run(mig_run(sink, src, plan, cursor=Cursor(cur, plan.sha()), dry_run=False))
    assert not rep.halted and rep.non_cash == 1 and rep.id_collisions == 2
    par = run(parity(sink, src, plan))
    assert par.passed, par.as_dict()
    # idempotent: again and again
    n = q(pg, "SELECT count(*) FROM finance.raw_source WHERE person = %s", (person,))[0][0]
    again = run(mig_run(sink, src, plan, dry_run=False))
    assert again.new == 0 and q(pg, "SELECT count(*) FROM finance.raw_source WHERE person = %s", (person,))[0][0] == n
    # the SQL aggregates and the in-process ones are the same function of the same rows
    mem = MemoryMigrationSource([r for r in run(src.all_rows())])
    assert run(src.aggregates()) == run(mem.aggregates())
    # the payload is encrypted at rest and the original is recoverable by the owner
    assert all(MARK.encode() not in bytes(p[0]) for p in q(pg, "SELECT payload FROM finance.raw_source WHERE payload IS NOT NULL"))
    # a source row changed after the migration is caught by parity (the ledger is append-only; the source is not)
    pg["admin_db"].execute("UPDATE public.raw_transactions SET amount = amount + 1 WHERE id = (SELECT min(id) FROM public.raw_transactions WHERE amount <> 0)")
    try:
        assert not run(parity(sink, src, plan)).passed
    finally:
        pg["admin_db"].execute("UPDATE public.raw_transactions SET amount = amount - 1 WHERE id = (SELECT min(id) FROM public.raw_transactions WHERE amount <> 0)")
    assert run(parity(sink, src, plan)).passed


KILL_SCRIPT = """
import asyncio, sys, time
from datetime import date
from finance_agent.native import rawcrypto
from finance_agent.native.rawledger import PgRawStore, RawSink
from finance_agent.native.rawmigrate import AccountSpec, Cursor, Plan, PgMigrationSource, run

class Slow(PgMigrationSource):
    async def mig_rows(self, account, dal, until):
        time.sleep(0.5)                       # a window takes a moment: the parent kills the process in between
        return await super().mig_rows(account, dal, until)

async def main(legacy, native, cursor):
    plan = Plan("erin", (AccountSpec("w-1"), AccountSpec("w-2")))
    sink = RawSink(PgRawStore(native))
    await run(sink, Slow(legacy), plan, cursor=Cursor(cursor, plan.sha()), dry_run=False)

asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3]))
"""


def test_a_killed_migration_resumes_to_the_same_ledger_as_an_uninterrupted_one(pg, legacy, tmp_path):
    import json as _json
    import subprocess
    import sys
    import time
    from pathlib import Path
    from finance_agent.native.rawmigrate import AccountSpec, Cursor, Plan, PgMigrationSource, parity, run as mig_run
    sink = sink_of(pg)
    src = PgMigrationSource(pg["reader_dsn"])
    cur = tmp_path / "kill-cursor.json"
    script = tmp_path / "kill_script.py"
    script.write_text(KILL_SCRIPT)
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]), **{rawcrypto.KEY_FILE_ENV: os.environ.get(rawcrypto.KEY_FILE_ENV, "")})
    key = Path(tmp_path / "kk.key")
    rawcrypto.genkey(str(key))
    env[rawcrypto.KEY_FILE_ENV] = str(key)
    # the child needs the SAME master key as the parent's sink to read the person's wrapped key; here the person is new, so a second key is fine
    # as long as the resumed run uses it too: both runs of this test use `key`.
    p = subprocess.Popen([sys.executable, str(script), pg["reader_dsn"], pg["dsn"], str(cur)], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.time() + 60
    while time.time() < deadline and p.poll() is None:
        if cur.exists() and len(_json.loads(cur.read_text())["done"]) >= 2:
            break
        time.sleep(0.1)
    assert p.poll() is None, f"the child ended early: {p.stderr.read().decode()[-600:]}"
    p.kill()                                                    # SIGKILL: no cleanup, possibly mid-transaction
    p.wait()
    done = len(_json.loads(cur.read_text())["done"])
    assert 2 <= done
    assert q(pg, "SELECT count(*) FROM finance.raw_batch WHERE person = 'erin' AND state = 'running'")[0][0] in (0, 1)
    rawcrypto_env = {rawcrypto.KEY_FILE_ENV: str(key)}
    sink2 = RawSink(pg["store"], master=lambda: rawcrypto.load_master(rawcrypto_env))
    plan = Plan("erin", (AccountSpec("w-1"), AccountSpec("w-2")))
    rep = run(mig_run(sink2, src, plan, cursor=Cursor(str(cur), plan.sha()), dry_run=False))
    assert not rep.halted and rep.windows_skipped == done
    assert run(parity(sink2, src, plan)).passed
    # same ledger as an uninterrupted run (another person, same rows): record and sighting counts and sums
    plan2 = Plan("frank", (AccountSpec("w-1"), AccountSpec("w-2")))
    run(mig_run(sink_of(pg), src, plan2, dry_run=False))
    a = q(pg, "SELECT count(*), sum(amount) FROM finance.raw_transaction WHERE person = 'erin'")
    b = q(pg, "SELECT count(*), sum(amount) FROM finance.raw_transaction WHERE person = 'frank'")
    assert a == b and a[0][0] > 0
    assert q(pg, "SELECT count(*) FROM finance.raw_source WHERE person = 'erin'") == q(pg, "SELECT count(*) FROM finance.raw_source WHERE person = 'frank'")
