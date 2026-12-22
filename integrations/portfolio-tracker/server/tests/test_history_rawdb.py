# SPDX-License-Identifier: MPL-2.0
"""SPEC §934: the read-only connector for the host workflow's table, without a database (fake psycopg)."""
import asyncio
import re
import sys
import types
from datetime import date

import pytest

from finance_agent.native import rawdb
from finance_agent.native.boundary import Boundary, BoundaryError
from finance_agent.native.rawdb import PgLegacySource, SourceError, check_columns, same_database

GOOD_COLUMNS = [{"column_name": c, "data_type": next(iter(t))} for c, t in rawdb.REQUIRED_COLUMNS.items()]
GOOD_COLUMNS = [dict(c, data_type={"date": "date", "amount": "numeric", "raw_json": "jsonb"}.get(c["column_name"], "text"))
                for c in GOOD_COLUMNS] + [{"column_name": "imported_at", "data_type": "timestamp with time zone"}]


class FakeCursor:
    def __init__(self, conn):
        self.conn, self._rows = conn, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if sql == rawdb.SQL_ROLE_CHECK:
            self._rows = [self.conn.role]
        elif sql == rawdb.SQL_COLUMNS:
            self._rows = self.conn.columns
        elif sql == rawdb.SQL_ROWS:
            self._rows = self.conn.data
        else:
            self._rows = []

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, role=None, columns=None, data=None):
        self.role = role or {"rolsuper": False, "can_write": False}
        self.columns = GOOD_COLUMNS if columns is None else columns
        self.data = data or []
        self.executed, self.read_only, self.closed = [], None, False

    async def set_read_only(self, v):
        self.read_only = v

    def cursor(self):
        return FakeCursor(self)

    async def close(self):
        self.closed = True


def install(monkeypatch, conn, seen=None):
    seen = {} if seen is None else seen
    mod = types.ModuleType("psycopg")

    class AsyncConnection:
        @staticmethod
        async def connect(dsn, **kw):
            seen.update(kw, dsn=dsn)
            return conn
    mod.AsyncConnection = AsyncConnection
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = object()
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setitem(sys.modules, "psycopg.rows", rows)
    return seen


def test_statements_are_read_only_selects_with_bound_parameters():
    for sql in rawdb.STATEMENTS:
        assert sql.lstrip().upper().startswith("SELECT"), sql
        code = re.sub(r"'[^']*'", "''", sql)            # privilege names inside string literals aside
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|CREATE|GRANT|COPY)\b", code.upper()), sql
    assert "default_transaction_read_only=on" in rawdb.CONN_OPTIONS
    # only the needed columns, and from raw_json only three scalar keys extracted in SQL (the document never leaves)
    assert "SELECT *" not in rawdb.SQL_ROWS.upper() and "raw_json," not in rawdb.SQL_ROWS
    assert rawdb.SQL_ROWS.count("raw_json->>") == 3


def test_session_is_read_only_checked_once_and_windowed(monkeypatch):
    conn = FakeConn(data=[{"provider": "p", "src_uid": "u", "account": "L-1", "transaction_id": "t", "date": date(2026, 1, 5),
                           "amount": "-1.20", "currency": "EUR", "description": "d", "kind": "", "entry_ref": "", "has_raw": True}])
    seen = install(monkeypatch, conn)
    src = PgLegacySource("postgresql://ro@db/x")
    out = asyncio.run(src.rows(["L-1"], date(2026, 1, 1), date(2026, 3, 15)))
    assert seen["options"] == rawdb.CONN_OPTIONS and conn.read_only is True and conn.closed
    kinds = [s for s, _ in conn.executed]
    assert kinds[:2] == [rawdb.SQL_ROLE_CHECK, rawdb.SQL_COLUMNS]
    assert kinds.count(rawdb.SQL_ROWS) == 3                    # 31-day windows over 73 days
    assert all(p["until"] > p["dal"] for s, p in conn.executed if s == rawdb.SQL_ROWS)
    assert out[0].cents == -120 and len(out) == 3


@pytest.mark.parametrize("role", [{"rolsuper": True, "can_write": False}, {"rolsuper": False, "can_write": True}])
def test_a_role_that_can_write_is_refused_before_any_data_query(monkeypatch, role):
    conn = FakeConn(role=role)
    install(monkeypatch, conn)
    with pytest.raises(SourceError, match="can write"):
        asyncio.run(PgLegacySource("postgresql://owner@db/x").rows(["a"], date(2026, 1, 1), date(2026, 1, 2)))
    assert [s for s, _ in conn.executed] == [rawdb.SQL_ROLE_CHECK]


def test_missing_column_is_a_clear_error_naming_it(monkeypatch):
    cols = [c for c in GOOD_COLUMNS if c["column_name"] not in ("raw_json", "currency")]
    conn = FakeConn(columns=cols)
    install(monkeypatch, conn)
    with pytest.raises(SourceError) as e:
        asyncio.run(PgLegacySource("x").check())
    assert "raw_json" in str(e.value) and "currency" in str(e.value)
    assert rawdb.SQL_ROWS not in [s for s, _ in conn.executed]


def test_wrong_column_type_and_absent_table():
    bad = [dict(c, data_type="text") if c["column_name"] == "amount" else c for c in GOOD_COLUMNS]
    with pytest.raises(SourceError, match="amount is text"):
        check_columns(bad)
    with pytest.raises(SourceError, match="not found"):
        check_columns([])
    check_columns(GOOD_COLUMNS)                                   # the optional imported_at is not required


def test_arbitrary_sql_and_missing_dsn_are_refused():
    with pytest.raises(SourceError, match="not allowed"):
        asyncio.run(PgLegacySource("x")._run("DELETE FROM raw_transactions", {}))
    with pytest.raises(SourceError, match="FINANCE_PG_DSN_FILE"):
        asyncio.run(PgLegacySource("").rows(["a"], date(2026, 1, 1), date(2026, 1, 2)))


def test_no_accounts_no_query(monkeypatch):
    conn = FakeConn()
    seen = install(monkeypatch, conn)
    assert asyncio.run(PgLegacySource("x").rows([], date(2026, 1, 1), date(2026, 2, 1))) == []
    assert not seen and conn.executed == []


def test_same_database_detection():
    assert same_database("postgresql://a:p@h:5432/db", "postgresql://a:q@h/db")
    assert not same_database("postgresql://ro@h/db", "postgresql://own@h/fin")
    assert not same_database("", "")


def test_dsn_comes_from_the_wrappers_read_only_file(tmp_path):
    p = tmp_path / "dsn"
    p.write_text("postgresql://ro:pw@db/x\n")
    assert rawdb.dsn_from_env({"FINANCE_PG_DSN_FILE": str(p)}) == "postgresql://ro:pw@db/x"


def test_signed_cents_follows_the_wrapper_sign_convention():
    from history_fixtures import lrow
    assert lrow("a", date(2026, 1, 1), 500, "x", kind="WITHDRAWAL").signed_cents == -500
    assert lrow("a", date(2026, 1, 1), -500, "x", kind="WITHDRAWAL").signed_cents == -500
    assert lrow("a", date(2026, 1, 1), 500, "x", kind="DEPOSIT").signed_cents == 500
    assert lrow("a", date(2026, 1, 1), 0, "x", kind="BUY").signed_cents is None
    assert rawdb.to_cents("-12.345") == -1234                      # decimal, banker's rounding: never a float


def test_boundary():
    b = Boundary.parse("2026-07-01", date(2026, 12, 14))
    assert b.is_history(date(2026, 6, 30)) and not b.is_history(date(2026, 7, 1)) and b.is_native(date(2026, 7, 1))
    for d in (date(2026, 6, 30), date(2026, 7, 1), date(2026, 7, 2)):
        assert b.is_history(d) != b.is_native(d)               # never on both sides, never on neither
    for bad in (None, "", "yesterday", "2027-01-01"):
        with pytest.raises(BoundaryError):
            Boundary.parse(bad, date(2026, 12, 14))
