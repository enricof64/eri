# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only enforcement of the bank feed access (no database needed)."""
import asyncio
import re
import sys
import types
from datetime import date

import pytest

from finance_agent import txsource
from finance_agent.txsource import PgSource, SourceError


def test_only_select_statements_on_raw_transactions():
    for sql in txsource.STATEMENTS:
        assert sql.lstrip().upper().startswith("SELECT"), sql
        code = re.sub(r"'[^']*'", "''", sql)           # string literals (privilege names) aside
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|CREATE|GRANT|COPY)\b", code.upper())
        assert "%(" in sql or "current_user" in sql          # bound parameters, no string building
    assert "raw_transactions" in txsource.SQL_TRANSACTIONS
    assert "wealthfolio_account_id = ANY(%(accounts)s)" in txsource.SQL_TRANSACTIONS
    assert "default_transaction_read_only=on" in txsource.CONN_OPTIONS


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if sql == txsource.SQL_ROLE_CHECK:
            self._rows = [self.conn.role]
        else:
            self._rows = [{"ok": 1}]

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, role):
        self.role = role
        self.executed = []
        self.read_only = None
        self.closed = False

    async def set_read_only(self, v):
        self.read_only = v

    def cursor(self):
        return FakeCursor(self)

    async def close(self):
        self.closed = True


def _install_fake_psycopg(monkeypatch, conn, seen):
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


def test_session_is_read_only_and_role_checked(monkeypatch):
    conn, seen = FakeConn({"rolsuper": False, "can_write": False}), {}
    _install_fake_psycopg(monkeypatch, conn, seen)
    src = PgSource("postgresql://ro@db/x")
    out = asyncio.run(src.transactions(["acc-1"], date(2026, 1, 1), date(2026, 2, 1)))
    assert out == [{"ok": 1}]
    assert seen["options"] == txsource.CONN_OPTIONS
    assert conn.read_only is True and conn.closed
    assert [s for s, _ in conn.executed] == [txsource.SQL_ROLE_CHECK, txsource.SQL_TRANSACTIONS]
    assert conn.executed[1][1]["accounts"] == ["acc-1"]


@pytest.mark.parametrize("role", [{"rolsuper": True, "can_write": False}, {"rolsuper": False, "can_write": True}])
def test_writable_role_is_refused(monkeypatch, role):
    conn, seen = FakeConn(role), {}
    _install_fake_psycopg(monkeypatch, conn, seen)
    with pytest.raises(SourceError, match="sola lettura"):
        asyncio.run(PgSource("postgresql://n8n@db/x").transactions(["a"], date(2026, 1, 1), date(2026, 1, 2)))
    assert [s for s, _ in conn.executed] == [txsource.SQL_ROLE_CHECK]     # the data query never ran


def test_no_accounts_means_no_query(monkeypatch):
    conn, seen = FakeConn({"rolsuper": False, "can_write": False}), {}
    _install_fake_psycopg(monkeypatch, conn, seen)
    assert asyncio.run(PgSource("x").transactions([], date(2026, 1, 1), date(2026, 1, 2))) == []
    assert conn.executed == [] and not seen


def test_arbitrary_sql_is_refused():
    with pytest.raises(SourceError):
        asyncio.run(PgSource("x")._rows("DELETE FROM raw_transactions", {}))


def test_missing_dsn_is_a_clear_error():
    with pytest.raises(SourceError, match="FINANCE_PG_DSN"):
        asyncio.run(PgSource("").transactions(["a"], date(2026, 1, 1), date(2026, 1, 2)))


def test_dsn_from_file(tmp_path):
    p = tmp_path / "dsn"
    p.write_text("postgresql://ro:pw@db/x\n")
    assert txsource.dsn_from_env({"FINANCE_PG_DSN_FILE": str(p)}) == "postgresql://ro:pw@db/x"
    assert txsource.dsn_from_env({"FINANCE_PG_DSN": "a"}) == "a"
