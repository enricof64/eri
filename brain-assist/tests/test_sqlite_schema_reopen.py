# SPDX-License-Identifier: AGPL-3.0-only
"""Every SQLite store can open its own database twice: the second open (a restart, an upgrade that re-runs the DDL)
neither fails nor changes the schema.

A store whose `CREATE TABLE` / `ALTER TABLE ADD COLUMN` is not idempotent crash-loops the container the day a user
restarts it on an existing volume, and nothing else in the suite opens a file twice with the "already migrated in
this process" cache cleared. The list is hand-kept: add a store here when you add one.
"""
import sqlite3

import pytest


def _schema(path):
    c = sqlite3.connect(path)
    try:
        return sorted(r for r in c.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"))
    finally:
        c.close()


def _history(tmp_path, monkeypatch):
    from assist.history.store import SqliteStore
    p = str(tmp_path / "history.sqlite")
    return p, lambda: SqliteStore(p)._connect(), SqliteStore


def _agents(tmp_path, monkeypatch):
    from assist.agents.store import AgentStore
    p = str(tmp_path / "agents.sqlite")
    return p, lambda: AgentStore(p)._connect(), AgentStore


def _skills(tmp_path, monkeypatch):
    from assist.skills import Store
    p = str(tmp_path / "skills.sqlite")
    return p, lambda: Store(p)._connect(), Store


def _tasks_shared(tmp_path, monkeypatch):
    from assist.tasks import shared
    p = str(tmp_path / "tasks_shared.sqlite")
    monkeypatch.setenv("TASKS_SHARED_STORE", p)
    return p, shared._db, None


@pytest.mark.parametrize("make", [_history, _agents, _skills, _tasks_shared])
def test_store_opens_twice_with_the_same_schema(tmp_path, monkeypatch, make):
    path, connect, cls = make(tmp_path, monkeypatch)
    if cls is not None:
        monkeypatch.setattr(cls, "_migrated", {})        # "this process has not migrated this file yet"
    c = connect()
    c.close()
    first = _schema(path)
    assert first, "the store created no table"
    if cls is not None:
        monkeypatch.setattr(cls, "_migrated", {})        # a restart: the DDL runs again on the existing file
    c = connect()
    c.close()
    assert _schema(path) == first
