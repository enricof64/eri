# SPDX-License-Identifier: AGPL-3.0-only
"""A fresh database (#377): the pgvector extension is created before
register_vector() runs, so the first start does not crash-loop.

Offline: psycopg2.connect and register_vector are doubles that record the
order of what happens on the (fake) database.
"""
from __future__ import annotations

import asyncio

import pytest

import test_search as ts          # loads server.py with its stubs, once

srv = ts.srv


class _Cur:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, *a, **k):
        self.log.append(" ".join(sql.split())[:40])

    def fetchone(self):
        return (False, False)      # neither the old table nor the new one exists yet


class _Conn:
    def __init__(self, log):
        self.log = log
        self.autocommit = False

    def cursor(self, *a, **k):
        return _Cur(self.log)

    def close(self):
        self.log.append("close")


class _Stop(Exception):
    pass


def test_extension_created_before_register_vector(monkeypatch):
    log: list = []
    monkeypatch.setattr(srv.psycopg2, "connect", lambda **k: _Conn(log), raising=False)

    def register_vector(conn):
        assert "CREATE EXTENSION IF NOT EXISTS vector" in log, "register_vector before the extension exists"
        log.append("register_vector")
        raise _Stop    # the rest of the lifespan is the schema: not under test here

    monkeypatch.setattr(srv, "register_vector", register_vector)

    async def run():
        async with srv.lifespan(srv.app):
            pass

    with pytest.raises(_Stop):
        asyncio.run(run())
    assert log.index("CREATE EXTENSION IF NOT EXISTS vector") < log.index("register_vector")


def test_extension_connection_is_autocommit_and_closed(monkeypatch):
    conns: list = []

    def connect(**k):
        c = _Conn([])
        conns.append(c)
        return c

    monkeypatch.setattr(srv.psycopg2, "connect", connect, raising=False)
    srv.ensure_vector_extension()
    assert len(conns) == 1 and conns[0].autocommit is True
    assert conns[0].log == ["CREATE EXTENSION IF NOT EXISTS vector", "close"]


class _GuardCur:
    def __init__(self, legacy, current):
        self.row = (legacy, current)
        self.asked = []

    def execute(self, sql, params=None):
        self.asked.append((sql, params))

    def fetchone(self):
        return self.row


def test_guard_passes_on_a_fresh_or_migrated_database():
    srv.guard_legacy_table(_GuardCur(False, False))
    srv.guard_legacy_table(_GuardCur(False, True))


def test_guard_refuses_when_only_the_old_table_exists():
    with pytest.raises(RuntimeError, match="0026_rename_rag_table"):
        srv.guard_legacy_table(_GuardCur(True, False))


def test_guard_refuses_when_both_tables_exist():
    with pytest.raises(RuntimeError, match="both"):
        srv.guard_legacy_table(_GuardCur(True, True))


def test_the_service_never_creates_the_old_table():
    import inspect
    body = inspect.getsource(srv.lifespan)
    assert "CREATE TABLE IF NOT EXISTS eri_rag" in body
    assert "CREATE TABLE IF NOT EXISTS " + srv.LEGACY_TABLE not in body
    assert srv.LEGACY_TABLE not in body
