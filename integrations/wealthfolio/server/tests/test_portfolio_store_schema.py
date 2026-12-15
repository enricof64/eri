# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P3: the schema text, the vetted statements, the superuser refusal and the Postgres market ledger (fake sync
driver). No database is used: what is proven is the SQL TEXT's shape and the way the store drives it."""
import re
from datetime import date

import pytest
from market_p2 import Net, install
from portfolio_store_support import FakePg, run

from finance_agent.market import registry as R
from finance_agent.market.budget import LedgerUnavailable, MemoryMarketLedger
from finance_agent.native.portfolio import store as PS
from finance_agent.native.portfolio.store import PgMarketLedger, PgPortfolioStore, PortfolioError

UP = PS.SCHEMA_PORTFOLIO_FILE.read_text(encoding="utf-8")
DOWN = PS.ROLLBACK_PORTFOLIO_FILE.read_text(encoding="utf-8")
TABLES = {"instrument", "instrument_alias", "instrument_unresolved", "portfolio_account", "activity", "split_event", "price", "fx_rate",
          "price_coverage", "market_call", "market_call_status", "market_block", "market_setting", "lot", "disposal", "position_day",
          "snapshot_day"}


def code(sql):
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


def test_the_schema_is_idempotent_and_creates_exactly_the_documented_tables():
    c = code(UP)
    assert set(re.findall(r"CREATE TABLE IF NOT EXISTS finance\.(\w+)", c)) - {"schema_version"} == TABLES
    assert c.count("CREATE TABLE") == c.count("CREATE TABLE IF NOT EXISTS") and c.count("CREATE INDEX") == c.count("CREATE INDEX IF NOT EXISTS")
    assert "ON CONFLICT DO NOTHING" in c                                              # the schema_version row
    assert not re.search(r"\bALTER TABLE\b|\bDROP TABLE\b|\bDELETE FROM\b|\bUPDATE finance\.", c)   # never touches what exists


def test_the_rollback_drops_exactly_what_the_schema_creates_and_nothing_of_the_bank_side():
    dropped = set(re.findall(r"finance\.(\w+)", code(DOWN).split("DELETE FROM")[0]))
    assert dropped == TABLES
    for bank in ("account", "transaction", "connection", "call_ledger", "raw_transaction", "account_alias", "goal"):
        assert f"finance.{bank}" not in code(DOWN).replace("finance.schema_version", "")


def test_money_columns_are_numeric_never_float_and_the_alias_key_cannot_hold_nulls():
    c = code(UP)
    assert not re.search(r"\b(real|double precision|float\d*|money)\b", c, re.I)
    assert "numeric(20, 8)" in c and "exchange_mic text NOT NULL DEFAULT ''" in c
    assert "UNIQUE (person, scheme, value, exchange_mic)" in c and "UNIQUE (account_id, fingerprint)" in c
    for tbl in ("instrument", "instrument_alias", "portfolio_account", "activity", "split_event"):
        block = re.search(rf"CREATE TABLE IF NOT EXISTS finance\.{tbl} \((.*?)\n\);", c, re.S).group(1)
        assert re.search(r"\bperson\b", block), tbl                                         # every owned row carries its person


def test_only_vetted_statements_with_named_bound_parameters():
    allst = PS.STATEMENTS + PS.LEDGER_STATEMENTS
    assert len(allst) == len(set(allst))
    for sql in allst:
        assert "finance." in sql or sql.startswith("SELECT r.rolsuper"), sql
        assert not re.search(r"\b(DROP|TRUNCATE|ALTER|GRANT|COPY)\b", sql.upper()), sql
        assert "%s" not in sql and "{" not in sql, sql
        assert "raw_transaction" not in sql
    # a derived table is only ever DELETEd by account: there is no unqualified delete in the store
    for sql in PS.STATEMENTS:
        if sql.startswith("DELETE FROM finance.") and "market_setting" not in sql:
            assert "account_id = %(account_id)s" in sql or "person = %(person)s" in sql, sql


def test_every_read_or_write_of_somebodys_data_filters_on_the_person():
    for name in ("SQL_ACCOUNT", "SQL_INSTRUMENTS", "SQL_FIND_ALIAS", "SQL_ALIASES", "SQL_UNRESOLVED", "SQL_ACTIVITIES", "SQL_ACTIVITY",
                 "SQL_VOID", "SQL_SPLITS", "SQL_MARK_DIRTY", "SQL_CLEAR_DIRTY"):
        assert "person = %(person)s" in getattr(PS, name), name
    assert "person IN ('', %(person)s)" in PS.SQL_PRICES and "person IN ('', %(person)s)" in PS.SQL_FX and "person IN ('', %(person)s)" in PS.SQL_PRICE_BEFORE
    assert "WHERE EXISTS" in PS.SQL_ADD_ACTIVITY and "person = %(person)s" in PS.SQL_ADD_ACTIVITY      # a write checks ownership in SQL too


def test_a_statement_that_is_not_on_the_list_never_runs_and_a_superuser_role_is_refused(monkeypatch):
    pg = FakePg()
    pg.install(monkeypatch)
    st = PgPortfolioStore("dsn")
    with pytest.raises(PortfolioError):
        run(st._batch([("DELETE FROM finance.activity", {})]))
    assert not any("DELETE FROM finance.activity" == s for s, _ in pg.executed)
    pg2 = FakePg()
    pg2.superuser = True
    pg2.install(monkeypatch)
    with pytest.raises(PortfolioError) as e:
        run(PgPortfolioStore("dsn").accounts("carol"))
    assert "superuser" in str(e.value) and pg2.rollbacks == 1


def test_a_database_failure_never_echoes_the_dsn(monkeypatch):
    import sys
    import types
    mod = types.ModuleType("psycopg")

    class AC:
        @staticmethod
        async def connect(dsn, **kw):
            raise RuntimeError("password=hunter2 is wrong")
    mod.AsyncConnection = AC
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = object()
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setitem(sys.modules, "psycopg.rows", rows)
    with pytest.raises(Exception) as e:
        run(PgPortfolioStore("postgresql://u:hunter2@h/db").accounts("carol"))
    assert "hunter2" not in str(e.value)


def test_the_flag_is_off_by_default_and_needs_the_native_flag_too(monkeypatch):
    for n in ("FINANCE_PORTFOLIO_ENABLED", "FINANCE_NATIVE_ENABLED"):
        monkeypatch.delenv(n, raising=False)
    assert PS.portfolio_enabled() is False
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    assert PS.portfolio_enabled() is False
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    assert PS.portfolio_enabled() is True


# ── the Postgres market ledger ───────────────────────────────────────────────

class LedgerDb:
    """Handlers for the ledger statements over plain tables, behind a SYNC cursor like psycopg's."""

    def __init__(self):
        self.n, self.status, self.block, self.executed, self.fail = {}, {}, {}, [], False
        self.commits = self.rollbacks = 0

    def connect(self):
        if self.fail:
            raise ConnectionError("password=hunter2 refused")
        return _SyncConn(self)

    def handle(self, sql, p):
        if sql == PS.SQL_LEDGER_LOCK:
            return [{"pg_advisory_xact_lock": ""}]
        if sql == PS.SQL_LEDGER_RESERVE:
            key = (p["p"], p["day"])
            if self.n.get(key, 0) >= p["cap"]:
                return []
            if p["monthly"] is not None and sum(v for (pr, d), v in self.n.items() if pr == p["p"] and d[:7] == p["day"][:7]) >= p["monthly"]:
                return []
            self.n[key] = self.n.get(key, 0) + 1
            return [{"n": self.n[key]}]
        if sql == PS.SQL_LEDGER_COUNT:
            return [{"n": self.n.get((p["p"], p["day"]), 0)}]
        if sql == PS.SQL_LEDGER_MONTH:
            return [{"n": sum(v for (pr, d), v in self.n.items() if pr == p["p"] and d[:7] == p["day"][:7])}]
        if sql == PS.SQL_LEDGER_ADJUST:
            self.n[(p["p"], p["day"])] = max(0, self.n.get((p["p"], p["day"]), 0) + p["delta"]) if p["delta"] < 0 or (p["p"], p["day"]) in self.n else max(0, p["delta"])
            return []
        if sql == PS.SQL_LEDGER_NOTE:
            k = (p["p"], p["day"], p["status"])
            self.status[k] = self.status.get(k, 0) + 1
            return []
        if sql == PS.SQL_LEDGER_BLOCKED:
            return [{"until": self.block[p["p"]]}] if p["p"] in self.block else []
        if sql == PS.SQL_LEDGER_BLOCK:
            self.block[p["p"]] = p["until"]
            return []
        if sql == PS.SQL_LEDGER_CLEAR:
            self.block.pop(p["p"], None)
            return []
        raise AssertionError(sql[:60])


class _SyncConn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _SyncCur(self.db)

    def commit(self):
        self.db.commits += 1

    def rollback(self):
        self.db.rollbacks += 1

    def close(self):
        pass


class _SyncCur:
    def __init__(self, db):
        self.db, self.rows = db, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.db.executed.append((sql, params))
        self.rows = self.db.handle(sql, params or {})

    def fetchall(self):
        return list(self.rows)


def pg_ledger():
    db = LedgerDb()
    return db, PgMarketLedger("dsn", connect=db.connect)


def test_the_pg_ledger_reserves_atomically_up_to_the_cap_and_refunds():
    db, led = pg_ledger()
    assert [led.reserve("yahoo", "2026-12-15", 2) for _ in range(3)] == [True, True, False]
    assert led.count("yahoo", "2026-12-15") == 2 and led.count("yahoo", "2026-12-16") == 0
    led.adjust("yahoo", "2026-12-15", -1)
    assert led.count("yahoo", "2026-12-15") == 1 and led.reserve("yahoo", "2026-12-15", 2)
    # the lock and the guarded upsert go in ONE transaction: two workers can never both take the last slot
    reserve_txs = [i for i, (s, _) in enumerate(db.executed) if s == PS.SQL_LEDGER_RESERVE]
    assert all(db.executed[i - 1][0] == PS.SQL_LEDGER_LOCK for i in reserve_txs)
    assert led.reserve("yahoo", "2026-12-15", 0) is False


def test_the_pg_ledger_applies_the_monthly_cap_the_block_and_the_status_counts():
    db, led = pg_ledger()
    assert [led.reserve("metalprice", f"2026-12-{d:02d}", 5, 2) for d in (1, 2, 3)] == [True, True, False]
    assert led.month_count("metalprice", "2026-12") == 2 and led.reserve("metalprice", "2027-01-01", 5, 2)
    assert led.blocked_until("yahoo") is None
    led.block("yahoo", 1_800_000_000.0, "breaker")
    assert led.blocked_until("yahoo") == 1_800_000_000.0
    led.clear_block("yahoo")
    led.note("yahoo", "2026-12-15", "ok")
    led.note("yahoo", "2026-12-15", "ok")
    assert db.status[("yahoo", "2026-12-15", "ok")] == 2 and led.blocked_until("yahoo") is None


def test_an_unreadable_ledger_is_ledger_unavailable_and_never_echoes_the_dsn():
    db, led = pg_ledger()
    db.fail = True
    for call in (lambda: led.reserve("yahoo", "2026-12-15", 3), lambda: led.count("yahoo", "2026-12-15"), lambda: led.blocked_until("yahoo"),
                 lambda: led.block("yahoo", 1.0, "x"), lambda: led.note("yahoo", "2026-12-15", "ok")):
        with pytest.raises(LedgerUnavailable) as e:
            call()
        assert "hunter2" not in str(e.value)
    assert LedgerUnavailable is not PortfolioError and not issubclass(PortfolioError, LedgerUnavailable)
    with pytest.raises(LedgerUnavailable):
        PgMarketLedger("")._connect()


def test_a_failing_statement_rolls_back_and_a_foreign_statement_is_refused():
    db, led = pg_ledger()
    with pytest.raises(LedgerUnavailable):
        led._run([("DELETE FROM finance.market_call", {})])
    boom = LedgerDb()
    boom.handle = lambda sql, p: (_ for _ in ()).throw(RuntimeError("row 42 password=hunter2"))
    led2 = PgMarketLedger("dsn", connect=boom.connect)
    with pytest.raises(LedgerUnavailable) as e:
        led2.count("yahoo", "2026-12-15")
    assert boom.rollbacks == 1 and "hunter2" not in str(e.value)


class Fake(R.QuoteProvider):
    def __init__(self, pid="fake"):
        self.id, self.label, self.default_priority = pid, pid, 10
        self.capabilities = R.Capabilities(frozenset({R.EQUITY}))
        self.calls = 0

    async def quote_range(self, listing, start, end):
        from finance_agent.market import core
        self.calls += 1
        core.http().requests_by[self.id] = core.http().requests_by.get(self.id, 0) + 1
        return R.PriceBatch([R.PricePoint(listing.key, date(2026, 12, 10), R.D("5"), "EUR", False, self.id)])


def test_the_registry_runs_on_the_pg_ledger_counts_in_it_and_makes_no_call_when_it_is_unreadable(monkeypatch):
    install(Net())
    monkeypatch.setenv("FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY", "2")
    db, led = pg_ledger()
    prov = Fake()
    reg = R.Registry([prov], ledger=led, resolver=R.SymbolResolver({"mics": {"XETR": {"fake": ".DE"}}}))
    lst = R.Listing(key="L", symbol="ZZAA", kind=R.EQUITY, mic="XETR")
    outs = [run(reg.range(lst, date(2026, 12, 1), date(2026, 12, 15))) for _ in range(3)]
    assert [o.status for o in outs] == ["ok", "ok", "missing"] and prov.calls == 2
    assert outs[2].attempts[0].outcome == "cap_reached"
    db.fail = True
    down = run(reg.range(lst, date(2026, 12, 1), date(2026, 12, 15)))
    assert down.status == "ledger_unavailable" and prov.calls == 2          # fail closed: not even a try


def test_the_memory_ledger_and_the_pg_ledger_agree_on_the_protocol():
    for name in ("reserve", "adjust", "count", "month_count", "note", "blocked_until", "block", "clear_block"):
        assert callable(getattr(PgMarketLedger, name)) and callable(getattr(MemoryMarketLedger, name))
