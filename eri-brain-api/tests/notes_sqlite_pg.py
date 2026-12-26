# SPDX-License-Identifier: MPL-2.0
"""PgNoteStore's SQL, executed for real, on SQLite (3.35+ for RETURNING).

Not Postgres: the DDL of migration 0014 is translated (bigserial, bytea) and the
cursor turns `%s` into `?`. The statements themselves are the ones production
runs, so a typo in a column list, a wrong parameter order, an ON CONFLICT or a
RETURNING that does not return fails here, offline. What it cannot prove
(Postgres types, locking) is left to tests/pg_notes_check.py on the rehearsal DB.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any, Dict

import notes_store as ns

MIGRATION = Path(__file__).resolve().parents[2] / "packages" / "brain_core" / "db" / "migrations" / "0014_notes.sql"


def _ddl() -> str:
    sql = "\n".join(ln for ln in MIGRATION.read_text(encoding="utf-8").splitlines()
                    if not ln.lstrip().startswith("--"))
    sql = re.sub(r"\bbigserial PRIMARY KEY\b", "INTEGER PRIMARY KEY AUTOINCREMENT", sql)
    # 0041 widens the CHECK on `brain_notes_backend.backend` (ALTER ... DROP CONSTRAINT is not SQLite): mirror it here
    old = "CHECK (backend IN ('internal', 'nextcloud'))"
    assert old in sql
    sql = sql.replace(old, "CHECK (backend IN ('internal', 'nextcloud', 'files'))")
    return sql.replace("bytea", "BLOB")


class _Cur:
    def __init__(self, db):
        self.db, self.cur = db, db.cursor()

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

    @property
    def rowcount(self):
        return self.cur.rowcount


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
        pass                                   # one in-memory database for the whole test


class SqlitePgNoteStore(ns.PgNoteStore):
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(_ddl())
        super().__init__(lambda: _Conn(self.db))

    @property
    def rows(self) -> Dict[int, Dict[str, Any]]:
        cur = self.db.execute(f"SELECT {ns._ROW} FROM brain_notes ORDER BY id")
        return {int(r[0]): ns._row(r) for r in cur.fetchall()}

    @property
    def files(self):
        return {(int(r[0]), r[1]): r for r in self.db.execute("SELECT note_id, name FROM brain_note_files")}
