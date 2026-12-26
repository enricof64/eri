# SPDX-License-Identifier: MPL-2.0
"""ERI Finance on a REAL Postgres: the fixtures of the `finance_realdb` lane.

`finance_db` gives a new empty database and the DSN of a NON-superuser owner role: the finance store refuses a superuser (that refusal is
itself tested), so the schema, the stores and the routes are exercised the way production runs them. The database and the role are dropped
at the end. Nothing here reads real data: the people (carol, dave) and the money are invented.

The finance service is imported from integrations/portfolio-tracker/server; it needs `psycopg` (3), unlike the core's tests which use psycopg2."""
from __future__ import annotations

import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "integrations" / "portfolio-tracker" / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))


@dataclass
class FinanceDb:
    owner_dsn: str       # the schema owner: NOT a superuser
    admin_dsn: str       # the superuser of the scratch server, on the same database (for what the app role must be refused)


@pytest.fixture
def finance_db(pg_server):
    pytest.importorskip("psycopg", reason="psycopg 3 is needed by the finance stores")
    import psycopg2
    from psycopg2.extensions import make_dsn
    name, admin_dsn = pg_server.create_database()
    role, pw = "fin_" + secrets.token_hex(4), secrets.token_hex(8)
    c = psycopg2.connect(pg_server.admin_dsn)
    c.autocommit = True
    try:
        c.cursor().execute(f"CREATE ROLE {role} LOGIN PASSWORD '{pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
        c.cursor().execute(f'GRANT ALL ON DATABASE "{name}" TO {role}')
    finally:
        c.close()
    try:
        yield FinanceDb(owner_dsn=make_dsn(admin_dsn, user=role, password=pw), admin_dsn=admin_dsn)
    finally:
        pg_server.drop_database(name)
        c = psycopg2.connect(pg_server.admin_dsn)
        c.autocommit = True
        try:
            c.cursor().execute(f"DROP ROLE IF EXISTS {role}")
        finally:
            c.close()
