# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §904: the native store. MemoryStore behaviour, and the Postgres side without a database (vetted statements)."""
import asyncio
import re
import sys
import types
from datetime import date

import pytest
from native_fixtures import TODAY, seed

from finance_agent.native import store as S
from finance_agent.native.model import FeedTransaction, StoredAccount, with_fingerprints
from finance_agent.native.store import MemoryStore, PgStore, StoreError
from finance_agent.native.wiring import CompositeSource
from finance_agent.txsource import MemorySource


def run(c):
    return asyncio.run(c)


def test_adding_the_same_movements_twice_inserts_them_once_and_a_row_without_fingerprint_is_refused():
    async def go():
        st = MemoryStore()
        await st.save_account(StoredAccount(id="a", person="carol", name="A"))
        rows = with_fingerprints("a", [FeedTransaction("u", date(2026, 10, 1), -5.0, description="X"),
                                       FeedTransaction("u", date(2026, 10, 1), -5.0, description="X")])
        first = await st.add_transactions("a", "fake", rows)
        again = await st.add_transactions("a", "fake", rows)
        with pytest.raises(StoreError):
            await st.add_transactions("a", "fake", [FeedTransaction("u", date(2026, 10, 1), -1.0)])
        with pytest.raises(StoreError):
            await st.add_transactions("missing", "fake", rows)
        return first, again
    assert run(go()) == ((2, 0), (0, 2))


def test_rows_come_back_in_the_shape_of_the_raw_bank_feed_so_the_views_read_them_unchanged():
    async def go():
        st = await seed(MemoryStore())
        return await st.transactions(["acc-main"], date(2026, 10, 1), date(2026, 10, 31)), await st.freshness(["acc-main"])
    rows, fresh = run(go())
    assert set(rows[0]) == {"provider", "src_uid", "wealthfolio_account_id", "transaction_id", "date", "amount",
                            "currency", "description", "kind"}
    assert rows == sorted(rows, key=lambda r: (r["date"], r["transaction_id"]))
    assert fresh[0]["wealthfolio_account_id"] == "acc-main" and fresh[0]["n"] == 18 and fresh[0]["last"] == date(2026, 10, 10)


def test_accounts_are_found_by_person_or_by_holder_and_never_leak_to_others():
    async def go():
        st = await seed(MemoryStore())
        await st.save_account(StoredAccount(id="joint", person="carol", name="Joint", tipo="cointestato",
                                            titolari=("carol", "dave")))
        return ([a.id for a in await st.accounts("carol")], [a.id for a in await st.accounts("dave")],
                [a.id for a in await st.accounts("mallory")])
    carol, dave, mallory = run(go())
    assert "joint" in carol and dave == ["joint"] and mallory == []


def test_the_composite_source_equals_the_raw_source_for_the_same_rows_and_splits_by_account():
    """Parity: native rows through the composite are what a MemorySource over the same rows returns."""
    async def go():
        st = await seed(MemoryStore())
        native_rows = await st.transactions(["acc-main"], date(2026, 1, 1), date(2026, 12, 31))
        other = [{"provider": "bank", "src_uid": "u", "wealthfolio_account_id": "acc-file", "transaction_id": "t1",
                  "date": date(2026, 10, 3), "amount": -9.0, "currency": "EUR", "description": "FILE ROW", "kind": ""}]
        primary = MemorySource(other)
        comp = CompositeSource(primary, st)
        got = await comp.transactions(["acc-main", "acc-file"], date(2026, 1, 1), date(2026, 12, 31))
        only_native = await CompositeSource(MemorySource([]), st).transactions(["acc-main"], date(2026, 1, 1), date(2026, 12, 31))
        fresh = await comp.freshness(["acc-main", "acc-file"])
        return native_rows, other, got, only_native, primary.asked, fresh
    native_rows, other, got, only_native, asked, fresh = run(go())
    assert only_native == native_rows
    assert sorted(got, key=lambda r: r["transaction_id"]) == sorted(native_rows + other, key=lambda r: r["transaction_id"])
    assert asked[0][1] == ("acc-file",)                    # the host's feed is asked only for ITS accounts
    assert {f["wealthfolio_account_id"] for f in fresh} == {"acc-main", "acc-file"}


# ── Postgres without a database ─────────────────────────────────────────────

def test_only_vetted_statements_with_bound_parameters_and_a_schema_without_foreign_surprises():
    assert len(S.STATEMENTS) == len(set(S.STATEMENTS))
    for sql in S.STATEMENTS:
        assert "finance." in sql, sql
        assert not re.search(r"\b(DROP|TRUNCATE|ALTER|GRANT|COPY)\b", sql.upper()), sql
        code = sql.replace("'{}'", "")                                                       # an empty-array literal is fine
        assert "%s" not in code and "{" not in code and "%(" in sql, sql                      # named bound parameters only
        assert "raw_transactions" not in sql                                                # never the host's other table
    ddl = S.SCHEMA_FILE.read_text()
    for table in ("connection", "account", "transaction", "category_rule", "envelope", "envelope_period", "goal",
                  "goal_account", "recurring_item", "split_rule", "settlement", "data_health", "audit"):
        assert f"CREATE TABLE IF NOT EXISTS finance.{table} " in ddl or f"CREATE TABLE IF NOT EXISTS finance.{table}(" in ddl
    assert "UNIQUE (account_id, fingerprint)" in ddl and not re.search(r"^\s+iban\s", ddl, re.M | re.I)    # no IBAN column: only the mask
    assert re.findall(r"CREATE TABLE(?! IF NOT EXISTS)", ddl) == []                     # idempotent


def test_no_dsn_means_a_clear_error_and_the_dsn_is_never_echoed(monkeypatch):
    with pytest.raises(StoreError) as e:
        run(PgStore("").accounts("carol"))
    assert "FINANCE_NATIVE_PG_DSN" in str(e.value)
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
    with pytest.raises(StoreError) as e:
        run(PgStore("postgresql://u:hunter2@h/db").accounts("carol"))
    assert "hunter2" not in str(e.value)


class FakeCur:
    def __init__(self, conn):
        self.c, self.rows, self.rowcount = conn, [], 1

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, sql, params=None):
        self.c.executed.append((sql, params))
        self.rows = [self.c.role] if sql == S.SQL_ROLE_CHECK else []

    async def fetchone(self):
        return self.rows[0] if self.rows else None

    async def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, role):
        self.role, self.executed, self.commits, self.rollbacks = role, [], 0, 0

    def cursor(self):
        return FakeCur(self)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def close(self):
        pass


def _fake_psycopg(monkeypatch, conn):
    mod = types.ModuleType("psycopg")

    class AC:
        @staticmethod
        async def connect(dsn, **kw):
            return conn
    mod.AsyncConnection = AC
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = object()
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setitem(sys.modules, "psycopg.rows", rows)


def test_a_superuser_role_is_refused_and_a_normal_one_runs_in_one_transaction(monkeypatch):
    bad = FakeConn({"rolsuper": True, "can_create": True})
    _fake_psycopg(monkeypatch, bad)
    with pytest.raises(StoreError) as e:
        run(PgStore("dsn").accounts("carol"))
    assert "superuser" in str(e.value) and bad.rollbacks == 1
    good = FakeConn({"rolsuper": False, "can_create": True})
    _fake_psycopg(monkeypatch, good)
    st = PgStore("dsn")
    run(st.set_balance("a", 1.234, date(2026, 10, 1), False))
    assert good.commits == 1 and good.executed[-1][0] == S.SQL_SET_BALANCE and good.executed[-1][1]["amount"] == 1.23
    with pytest.raises(StoreError):
        run(st._run([("DELETE FROM finance.account", {})]))               # a statement that is not on the list never runs


def test_pg_insert_counts_only_the_rows_that_were_new(monkeypatch):
    conn = FakeConn({"rolsuper": False, "can_create": True})
    _fake_psycopg(monkeypatch, conn)
    rows = with_fingerprints("a", [FeedTransaction("u", date(2026, 10, 1), -5.0, description="X"),
                                   FeedTransaction("u", date(2026, 10, 2), -6.0, description="Y")])
    new, dup = run(PgStore("dsn").add_transactions("a", "fake", rows))
    assert (new, dup) == (2, 0) and conn.commits == 1
    assert all(sql == S.SQL_ADD_TX and "ON CONFLICT (account_id, fingerprint) DO NOTHING" in sql for sql, _ in conn.executed)
