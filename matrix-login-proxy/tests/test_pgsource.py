# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only enforcement + outcome logic for the preferred-login lookup (no
database needed) — same fake-psycopg shape as finance-agent's test_txsource.py."""
import asyncio
import re
import sys
import types

import pytest

from login_proxy import pgsource
from login_proxy.pgsource import PgSource, SourceError, resolve


def test_only_select_statements_on_user_portal_and_portal():
    for sql in pgsource.STATEMENTS:
        assert sql.lstrip().upper().startswith("SELECT"), sql
        code = re.sub(r"'[^']*'", "''", sql)           # string literals (privilege names) aside
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|CREATE|GRANT|COPY)\b", code.upper())
        assert "%(" in sql or "current_user" in sql          # bound parameters, no string building
    assert "user_portal" in pgsource.SQL_PREFERRED_LOGIN and "portal" in pgsource.SQL_PREFERRED_LOGIN
    assert "message" not in pgsource.SQL_PREFERRED_LOGIN.lower()   # never touches message content
    assert "default_transaction_read_only=on" in pgsource.CONN_OPTIONS


# ── resolve(): pure outcome logic ────────────────────────────────────────────

def test_resolve_no_rows_is_unknown_room():
    assert resolve([]) == {"status": "unknown_room", "login_id": None}


def test_resolve_none_preferred_is_not_set():
    rows = [{"login_id": "a", "preferred": False}, {"login_id": "b", "preferred": False}]
    assert resolve(rows) == {"status": "not_set", "login_id": None}


def test_resolve_exactly_one_preferred_is_set():
    rows = [{"login_id": "a", "preferred": False}, {"login_id": "b", "preferred": True}]
    assert resolve(rows) == {"status": "set", "login_id": "b"}


def test_resolve_more_than_one_preferred_is_ambiguous_never_picks_one():
    rows = [{"login_id": "a", "preferred": True}, {"login_id": "b", "preferred": True}]
    assert resolve(rows) == {"status": "ambiguous", "login_id": None}


def test_resolve_single_login_no_preference_is_not_set():
    """A 1:1 portal (one login, `preferred` never even relevant) still reports
    `not_set` rather than `set` — the caller must not infer a preference that
    was never expressed just because there was only one row."""
    assert resolve([{"login_id": "only", "preferred": False}]) == {"status": "not_set", "login_id": None}


# ── PgSource: role check gates the real query, session is read-only ────────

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
        if sql == pgsource.SQL_ROLE_CHECK:
            self._rows = [self.conn.role]
        else:
            self._rows = self.conn.data_rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, role, data_rows=None):
        self.role = role
        self.data_rows = data_rows if data_rows is not None else [{"ok": 1}]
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
    data = [{"login_id": "wa-fr", "preferred": True}]
    conn, seen = FakeConn({"rolsuper": False, "can_write": False}, data_rows=data), {}
    _install_fake_psycopg(monkeypatch, conn, seen)
    src = PgSource("postgresql://ro@db/mautrix_whatsapp")
    out = asyncio.run(src.preferred_login("!room:matrix", "@enrico:matrix"))
    assert out == {"status": "set", "login_id": "wa-fr"}
    assert seen["options"] == pgsource.CONN_OPTIONS
    assert conn.read_only is True and conn.closed
    assert [s for s, _ in conn.executed] == [pgsource.SQL_ROLE_CHECK, pgsource.SQL_PREFERRED_LOGIN]
    assert conn.executed[1][1] == {"room_id": "!room:matrix", "owner_mxid": "@enrico:matrix"}


@pytest.mark.parametrize("role", [{"rolsuper": True, "can_write": False}, {"rolsuper": False, "can_write": True}])
def test_writable_role_is_refused(monkeypatch, role):
    conn, seen = FakeConn(role), {}
    _install_fake_psycopg(monkeypatch, conn, seen)
    with pytest.raises(SourceError, match="sola lettura"):
        asyncio.run(PgSource("postgresql://bridge-owner@db/x").preferred_login("!r:matrix", "@e:matrix"))
    assert [s for s, _ in conn.executed] == [pgsource.SQL_ROLE_CHECK]     # the data query never ran


def test_missing_room_or_owner_never_queries(monkeypatch):
    conn, seen = FakeConn({"rolsuper": False, "can_write": False}), {}
    _install_fake_psycopg(monkeypatch, conn, seen)
    assert asyncio.run(PgSource("x").preferred_login("", "@e:matrix")) == {"status": "unknown_room", "login_id": None}
    assert conn.executed == [] and not seen


def test_arbitrary_sql_is_refused():
    with pytest.raises(SourceError):
        asyncio.run(PgSource("x")._rows("DELETE FROM user_portal", {}))


def test_missing_dsn_is_a_clear_error():
    with pytest.raises(SourceError, match="MATRIX_LOGIN_PROXY_PG_DSN"):
        asyncio.run(PgSource("")._rows(pgsource.SQL_PREFERRED_LOGIN, {"room_id": "x", "owner_mxid": "y"}))


def test_role_checked_only_once_per_source(monkeypatch):
    conn, seen = FakeConn({"rolsuper": False, "can_write": False}), {}
    _install_fake_psycopg(monkeypatch, conn, seen)
    src = PgSource("postgresql://ro@db/x")
    asyncio.run(src.preferred_login("!r:matrix", "@e:matrix"))
    asyncio.run(src.preferred_login("!r2:matrix", "@e:matrix"))
    assert [s for s, _ in conn.executed].count(pgsource.SQL_ROLE_CHECK) == 1


def test_dsn_from_file(tmp_path, monkeypatch):
    p = tmp_path / "dsn"
    p.write_text("postgresql://ro@db/x\n", encoding="utf-8")
    monkeypatch.setenv("MATRIX_LOGIN_PROXY_PG_DSN_FILE", str(p))
    monkeypatch.delenv("MATRIX_LOGIN_PROXY_PG_DSN", raising=False)
    assert pgsource.dsn_from_env() == "postgresql://ro@db/x"
