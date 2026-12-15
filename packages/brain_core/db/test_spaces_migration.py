#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Unit tests for migration 0006_spaces and its rollback. No live database.

Two kinds of checks:

* **Static**, on the shipped text: additive only (no DROP/DELETE/TRUNCATE/
  UPDATE, no ALTER of an existing column, new columns nullable or defaulted),
  idempotent (IF NOT EXISTS / ON CONFLICT everywhere), and the rollback file
  removes every object the migration creates and nothing that predates it.
* **Executed**, like test_grants.py: the CREATE TABLE / CREATE INDEX / INSERT
  statements of the file run against an in-memory SQLite database seeded with
  rows shaped like the reference install (2 people, 1 admin, a household group,
  an agent). Only type names and a few functions are translated; the joins,
  the WHERE clauses, the CHECKs, the foreign keys and the ON CONFLICT clauses
  run verbatim. The DO block and the two ALTER TABLE on existing tables are
  Postgres-only and are covered by the static checks and by the rehearsal on a
  copy of the production schema (scripts/db-migration-rehearsal.sh).

Run with:  python -m pytest test_spaces_migration.py
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import migrate  # noqa: E402

HERE = Path(__file__).resolve().parent
UP = HERE / "migrations" / "0006_spaces.sql"
DOWN = HERE / "rollback" / "0006_spaces.sql"

NEW_TABLES = ("brain_spaces", "brain_space_members", "brain_projects",
              "brain_project_links", "brain_project_members", "brain_space_audit")


def _code(sql: str) -> str:
    """SQL without comment lines and trailing comments."""
    out = []
    for line in sql.splitlines():
        if line.lstrip().startswith("--"):
            continue
        out.append(re.sub(r"\s--\s.*$", "", line))
    return "\n".join(out)


def _statements(sql: str) -> list[str]:
    code = re.sub(r"DO \$\$.*?END \$\$;", "", _code(sql), flags=re.S)
    return [s.strip() for s in code.split(";") if s.strip()]


# ---------------------------------------------------------------------------
# Static checks
# ---------------------------------------------------------------------------


class TestStatic(unittest.TestCase):
    def setUp(self):
        self.up = UP.read_text(encoding="utf-8")
        self.code = _code(self.up)
        self.down = DOWN.read_text(encoding="utf-8")

    def test_discovered_in_order_and_rollback_is_not(self):
        versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
        self.assertIn("0006_spaces", versions)
        self.assertNotIn("rollback", " ".join(versions))

    def test_additive_only(self):
        upper = self.code.upper()
        for forbidden in ("DROP ", "DELETE FROM", "TRUNCATE", "UPDATE ", "ALTER COLUMN",
                          "RENAME", "ALTER TYPE"):
            self.assertNotIn(forbidden, upper, forbidden)

    def test_idempotent(self):
        c = self.code
        self.assertEqual(c.count("CREATE TABLE"), c.count("CREATE TABLE IF NOT EXISTS"))
        self.assertEqual(c.count("CREATE INDEX"), c.count("CREATE INDEX IF NOT EXISTS"))
        self.assertEqual(c.count("CREATE UNIQUE INDEX"),
                         c.count("CREATE UNIQUE INDEX IF NOT EXISTS"))
        self.assertEqual(c.count("ADD COLUMN"), c.count("ADD COLUMN IF NOT EXISTS"))
        # Every ADD CONSTRAINT on an existing table is guarded by pg_constraint.
        self.assertEqual(c.count("ADD CONSTRAINT"), c.count("FROM pg_constraint"))
        self.assertEqual(c.count("INSERT INTO"), c.count("ON CONFLICT"))
        self.assertNotRegex(c.upper(), r"\bBEGIN;|\bCOMMIT\b")   # the runner owns the tx

    def test_new_columns_on_existing_tables_are_safe_for_old_images(self):
        adds = re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+) ([^;]+);", self.code)
        self.assertEqual({(t, c) for t, c, _ in adds},
                         {("mcp_tokens", "space_id"), ("brain_users", "account_type")})
        for table, col, rest in adds:
            # nullable, or NOT NULL with a constant default (old INSERTs omit it)
            if "NOT NULL" in rest.upper():
                self.assertRegex(rest, r"DEFAULT '[a-z]+'", (table, col))

    def test_only_new_tables_are_created(self):
        created = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", self.code)
        self.assertEqual(set(created), set(NEW_TABLES) | {"brain_settings"})

    def test_brain_settings_matches_mem0_api(self):
        """The copy here must be byte-for-byte the shape eri-brain-api creates, or
        whichever runs first decides the schema."""
        # eri-brain-api creates it in brain_api/identity.py (the user registry tables)
        server = (HERE.parents[2] / "eri-brain-api" / "brain_api" / "identity.py").read_text(encoding="utf-8")
        m = re.search(r"CREATE TABLE IF NOT EXISTS brain_settings \((.*?)\);", server, re.S)
        mine = re.search(r"CREATE TABLE IF NOT EXISTS brain_settings \((.*?)\);", self.code, re.S)
        norm = lambda s: re.sub(r"\s+", " ", s.lower()).strip()  # noqa: E731
        self.assertEqual(norm(m.group(1)), norm(mine.group(1)))

    def test_rollback_undoes_everything_and_nothing_more(self):
        down = _code(self.down)
        for t in NEW_TABLES:
            self.assertIn(f"DROP TABLE IF EXISTS {t};", down)
        self.assertNotIn("DROP TABLE IF EXISTS brain_settings", down)   # predates 0006
        self.assertIn("DROP COLUMN IF EXISTS account_type", down)
        self.assertIn("DROP COLUMN IF EXISTS space_id", down)
        self.assertIn("brain_users_account_type_chk", down)
        self.assertIn("DELETE FROM brain_settings WHERE key LIKE 'spaces.%'", down)
        self.assertIn("DELETE FROM schema_migrations WHERE version = '0006_spaces'", down)
        # Children before parents (foreign keys).
        order = [down.index(f"DROP TABLE IF EXISTS {t};") for t in
                 ("brain_project_members", "brain_project_links", "brain_projects",
                  "brain_space_members", "brain_spaces")]
        self.assertEqual(order, sorted(order))

    def test_no_personal_data(self):
        for text in (self.up, self.down):
            self.assertNotRegex(text, r"@[a-z0-9-]+\.[a-z]{2,}")


# ---------------------------------------------------------------------------
# Executed on SQLite
# ---------------------------------------------------------------------------

_PRE = """
CREATE TABLE brain_users (
    user_id text PRIMARY KEY, display_name text NOT NULL,
    kind text NOT NULL DEFAULT 'human', is_primary integer NOT NULL DEFAULT 0,
    active integer NOT NULL DEFAULT 1, is_admin integer NOT NULL DEFAULT 0,
    owner_id text);
CREATE TABLE mcp_tokens (id integer PRIMARY KEY, name text NOT NULL);
"""

# user_id, display_name, kind, is_primary, active, is_admin, owner_id
REFERENCE_USERS = [
    ("alice", "Alice", "human", 1, 1, 1, None),
    ("bob", "Bob", "human", 0, 1, 0, None),
    ("family", "Household", "shared", 0, 1, 0, None),
    ("assistant", "Assistant", "agent", 0, 1, 0, None),
    ("carol", "Carol", "human", 0, 0, 0, None),        # deactivated: no space
]


def _to_sqlite(stmt: str) -> str:
    s = stmt
    s = re.sub(r"\bjsonb\b", "text", s)
    s = re.sub(r"\btimestamptz\b", "text", s)
    s = re.sub(r"\bbigserial\b", "integer", s)
    s = s.replace("now()", "CURRENT_TIMESTAMP")
    s = s.replace("jsonb_build_object(", "json_object(")
    s = s.replace("bool_and(", "min(")
    s = re.sub(r"DESC\)", ")", s)
    return s


def _apply_up(db: sqlite3.Connection) -> None:
    for stmt in _statements(UP.read_text(encoding="utf-8")):
        if stmt.upper().startswith("ALTER TABLE"):
            continue            # Postgres-only, see module docstring
        db.execute(_to_sqlite(stmt))


def _fresh(users=REFERENCE_USERS) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(_PRE)
    db.executemany("INSERT INTO brain_users VALUES (?,?,?,?,?,?,?)", users)
    return db


class TestExecuted(unittest.TestCase):
    def test_backfill_one_personal_space_per_active_person(self):
        db = _fresh()
        _apply_up(db)
        spaces = db.execute("SELECT id, kind, scope_id FROM brain_spaces ORDER BY id").fetchall()
        self.assertEqual(spaces, [("personal:alice", "personal", "alice"),
                                  ("personal:bob", "personal", "bob")])
        members = db.execute("SELECT space_id, user_id, role, project_scope "
                             "FROM brain_space_members ORDER BY 1").fetchall()
        self.assertEqual(members, [("personal:alice", "alice", "owner", "all"),
                                   ("personal:bob", "bob", "owner", "all")])
        for t in ("brain_projects", "brain_project_links", "brain_project_members",
                  "brain_space_audit"):
            self.assertEqual(db.execute(f"SELECT count(*) FROM {t}").fetchone()[0], 0, t)

    def test_second_run_is_a_no_op(self):
        db = _fresh()
        _apply_up(db)
        before = db.execute("SELECT * FROM brain_spaces ORDER BY id").fetchall()
        settings = db.execute("SELECT * FROM brain_settings").fetchall()
        _apply_up(db)
        self.assertEqual(db.execute("SELECT * FROM brain_spaces ORDER BY id").fetchall(), before)
        self.assertEqual(db.execute("SELECT * FROM brain_settings").fetchall(), settings)
        self.assertEqual(db.execute("SELECT count(*) FROM brain_space_members").fetchone()[0], 2)

    def _admin_read_all(self, users):
        db = _fresh(users)
        _apply_up(db)
        (value,) = db.execute("SELECT value FROM brain_settings "
                              "WHERE key = 'spaces.admin_read_all'").fetchone()
        return json.loads(value)

    def test_admin_read_all_on_for_a_single_owner_install(self):
        v = self._admin_read_all(REFERENCE_USERS)
        self.assertEqual(v["value"], 1)                 # SQLite true; Postgres jsonb true
        self.assertEqual(v["source"], "migration:0006_spaces")

    def test_admin_read_all_off_with_two_admins_or_none(self):
        two = [u if u[0] != "bob" else ("bob", "Bob", "human", 0, 1, 1, None)
               for u in REFERENCE_USERS]
        self.assertEqual(self._admin_read_all(two)["value"], 0)
        none = [u if u[0] != "alice" else ("alice", "Alice", "human", 1, 1, 0, None)
                for u in REFERENCE_USERS]
        self.assertEqual(self._admin_read_all(none)["value"], 0)
        agent = [("bot", "Bot", "agent", 0, 1, 1, None)] + none
        self.assertEqual(self._admin_read_all(agent)["value"], 0)

    def test_existing_setting_is_never_overwritten(self):
        db = _fresh()
        db.execute("CREATE TABLE brain_settings (key text PRIMARY KEY, value text NOT NULL "
                   "DEFAULT '{}', updated_at text NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        db.execute("INSERT INTO brain_settings(key, value) VALUES "
                   "('spaces.admin_read_all', '{\"value\": false}'), ('instance', '{}')")
        _apply_up(db)
        rows = dict(db.execute("SELECT key, value FROM brain_settings").fetchall())
        self.assertEqual(json.loads(rows["spaces.admin_read_all"]), {"value": False})
        self.assertEqual(rows["instance"], "{}")

    def test_constraints(self):
        db = _fresh()
        _apply_up(db)
        bad = [
            # personal id must match its scope
            "INSERT INTO brain_spaces(id, kind, scope_id, name) VALUES ('personal:bob','personal','family','x')",
            # work ids are ws_…
            "INSERT INTO brain_spaces(id, kind, scope_id, name) VALUES ('wsX','work','family','x')",
            "INSERT INTO brain_spaces(id, kind, scope_id, name) VALUES ('ws_1','team','family','x')",
            # a second space on the same scope
            "INSERT INTO brain_spaces(id, kind, scope_id, name) VALUES ('ws_1','work','alice','x')",
            # unknown scope (FK)
            "INSERT INTO brain_spaces(id, kind, scope_id, name) VALUES ('ws_1','work','nobody','x')",
            # guests are always project-scoped
            "INSERT INTO brain_space_members(space_id, user_id, role) VALUES ('personal:alice','bob','guest')",
            "INSERT INTO brain_space_members(space_id, user_id, role) VALUES ('personal:alice','bob','root')",
        ]
        for sql in bad:
            with self.assertRaises(sqlite3.IntegrityError, msg=sql):
                db.execute(sql)
        db.execute("INSERT INTO brain_users(user_id, display_name, kind) VALUES ('w-aaaaaaaa','Lavoro','work')")
        db.execute("INSERT INTO brain_spaces(id, kind, scope_id, name, slug) "
                   "VALUES ('ws_1','work','w-aaaaaaaa','Lavoro','lavoro')")
        db.execute("INSERT INTO brain_space_members(space_id, user_id, role, project_scope) "
                   "VALUES ('ws_1','bob','guest','selected')")
        db.execute("INSERT INTO brain_projects(id, space_id, slug, name) VALUES ('pr_1','ws_1','acme','Acme')")
        with self.assertRaises(sqlite3.IntegrityError):   # slug unique per space
            db.execute("INSERT INTO brain_projects(id, space_id, slug, name) VALUES ('pr_2','ws_1','acme','Acme')")
        with self.assertRaises(sqlite3.IntegrityError):   # a mirror needs role mirror
            db.execute("INSERT INTO brain_project_links(project_id, kind, ref, role, mirror_of) "
                       "VALUES ('pr_1','repo','https://forge.example/acme','primary','x')")
        # A project without any attachment is valid (§2.4).
        self.assertEqual(db.execute("SELECT count(*) FROM brain_project_links").fetchone()[0], 0)

    def test_deleting_a_person_still_works_for_old_images(self):
        db = _fresh()
        _apply_up(db)
        db.execute("DELETE FROM brain_users WHERE user_id = 'bob'")
        self.assertEqual(db.execute("SELECT id FROM brain_spaces").fetchall(),
                         [("personal:alice",)])
        self.assertEqual(db.execute("SELECT count(*) FROM brain_space_members").fetchone()[0], 1)

    def test_rollback_restores_the_previous_table_set(self):
        db = _fresh()
        db.execute("CREATE TABLE schema_migrations (version text PRIMARY KEY, checksum text)")
        db.execute("CREATE TABLE brain_settings (key text PRIMARY KEY, value text NOT NULL "
                   "DEFAULT '{}', updated_at text)")
        db.execute("INSERT INTO brain_settings(key, value) VALUES ('instance', '{}')")
        tables = lambda: {r[0] for r in db.execute(  # noqa: E731
            "SELECT name FROM sqlite_master WHERE type='table'")}
        before = tables()
        _apply_up(db)
        db.execute("INSERT INTO schema_migrations VALUES ('0006_spaces', 'x')")
        self.assertTrue(set(NEW_TABLES) <= tables())
        for stmt in _statements(DOWN.read_text(encoding="utf-8")):
            if stmt.upper().startswith("ALTER TABLE"):
                continue        # the two columns do not exist in this SQLite copy
            db.execute(stmt)
        self.assertEqual(tables(), before)
        self.assertEqual(db.execute("SELECT key FROM brain_settings").fetchall(), [("instance",)])
        self.assertEqual(db.execute("SELECT count(*) FROM schema_migrations").fetchone()[0], 0)
        _apply_up(db)           # and it applies again cleanly
        self.assertEqual(db.execute("SELECT count(*) FROM brain_spaces").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
