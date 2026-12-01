# SPDX-License-Identifier: AGPL-3.0-only
"""PgWikiIndex's SQL, executed for real, on SQLite (3.35+ for RETURNING): the same trick as
notes_sqlite_pg.py. The DDL of migration 0025 is translated (bigserial) and the cursor turns
`%s` into `?`; the statements are the ones production runs, so a wrong column list, parameter
order, ON CONFLICT or RETURNING fails here, offline. Postgres types and locking are left to the
migration rehearsal."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from wikilib.index import PgWikiIndex

MIGRATION = Path(__file__).resolve().parents[2] / "packages" / "brain_core" / "db" / "migrations" / "0025_wiki.sql"


def _ddl() -> str:
    sql = "\n".join(ln for ln in MIGRATION.read_text(encoding="utf-8").splitlines()
                    if not ln.lstrip().startswith("--"))
    return re.sub(r"\bbigserial PRIMARY KEY\b", "INTEGER PRIMARY KEY AUTOINCREMENT", sql)


class _Cur:
    def __init__(self, db):
        self.cur = db.cursor()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.cur.execute(sql.replace("%s", "?"), tuple(params))

    def fetchone(self):
        return self.cur.fetchone()

    def fetchall(self):
        return self.cur.fetchall()


class _Conn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _Cur(self.db)

    def commit(self):
        self.db.commit()

    def rollback(self):
        self.db.rollback()

    def close(self):
        pass


class SqlitePgWikiIndex(PgWikiIndex):
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript(_ddl())
        super().__init__(lambda: _Conn(self.db))
