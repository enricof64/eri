# SPDX-License-Identifier: MPL-2.0
"""Reliability audit 2026-12-04: `/health/deep` (pending migrations), `/metrics`, startup check,
Postgres client timeouts. Offline, fictional data."""
from __future__ import annotations

import pytest

from conftest import FAKE_DB
from brain_api import ops, store


@pytest.fixture(autouse=True)
def _fresh():
    ops._PENDING_CACHE.update(at=0.0, out=None)
    yield
    ops._PENDING_CACHE.update(at=0.0, out=None)


def _applied(versions):
    """The fake cursor answers `schema_migrations` queries."""
    def handler(sql, params):
        if "to_regclass" in sql:
            return [(True,)]
        if "FROM schema_migrations" in sql:
            return [(v, c) for v, c in versions]
        return []
    FAKE_DB.handler = handler
    ops._PENDING_CACHE.update(at=0.0, out=None)     # the start-up check already ran, without this handler


def _all_applied():
    from brain_core.db import migrate
    from pathlib import Path
    ms = migrate.discover_migrations(Path(migrate.__file__).resolve().parent / "migrations")
    return ms, [(m.version, m.checksum) for m in ms]


def test_health_deep_ok_when_every_migration_is_applied(client):
    ms, applied = _all_applied()
    _applied(applied)
    r = client.get("/health/deep")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.json()["migrations"]["pending"] == 0 and r.json()["migrations"]["applied"] == len(ms)


def test_health_deep_degraded_with_pending_migrations_and_never_refuses(client):
    ms, applied = _all_applied()
    _applied(applied[:-2])
    r = client.get("/health/deep")
    assert r.status_code == 200 and r.json()["status"] == "degraded"
    assert r.json()["migrations"]["pending_versions"] == [m.version for m in ms[-2:]]
    st = ops.check_migrations_at_startup()          # logs, never raises
    assert st["pending"] == 2


def test_health_deep_503_when_the_database_is_down(client, monkeypatch):
    def boom(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(store, "get_pg_conn", boom)
    ops._PENDING_CACHE.update(at=0.0, out=None)
    r = client.get("/health/deep")
    assert r.status_code == 503 and r.json()["migrations"]["pending"] is None   # unknown, not 0


def test_metrics_are_public_text_without_personal_data(client):
    ms, applied = _all_applied()
    _applied(applied)
    client.get("/health")
    r = client.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert "eri_brain_api_migrations_pending 0" in r.text and "eri_brain_api_up 1" in r.text
    assert 'eri_brain_api_http_requests_total{class="2xx"}' in r.text
    # SPEC 947.3.5: the old names are still emitted for two releases
    assert "mem0api_migrations_pending 0" in r.text and "mem0api_up 1" in r.text  # compat:old-name
    assert 'mem0api_http_requests_total{class="2xx"}' in r.text  # compat:old-name


def test_pg_connection_has_connect_and_statement_timeouts(monkeypatch):
    seen = {}
    monkeypatch.setattr(store.psycopg2, "connect", lambda **k: seen.update(k) or object())
    store.get_pg_conn()
    assert seen["connect_timeout"] == 5 and "statement_timeout=" in seen["options"]
    seen.clear()
    store.get_pg_conn(long_running=True)
    assert seen["connect_timeout"] == 5 and "options" not in seen


def test_startup_applies_pending_only_when_opted_in(client, monkeypatch):
    from brain_core.db import migrate
    calls = []
    monkeypatch.setattr(migrate, "upgrade", lambda conn, migs, **k: calls.append(len(migs)) or 2)
    ms, applied = _all_applied()
    _applied(applied[:-2])
    monkeypatch.delenv("ERI_AUTO_MIGRATE", raising=False)
    assert ops.check_migrations_at_startup()["pending"] == 2 and calls == []     # default: only warns
    ops._PENDING_CACHE.update(at=0.0, out=None)
    monkeypatch.setenv("ERI_AUTO_MIGRATE", "1")
    ops.check_migrations_at_startup()
    assert calls == [len(ms)]


def test_startup_auto_migrate_failure_never_blocks_start(client, monkeypatch):
    from brain_core.db import migrate
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(migrate, "upgrade", boom)
    ms, applied = _all_applied()
    _applied(applied[:-2])
    monkeypatch.setenv("ERI_AUTO_MIGRATE", "1")
    assert ops.check_migrations_at_startup()["pending"] == 2
