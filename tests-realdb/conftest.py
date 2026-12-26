# SPDX-License-Identifier: MPL-2.0
"""A REAL Postgres for the tests of the core's SQL.

The unit suites of eri-brain-api / eri-rag-api answer every `cursor.execute` with a
double, so a wrong column name, a bad `ON CONFLICT`, a filter that forgot the user, or a
migration that does not apply on an empty database cannot fail there. The suites in
this directory run the SQL for real.

Where the database comes from, in order:

1. `ERI_TEST_PG_DSN`: the DSN of an admin connection (a scratch server, a CI service
   container, a local one). Each test module gets its OWN database created with
   `CREATE DATABASE` on it, dropped at the end; nothing else on that server is touched.
2. the `pgserver` package (`pip install pgserver`): a self-contained Postgres + pgvector
   unpacked from a wheel, started in a temporary directory, no Docker, no root-owned
   state. Used when the variable is not set and the package is importable.
3. neither: every test is SKIPPED (the reason says how to provide one).

These tests need the real `psycopg2`: run them from this directory, on their own
(`python -m pytest tests-realdb`). The unit suites of eri-rag-api replace `psycopg2` by a
double in `sys.modules`, so the two kinds must not share a process.
"""
from __future__ import annotations

import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (ROOT / "packages", ROOT / "shared", ROOT / "packages" / "brain_core" / "db"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

# What the services read at import; no host configuration may leak in.
os.environ.setdefault("BRAIN_DEFAULT_USER", "alice")
os.environ["SB_HOST_ENV"] = str(HERE / "no-such-host.env")
os.environ.setdefault("REST_AUTH_MODE", "enforce")

try:
    import psycopg2
    HAVE_PSYCOPG2 = getattr(psycopg2, "__file__", None) is not None
except ImportError:          # pragma: no cover
    psycopg2 = None
    HAVE_PSYCOPG2 = False

MIGRATIONS_DIR = ROOT / "packages" / "brain_core" / "db" / "migrations"


class _Server:
    def __init__(self, admin_dsn: str, cleanup=None):
        self.admin_dsn = admin_dsn
        self._cleanup = cleanup

    def create_database(self) -> tuple[str, str]:
        """(dbname, dsn) of a new empty database with the vector extension."""
        name = "t_" + secrets.token_hex(6)
        c = psycopg2.connect(self.admin_dsn)
        c.autocommit = True
        try:
            c.cursor().execute(f'CREATE DATABASE "{name}"')
        finally:
            c.close()
        return name, self._dsn_for(name)

    def drop_database(self, name: str) -> None:
        c = psycopg2.connect(self.admin_dsn)
        c.autocommit = True
        try:
            c.cursor().execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            c.close()

    def _dsn_for(self, name: str) -> str:
        from psycopg2.extensions import make_dsn
        return make_dsn(self.admin_dsn, dbname=name)


def pytest_configure(config):
    config.addinivalue_line("markers", "finance_realdb: ERI Finance (integrations/portfolio-tracker/server) on a real Postgres, "
                                       "see finance_harness.py; select with -m finance_realdb")


@pytest.fixture(scope="session")
def pg_server():
    if not HAVE_PSYCOPG2:
        pytest.skip("psycopg2 is not installed (pip install psycopg2-binary)")
    dsn = os.environ.get("ERI_TEST_PG_DSN", "").strip()
    if dsn:
        yield _Server(dsn)
        return
    try:
        import pgserver
    except ImportError:
        pytest.skip("no Postgres: set ERI_TEST_PG_DSN or `pip install pgserver`")
    tmp = tempfile.mkdtemp(prefix="eri-realdb-")
    try:
        srv = pgserver.get_server(Path(tmp) / "pgdata", cleanup_mode="stop")
    except Exception as e:     # pragma: no cover
        shutil.rmtree(tmp, ignore_errors=True)
        pytest.skip(f"pgserver could not start: {e}")
    try:
        yield _Server(srv.get_uri())
    finally:
        try:
            srv.cleanup()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture
def empty_db(pg_server):
    """A new, empty database (extensions not created). Yields its DSN."""
    name, dsn = pg_server.create_database()
    try:
        yield dsn
    finally:
        pg_server.drop_database(name)


def migrate_up(dsn: str) -> None:
    """Apply every migration the way the services' entry point does."""
    import migrate
    rc = migrate.main(["--database-url", dsn])
    assert rc == 0, f"migrate.main returned {rc}"


@pytest.fixture
def migrated_db(empty_db):
    """An empty database with ALL the migrations applied."""
    migrate_up(empty_db)
    return empty_db


def dsn_env(dsn: str) -> dict:
    """The POSTGRES_* variables the services read, from a libpq DSN or URI."""
    from psycopg2.extensions import parse_dsn
    kv = parse_dsn(dsn)
    return {"POSTGRES_HOST": kv.get("host", ""), "POSTGRES_PORT": kv.get("port", "5432"),
            "POSTGRES_USER": kv.get("user", ""), "POSTGRES_PASSWORD": kv.get("password", ""),
            "POSTGRES_DB": kv.get("dbname", "")}


@pytest.fixture(scope="session")
def fake_embedder():
    """An OpenAI-style `/embeddings` on loopback: every input gets [0.1] * 1024, the vector the
    in-process target's patched `embed` returns. Only a server that is NOT in this process
    (RAG_TARGET=spawn) calls it; `dimensions` and the model are accepted and ignored."""
    import json as _json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_POST(self):          # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            body = _json.loads(self.rfile.read(n) or b"{}")
            inputs = body.get("input") or []
            if isinstance(inputs, str):
                inputs = [inputs]
            v = [0.1] * 1024
            out = _json.dumps({"object": "list", "model": body.get("model"),
                               "data": [{"object": "embedding", "index": i, "embedding": v}
                                        for i in range(len(inputs))]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()
