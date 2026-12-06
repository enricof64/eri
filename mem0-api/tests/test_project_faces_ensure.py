# SPDX-License-Identifier: AGPL-3.0-only
"""Startup bootstrap of migration 0029 (project faces): applied once, idempotent,
waits for brain_projects. Offline: a scripted cursor, no Postgres."""
from __future__ import annotations

import project_faces as pf


class Cur:
    def __init__(self, conn):
        self.c = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=()):
        self.c.sql.append(sql)
        s = sql.strip()
        if s.startswith("SELECT") and "brain_project_faces" in s:
            self.row = (self.c.present,)
        elif "brain_projects'" in s:
            self.row = (self.c.projects,)
        elif "schema_migrations')" in s:
            self.row = (True,)
        else:
            self.row = None

    def fetchone(self):
        return self.row


class Conn:
    def __init__(self, present=False, projects=True):
        self.present, self.projects = present, projects
        self.sql, self.commits, self.closed = [], 0, False

    def cursor(self):
        return Cur(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def test_present_is_a_noop():
    c = Conn(present=True)
    assert pf.ensure_project_faces(lambda: c, log=lambda *_: None) == "present"
    assert c.commits == 0 and c.closed


def test_waits_for_projects_table():
    c = Conn(projects=False)
    assert pf.ensure_project_faces(lambda: c, log=lambda *_: None) == "waiting"
    assert c.commits == 0


def test_applies_migration_and_records_it():
    c = Conn()
    assert pf.ensure_project_faces(lambda: c, log=lambda *_: None) == "applied"
    assert c.commits == 1
    assert any("CREATE TABLE IF NOT EXISTS brain_project_faces" in q for q in c.sql)
    assert any("INSERT INTO schema_migrations" in q for q in c.sql)


def test_migration_file_is_found_and_cascades():
    sql = pf.migration_path().read_text(encoding="utf-8")
    assert sql.count("REFERENCES brain_projects(id) ON DELETE CASCADE,") == 2
