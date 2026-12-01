#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for migration 0003_scope_grants. No live database required.

The migration is plain SQL, and the part that matters is not the DDL but the
two INSERT ... SELECT statements that carry today's visibility over into the
new table: get those wrong and the first day after the migration people either
lose access or gain it silently. So these tests actually *execute* the shipped
file, against an in-memory SQLite database seeded with a copy of the production
rows, and compare the resulting grants with the set computed independently by a
Python re-implementation of ``verify_mcp_token()``.

SQLite is not Postgres, so the file is passed through a deliberately tiny
translation layer (:func:`_to_sqlite`) that only rewrites the type name and the
``now()`` default. Everything load-bearing -- the joins, the WHERE clauses, the
CHECK constraints, the ``ON CONFLICT DO NOTHING`` -- is executed verbatim.

Run with:  python -m pytest test_grants.py
       or: python test_grants.py
"""

from __future__ import annotations

import re
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
MIGRATION_VERSION = "0003_scope_grants"
MIGRATION_PATH = MIGRATIONS_DIR / f"{MIGRATION_VERSION}.sql"


# ---------------------------------------------------------------------------
# Lo stato di produzione al 2026-07-28, letto in sola lettura dal database vivo
# ---------------------------------------------------------------------------
# brain_users: user_id, display_name, kind, is_primary, active
PROD_USERS = [
    ("bob", "Bob", "human", 0, 1),
    ("alice", "Alice", "human", 1, 1),
    ("family", "Alice and Bob as a household", "shared", 0, 1),
    ("helper", "Helper", "agent", 0, 1),
]
# brain_user_groups: user_id, shared_id
PROD_GROUPS = [
    ("bob", "family"),
    ("alice", "family"),
    ("helper", "family"),
]


# ---------------------------------------------------------------------------
# Schema minimo + traduzione Postgres -> SQLite
# ---------------------------------------------------------------------------
# Solo le due tabelle che la migrazione legge. I tipi sono quelli del baseline
# ridotti a ciò che SQLite capisce; le colonne che la migrazione non guarda
# (emails, persona_prompt, ...) sono omesse di proposito, così se un domani la
# migrazione iniziasse a leggerle il test fallirebbe invece di passare per caso.
PRELUDE = """
CREATE TABLE brain_users (
    user_id      text PRIMARY KEY,
    display_name text NOT NULL,
    kind         text NOT NULL DEFAULT 'human',
    is_primary   boolean NOT NULL DEFAULT 0,
    active       boolean NOT NULL DEFAULT 1
);
CREATE TABLE brain_user_groups (
    user_id   text NOT NULL REFERENCES brain_users (user_id) ON DELETE CASCADE,
    shared_id text NOT NULL REFERENCES brain_users (user_id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, shared_id)
);
"""


def _to_sqlite(sql: str) -> str:
    """Translate the Postgres migration into something SQLite can execute.

    Two substitutions only, both syntactic:

    * ``timestamp with time zone`` -> ``text`` (SQLite has no such type);
    * ``now()`` -> ``CURRENT_TIMESTAMP`` (SQLite has no ``now()``).

    Nothing else is touched. If a future edit to the migration introduces a
    construct SQLite cannot parse, this test fails loudly rather than skipping
    the check -- which is the intended behaviour.
    """
    sql = re.sub(r"timestamp with time zone", "text", sql, flags=re.I)
    sql = re.sub(r"\bnow\(\)", "CURRENT_TIMESTAMP", sql, flags=re.I)
    return sql


def _fresh_db(users=PROD_USERS, groups=PROD_GROUPS) -> sqlite3.Connection:
    """In-memory database seeded with *users* and *groups*, migration not run."""
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(PRELUDE)
    conn.executemany(
        "INSERT INTO brain_users (user_id, display_name, kind, is_primary, active) "
        "VALUES (?,?,?,?,?)",
        users,
    )
    conn.executemany("INSERT INTO brain_user_groups VALUES (?,?)", groups)
    conn.commit()
    return conn


def _apply_migration(conn: sqlite3.Connection) -> None:
    """Execute the shipped 0003 file against *conn*."""
    conn.executescript(_to_sqlite(MIGRATION_PATH.read_text(encoding="utf-8")))
    conn.commit()


def _grants(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    """Return {(subject, object, mode)} currently stored."""
    return {
        tuple(row)
        for row in conn.execute(
            "SELECT subject, object, mode FROM brain_scope_grants"
        )
    }


def _code_without_comments(sql: str) -> str:
    """Strip whole-line ``--`` comments, so prose does not trip the greps."""
    return "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )


# ---------------------------------------------------------------------------
# L'oracolo: verify_mcp_token() riscritto in Python, indipendentemente dall'SQL
# ---------------------------------------------------------------------------


def expected_grants(users, groups) -> set[tuple[str, str, str]]:
    """Recompute the expected grant set the way the *application* does today.

    ``member`` mirrors ``brain_user_groups`` one for one. ``reader`` mirrors the
    implicit agent visibility of ``verify_mcp_token()``: for every scope part,
    every active agent sharing a group with it is appended to ``allowed``, minus
    whatever ``allowed`` already holds (the part itself and its active shared
    scopes).

    This is written from the Python source, not from the SQL, on purpose: if it
    agreed with the migration by construction it would prove nothing.
    """
    by_id = {u[0]: {"kind": u[2], "active": bool(u[4])} for u in users}
    grp: dict[str, list[str]] = {}
    for uid, sid in groups:
        grp.setdefault(uid, []).append(sid)

    out: set[tuple[str, str, str]] = set()
    for uid, sid in groups:
        if uid != sid:
            out.add((uid, sid, "member"))

    for part in grp:
        # merge_scopes(part): l'utente stesso + i suoi scope condivisi attivi
        allowed = [part] + [
            s for s in grp.get(part, []) if by_id.get(s, {}).get("active")
        ]
        pgroups = set(grp.get(part, []))
        for agent, meta in by_id.items():
            if (
                meta["kind"] == "agent"
                and meta["active"]
                and agent not in allowed
                and set(grp.get(agent, [])) & pgroups
            ):
                allowed.append(agent)
                out.add((part, agent, "reader"))
    return out


# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------


class TestMigrationFile(unittest.TestCase):
    """Static checks on the shipped SQL: it must be safe to re-run and to read."""

    def setUp(self):
        self.sql = MIGRATION_PATH.read_text(encoding="utf-8")
        self.code = _code_without_comments(self.sql)

    def test_is_discovered_by_the_runner(self):
        versions = [m.version for m in migrate.discover_migrations(MIGRATIONS_DIR)]
        self.assertIn(MIGRATION_VERSION, versions)
        # e viene dopo il baseline
        self.assertLess(versions.index("0001_baseline"), versions.index(MIGRATION_VERSION))

    def test_ddl_is_idempotent(self):
        upper = self.code.upper()
        self.assertEqual(
            upper.count("CREATE TABLE"), upper.count("CREATE TABLE IF NOT EXISTS")
        )
        self.assertEqual(
            upper.count("CREATE INDEX"), upper.count("CREATE INDEX IF NOT EXISTS")
        )

    def test_every_insert_swallows_conflicts(self):
        upper = self.code.upper()
        self.assertGreaterEqual(upper.count("INSERT INTO"), 2)
        self.assertEqual(
            upper.count("INSERT INTO"), upper.count("ON CONFLICT DO NOTHING")
        )

    def test_no_destructive_statements(self):
        upper = self.code.upper()
        for forbidden in (
            "DROP TABLE", "DROP COLUMN", "DROP INDEX", "DELETE FROM",
            "TRUNCATE", "UPDATE ",
        ):
            self.assertNotIn(forbidden, upper, f"istruzione distruttiva: {forbidden}")

    def test_no_explicit_transaction_control(self):
        # Il runner avvolge già il file in una transazione (README, punto 3).
        upper = self.code.upper()
        for forbidden in ("BEGIN;", "COMMIT;", "ROLLBACK;"):
            self.assertNotIn(forbidden, upper)

    def test_brain_user_groups_is_only_read(self):
        """The safety net must survive: the file may SELECT it, never write it."""
        upper = self.code.upper()
        self.assertIn("BRAIN_USER_GROUPS", upper)  # la legge davvero
        for forbidden in (
            "INSERT INTO BRAIN_USER_GROUPS",
            "DROP TABLE IF EXISTS BRAIN_USER_GROUPS",
            "DROP TABLE BRAIN_USER_GROUPS",
            "ALTER TABLE BRAIN_USER_GROUPS",
        ):
            self.assertNotIn(forbidden, upper)

    def test_documents_that_dropping_the_old_table_is_a_later_migration(self):
        self.assertIn("brain_user_groups", self.sql)
        # Il testo può andare a capo (e riprendere con `-- `), quindi si
        # normalizzano gli a-capo prima di cercarlo.
        prose = re.sub(r"\s*\n--\s*", " ", self.sql)
        self.assertRegex(prose, r"(?i)migrazione\s+successiva")


class TestBackfillOnProductionData(unittest.TestCase):
    """The important one: does the carry-over reproduce today's visibility?"""

    def test_produces_exactly_the_expected_grants(self):
        conn = _fresh_db()
        _apply_migration(conn)
        self.assertEqual(_grants(conn), expected_grants(PROD_USERS, PROD_GROUPS))

    def test_the_expected_set_is_the_one_we_think_it_is(self):
        # Scritto a mano, per far fallire il test anche se l'oracolo sbagliasse:
        # tre appartenenze + i due soli grant di lettura verso l'agente.
        conn = _fresh_db()
        _apply_migration(conn)
        self.assertEqual(
            _grants(conn),
            {
                ("bob", "family", "member"),
                ("alice", "family", "member"),
                ("helper", "family", "member"),
                ("bob", "helper", "reader"),
                ("alice", "helper", "reader"),
            },
        )

    def test_family_gets_no_reader_grant(self):
        """`family` belongs to no group, so today it does not see the agent."""
        conn = _fresh_db()
        _apply_migration(conn)
        self.assertEqual(
            [g for g in _grants(conn) if g[0] == "family"], []
        )

    def test_the_agent_gets_no_self_grant(self):
        conn = _fresh_db()
        _apply_migration(conn)
        self.assertFalse([g for g in _grants(conn) if g[0] == g[1]])

    def test_brain_user_groups_is_left_untouched(self):
        conn = _fresh_db()
        _apply_migration(conn)
        rows = sorted(
            tuple(r) for r in conn.execute("SELECT user_id, shared_id FROM brain_user_groups")
        )
        self.assertEqual(rows, sorted(PROD_GROUPS))

    def test_granted_by_records_the_provenance(self):
        conn = _fresh_db()
        _apply_migration(conn)
        sources = {
            row[0] for row in conn.execute("SELECT granted_by FROM brain_scope_grants")
        }
        self.assertEqual(sources, {f"migration:{MIGRATION_VERSION}"})


class TestIdempotence(unittest.TestCase):
    """Re-running the file must be a no-op, rows and timestamps alike."""

    def test_second_run_changes_nothing(self):
        conn = _fresh_db()
        _apply_migration(conn)
        first = sorted(
            tuple(r)
            for r in conn.execute(
                "SELECT subject, object, mode, granted_by, created_at "
                "FROM brain_scope_grants"
            )
        )
        _apply_migration(conn)
        _apply_migration(conn)
        second = sorted(
            tuple(r)
            for r in conn.execute(
                "SELECT subject, object, mode, granted_by, created_at "
                "FROM brain_scope_grants"
            )
        )
        self.assertEqual(first, second)

    def test_second_run_does_not_resurrect_a_revoked_grant(self):
        # Un grant tolto a mano dopo la migrazione non deve tornare al rerun...
        conn = _fresh_db()
        _apply_migration(conn)
        conn.execute(
            "DELETE FROM brain_scope_grants WHERE subject='bob' AND object='helper'"
        )
        conn.commit()
        _apply_migration(conn)
        # ...ma la migrazione è un travaso, non un riconciliatore: la ricrea,
        # perché brain_user_groups la implica ancora. Il test fissa il
        # comportamento atteso, che è questo, non l'opposto.
        self.assertIn(("bob", "helper", "reader"), _grants(conn))


class TestConstraints(unittest.TestCase):
    """The guarantees the table is supposed to enforce."""

    def setUp(self):
        self.conn = _fresh_db()
        _apply_migration(self.conn)

    def _insert(self, subject, object_, mode, granted_by="test"):
        self.conn.execute(
            "INSERT INTO brain_scope_grants (subject, object, mode, granted_by) "
            "VALUES (?,?,?,?)",
            (subject, object_, mode, granted_by),
        )

    def test_self_grant_is_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert("alice", "alice", "reader")

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert("alice", "bob", "owner")

    def test_unknown_user_is_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert("nessuno", "helper", "reader")
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert("alice", "nessuno", "reader")

    def test_same_pair_can_hold_two_modes(self):
        # È il motivo per cui `mode` sta nella chiave primaria.
        self._insert("alice", "bob", "reader")
        self._insert("alice", "bob", "member")
        self.assertIn(("alice", "bob", "reader"), _grants(self.conn))
        self.assertIn(("alice", "bob", "member"), _grants(self.conn))

    def test_duplicate_grant_is_rejected(self):
        self._insert("alice", "bob", "reader")
        with self.assertRaises(sqlite3.IntegrityError):
            self._insert("alice", "bob", "reader")

    def test_deleting_a_user_removes_its_grants(self):
        self.conn.execute("DELETE FROM brain_user_groups WHERE user_id='bob'")
        self.conn.execute("DELETE FROM brain_users WHERE user_id='bob'")
        self.conn.commit()
        self.assertFalse([g for g in _grants(self.conn) if "bob" in (g[0], g[1])])

    def test_a_cycle_is_allowed(self):
        # Condivisione reciproca: deliberatamente non vietata (vedi 0003).
        self._insert("alice", "bob", "reader")
        self._insert("bob", "alice", "reader")
        self.assertIn(("bob", "alice", "reader"), _grants(self.conn))


class TestOtherTopologies(unittest.TestCase):
    """The derivation must follow verify_mcp_token() on shapes we do not have yet."""

    def _run(self, users, groups):
        conn = _fresh_db(users, groups)
        _apply_migration(conn)
        got = _grants(conn)
        self.assertEqual(got, expected_grants(users, groups))
        return got

    def test_inactive_agent_yields_no_reader_grant(self):
        users = [
            ("alice", "Alice", "human", 1, 1),
            ("family", "Family", "shared", 0, 1),
            ("helper", "Helper", "agent", 0, 0),  # spento
        ]
        groups = [("alice", "family"), ("helper", "family")]
        got = self._run(users, groups)
        self.assertFalse([g for g in got if g[2] == "reader"])

    def test_agent_in_a_private_group_is_visible_to_one_person_only(self):
        # È il caso che oggi non si può esprimere; qui si verifica soltanto che
        # la derivazione lo tratti correttamente se i gruppi lo permettessero.
        users = [
            ("alice", "Alice", "human", 1, 1),
            ("bob", "Bob", "human", 0, 1),
            ("family", "Family", "shared", 0, 1),
            ("lab", "Lab", "shared", 0, 1),
            ("helper", "Helper", "agent", 0, 1),
        ]
        groups = [
            ("alice", "family"), ("bob", "family"),
            ("alice", "lab"), ("helper", "lab"),
        ]
        got = self._run(users, groups)
        self.assertIn(("alice", "helper", "reader"), got)
        self.assertNotIn(("bob", "helper", "reader"), got)

    def test_two_agents_are_both_carried_over(self):
        users = [
            ("alice", "Alice", "human", 1, 1),
            ("family", "Family", "shared", 0, 1),
            ("helper", "Helper", "agent", 0, 1),
            ("watson", "Watson", "agent", 0, 1),
        ]
        groups = [("alice", "family"), ("helper", "family"), ("watson", "family")]
        got = self._run(users, groups)
        self.assertIn(("alice", "helper", "reader"), got)
        self.assertIn(("alice", "watson", "reader"), got)
        # Gli agenti si vedono fra loro anche oggi: condividono `family`.
        self.assertIn(("helper", "watson", "reader"), got)

    def test_a_user_with_no_group_gets_nothing(self):
        users = [
            ("alice", "Alice", "human", 1, 1),
            ("solo", "Solo", "human", 0, 1),
            ("family", "Family", "shared", 0, 1),
            ("helper", "Helper", "agent", 0, 1),
        ]
        groups = [("alice", "family"), ("helper", "family")]
        got = self._run(users, groups)
        self.assertFalse([g for g in got if g[0] == "solo"])

    def test_no_groups_at_all_produces_no_grants(self):
        users = [("alice", "Alice", "human", 1, 1)]
        self.assertEqual(self._run(users, []), set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
