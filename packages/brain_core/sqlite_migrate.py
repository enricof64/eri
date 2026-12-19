# SPDX-License-Identifier: MPL-2.0
"""Versioned migrations for the small per-feature SQLite files (stdlib only).

One runner for every store that is a file of its own. The schema version of a
file is SQLite's own `PRAGMA user_version` (no extra table, so a store that
already used the hand-rolled `user_version` loop keeps its numbers).

    MIGRATIONS = [
        Migration(1, "base", sql="CREATE TABLE IF NOT EXISTS t (...)"),
        Migration(2, "t_note", fn=lambda c: add_column(c, "t", "note", "TEXT")),
    ]
    EXPECT = {"t": ("id", "note")}
    conn = sqlite3.connect(path)
    migrate(conn, MIGRATIONS, expect=EXPECT)

Guarantees:
- ordered, numbered migrations; versions strictly increasing from 1;
- idempotent: a file at the latest version costs one PRAGMA, nothing else;
- transactional: the pending migrations, the `expect` check and the new
  `user_version` are one `BEGIN IMMEDIATE` transaction. Any failure rolls the
  file back to exactly what it was (SQLite DDL is transactional);
- race-safe: the version is read again once the write lock is held, so two
  processes opening the same fresh file apply each migration once;
- retrocompatible: a file with `user_version = 0` that already has tables is a
  store from before this runner. Its migrations run in order and must be
  idempotent (`CREATE ... IF NOT EXISTS`, `add_column`, or an `applied`
  predicate that says "already there"). The result is checked against
  `expect`; only if the shape is the one the code needs is the version
  written, otherwise `SchemaMismatch` and the file is untouched.
- a file NEWER than the code (an image rollback) is opened as is, with a
  warning in the log: refusing would take the service down for a rollback.

Rules for adding a migration: never edit a released one, add the next number;
SQL must run on SQLite >= 3.35.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Mapping, Optional

log = logging.getLogger("brain_core.sqlite_migrate")


class SchemaMismatch(RuntimeError):
    """The file does not have the shape the code needs and the migrations cannot fix it."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: Optional[str] = None                                   # one or more statements (triggers allowed)
    fn: Optional[Callable[[sqlite3.Connection], None]] = None   # alternative to `sql`
    # For a pre-runner file only: True when this step's effect is already in the file, so it is skipped.
    applied: Optional[Callable[[sqlite3.Connection], bool]] = None


def has_table(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return column in columns(conn, table)


def add_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> bool:
    """`ALTER TABLE ... ADD COLUMN`, only if the column is missing. True if it added it."""
    if has_column(conn, table, column):
        return False
    conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {decl}')
    return True


def current_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def split_statements(script: str) -> List[str]:
    """Split a script on complete statements (a trigger body keeps its inner semicolons)."""
    out: List[str] = []
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip().rstrip(";").strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip().rstrip(";").strip():
        out.append(buf.strip())
    return out


def _user_tables(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0]


def _check_expect(conn: sqlite3.Connection, expect: Mapping[str, Iterable[str]]) -> None:
    for table, cols in expect.items():
        if not has_table(conn, table):
            raise SchemaMismatch(f"table '{table}' is missing")
        have = set(columns(conn, table))
        missing = [c for c in cols if c not in have]
        if missing:
            raise SchemaMismatch(f"table '{table}' lacks column(s) {', '.join(missing)}")


def migrate(conn: sqlite3.Connection, migrations: List[Migration],
            expect: Optional[Mapping[str, Iterable[str]]] = None) -> List[int]:
    """Apply the missing migrations; return the versions applied (empty when up to date)."""
    versions = [m.version for m in migrations]
    if versions != list(range(1, len(versions) + 1)):
        raise ValueError("migrations must be numbered 1..N without gaps")
    latest = versions[-1] if versions else 0
    ver = current_version(conn)
    if ver >= latest:
        if ver > latest:
            log.warning("sqlite schema version %s is newer than this code (%s): opened as is", ver, latest)
        return []
    if conn.in_transaction:
        conn.commit()
    applied: List[int] = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        ver = current_version(conn)              # another process may have migrated while we waited
        legacy = ver == 0 and _user_tables(conn) > 0
        for m in migrations:
            if m.version <= ver:
                continue
            if legacy and m.applied is not None and m.applied(conn):
                pass
            elif m.fn is not None:
                m.fn(conn)
            elif m.sql is not None:
                for stmt in split_statements(m.sql):
                    conn.execute(stmt)
            else:
                raise ValueError(f"migration {m.version} has neither sql nor fn")
            applied.append(m.version)
        if applied:
            if expect:
                _check_expect(conn, expect)
            conn.execute(f"PRAGMA user_version = {int(latest)}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    if legacy:
        log.info("sqlite store adopted by the runner at version %s", latest)
    return applied
