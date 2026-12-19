# SPDX-License-Identifier: MPL-2.0
"""``migrate.upgrade`` against a REAL Postgres (throwaway pgvector container).

Covers what the fake-connection tests cannot: an installation that already exists (old schema,
or tables made by the old ``ensure_*`` with nothing recorded) is brought to the current version,
a second run is a no-op, a broken migration rolls back alone, an edited one is refused.

Skipped when docker, psycopg2 or the pgvector image is not available, or when the container's
port cannot be reached from here (a remote/dind daemon). The container publishes on 127.0.0.1
only, has a memory cap and is removed at the end; no real database is touched.
"""
from __future__ import annotations

import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent.parent
sys.path.insert(0, str(HERE))
import migrate  # noqa: E402

psycopg2 = pytest.importorskip("psycopg2")


def _image() -> str:
    m = re.search(r"^\s*image:\s*(pgvector/pgvector:\S+)", (ROOT / "docker-compose.yml").read_text(), re.M)
    return m.group(1) if m else "pgvector/pgvector:pg16"


def _docker(*a: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *a], capture_output=True, text=True)


@pytest.fixture(scope="module")
def dsn():
    if not shutil.which("docker"):
        pytest.skip("docker not available")
    name, pw = f"eri-upg-{secrets.token_hex(4)}", secrets.token_hex(12)
    r = _docker("run", "-d", "--rm", "--name", name, "--memory", "1g", "-p", "127.0.0.1::5432",
                "-e", f"POSTGRES_PASSWORD={pw}", "-e", "POSTGRES_USER=rt", "-e", "POSTGRES_DB=rt", _image())
    if r.returncode:
        pytest.skip(f"cannot start the postgres image: {r.stderr.strip()[-200:]}")
    try:
        port = _docker("port", name, "5432/tcp").stdout.strip().splitlines()[0].rsplit(":", 1)[1]
        url = f"postgresql://rt:{pw}@127.0.0.1:{port}/rt"
        ok = 0
        for _ in range(90):
            try:
                psycopg2.connect(url).close()
                ok += 1
                if ok >= 2:  # the image restarts once after its init scripts
                    break
                time.sleep(2)
            except Exception:
                ok = 0
                time.sleep(1)
        else:
            pytest.skip("postgres not reachable from here (remote docker?)")
        yield url
    finally:
        _docker("rm", "-f", name)


def _fresh(url: str):
    c = psycopg2.connect(url)
    c.autocommit = True
    with c.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        # created by eri-brain-api at start in a live install, assumed by later migrations (see migrations_roundtrip.py)
        cur.execute("CREATE TABLE IF NOT EXISTS brain_settings (key text PRIMARY KEY, "
                    "value jsonb NOT NULL DEFAULT '{}'::jsonb, updated_at timestamptz NOT NULL DEFAULT now())")
    c.autocommit = False
    return c


def _tables(c) -> set[str]:
    with c.cursor() as cur:
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
        return {r[0] for r in cur.fetchall()}


def _recorded(c) -> set[str]:
    with c.cursor() as cur:
        cur.execute("SELECT version FROM schema_migrations")
        return {r[0] for r in cur.fetchall()}


MIGS = migrate.discover_migrations(HERE / "migrations")
QUIET = lambda *_: None  # noqa: E731


def _apply_old(c, upto: int, record: bool):
    """What an installation made N releases ago looks like."""
    migrate.ensure_schema_migrations(c) if record else None
    for m in MIGS:
        if m.number <= upto:
            with c.cursor() as cur:
                cur.execute(m.sql)
                if record:
                    cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s,%s)",
                                (m.version, m.checksum))
            c.commit()


def test_existing_db_with_recorded_old_version_gets_the_missing_ones(dsn):
    c = _fresh(dsn)
    _apply_old(c, 14, record=True)
    assert "memory_proposals" not in _tables(c)          # 0021: the 500 of the audit
    n = migrate.upgrade(c, MIGS, log=QUIET)
    assert n == len([m for m in MIGS if m.number > 14])
    assert _recorded(c) == {m.version for m in MIGS}
    assert {"memory_proposals", "graph_exclusions"} <= _tables(c)
    assert migrate.upgrade(c, MIGS, log=QUIET) == 0       # idempotent
    rep = migrate.pending_report(c)
    assert rep["pending"] == 0 and rep["drifted"] == 0


def test_pre_runner_db_with_tables_and_no_bookkeeping_is_adopted(dsn):
    c = _fresh(dsn)
    _apply_old(c, 14, record=False)                       # tables exist, no schema_migrations at all
    assert "schema_migrations" not in _tables(c)
    assert migrate.upgrade(c, MIGS, log=QUIET) == len(MIGS)
    assert _recorded(c) == {m.version for m in MIGS}
    assert migrate.upgrade(c, MIGS, log=QUIET) == 0


def test_data_survives_the_upgrade(dsn):
    c = _fresh(dsn)
    _apply_old(c, 14, record=True)
    with c.cursor() as cur:
        cur.execute("INSERT INTO brain_settings (key, value) VALUES ('k', '{\"a\": 1}')")
    c.commit()
    migrate.upgrade(c, MIGS, log=QUIET)
    with c.cursor() as cur:
        cur.execute("SELECT value FROM brain_settings WHERE key='k'")
        assert cur.fetchone()[0] == {"a": 1}


def test_broken_migration_rolls_back_alone_and_earlier_ones_stay(dsn, tmp_path):
    c = _fresh(dsn)
    bad = migrate.Migration("9998_broken", tmp_path / "x.sql",
                            "CREATE TABLE half_done (i int); SELECT 1/0;", migrate.compute_checksum("b"))
    with pytest.raises(Exception):
        migrate.upgrade(c, [*MIGS, bad], log=QUIET)
    assert "half_done" not in _tables(c)
    assert "9998_broken" not in _recorded(c) and {m.version for m in MIGS} <= _recorded(c)
    # the lock was released: the next run (without the broken file) works on the same session
    assert migrate.upgrade(c, MIGS, log=QUIET) == 0


def test_edited_released_migration_is_refused_unless_allowed(dsn):
    c = _fresh(dsn)
    migrate.upgrade(c, MIGS, log=QUIET)
    first = MIGS[3]
    edited = migrate.Migration(first.version, first.path, first.sql + "\n-- x", migrate.compute_checksum(first.sql + "\n-- x"))
    mig2 = [edited if m.version == first.version else m for m in MIGS]
    with pytest.raises(migrate.DriftError):
        migrate.upgrade(c, mig2, log=QUIET)
    assert migrate.upgrade(c, mig2, allow_drift=True, log=QUIET) == 0
