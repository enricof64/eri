# SPDX-License-Identifier: MPL-2.0
"""Runs ERI Finance's `*_live_pg.py` tests and the plan schema on a REAL Postgres, in CI.

Those files read their DSN at import time (`FINANCE_PLAN_PG_TEST_DSN`, `BOOKS_TEST_PG_DSN`, `ASSETS_TEST_PG_DSN`, `SHARES_TEST_PG_DSN`) and skip
without it, so the database must exist before pytest starts. This script makes a scratch database and a NON-superuser owner role (the
finance store refuses a superuser), exports the DSNs, runs pytest on the WHOLE finance suite (the DSN-gated tests, the `*_live_pg.py`
files and the ops tests that repeat on Postgres, run for real; the rest runs as usual) and drops everything. No feature flag is exported: the
suite tests the flags-off behaviour too. The plan schema under the flags is `tests-realdb/test_finance_real.py`.

The server is `ERI_TEST_PG_DSN` (an admin DSN) when set, else `pgserver` (a Postgres inside a wheel, like the rest of this folder). Nothing
real is touched: the database lives in a temporary directory."""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "integrations" / "portfolio-tracker" / "server"


def main(argv: list[str]) -> int:
    import psycopg2
    from psycopg2.extensions import make_dsn

    cleanup = None
    admin = os.environ.get("ERI_TEST_PG_DSN", "").strip()
    if not admin:
        import pgserver
        tmp = tempfile.mkdtemp(prefix="eri-fin-live-")
        srv = pgserver.get_server(Path(tmp) / "pgdata", cleanup_mode="stop")
        admin = srv.get_uri()
        cleanup = (srv, tmp)
    name, role, pw = "fin_" + secrets.token_hex(5), "finlive_" + secrets.token_hex(4), secrets.token_hex(8)
    c = psycopg2.connect(admin)
    c.autocommit = True
    cur = c.cursor()
    cur.execute("SHOW server_version")
    print("postgres", cur.fetchone()[0], flush=True)
    cur.execute(f'CREATE DATABASE "{name}"')
    cur.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
    cur.execute(f'GRANT ALL ON DATABASE "{name}" TO {role}')
    c.close()
    admin_db = make_dsn(admin, dbname=name)
    owner = make_dsn(admin, dbname=name, user=role, password=pw)
    # PG 15+ no longer lets an ordinary role create in `public`; the services create their own `finance` schema.
    c = psycopg2.connect(admin_db)
    c.autocommit = True
    c.cursor().execute(f"GRANT ALL ON SCHEMA public TO {role}")
    c.close()
    admin_url = bool(urlsplit(admin).hostname)        # the raw-ledger tests parse a URL; pgserver's socket URI has no host
    env = dict(os.environ, FINANCE_PLAN_PG_TEST_DSN=owner, FINANCE_DERIVE_PG_TEST_DSN=owner, BOOKS_TEST_PG_DSN=owner, ASSETS_TEST_PG_DSN=owner, SHARES_TEST_PG_DSN=owner, PORTFOLIO_TEST_PG_DSN=owner,
               **({"ERI_TEST_FINANCE_PG_ADMIN_DSN": admin} if admin_url else {}))
    try:
        return subprocess.call([sys.executable, "-m", "pytest", "-q", "-ra", "--tb=short", "-p", "no:cacheprovider", *argv], cwd=SERVER, env=env)
    finally:
        try:
            c = psycopg2.connect(admin)
            c.autocommit = True
            c.cursor().execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            c.cursor().execute(f"DROP ROLE IF EXISTS {role}")
            c.close()
        except Exception as e:      # noqa: BLE001  the scratch server dies with the job anyway
            print("cleanup:", type(e).__name__, file=sys.stderr)
        if cleanup:
            try:
                cleanup[0].cleanup()
            finally:
                shutil.rmtree(cleanup[1], ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["tests", "--timeout=300"]))
