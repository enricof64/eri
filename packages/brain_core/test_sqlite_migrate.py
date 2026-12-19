# SPDX-License-Identifier: MPL-2.0
import sqlite3
import threading

import pytest

from brain_core import sqlite_migrate as sm
from brain_core.sqlite_migrate import Migration, SchemaMismatch, migrate


def _conn(path):
    return sqlite3.connect(path, timeout=5)


M = [
    Migration(1, "base", sql="CREATE TABLE IF NOT EXISTS t (id TEXT PRIMARY KEY);\n"
                             "CREATE TRIGGER IF NOT EXISTS t_ai AFTER INSERT ON t BEGIN\n"
                             "  UPDATE t SET id = id WHERE id = new.id;\nEND;"),
    Migration(2, "note", fn=lambda c: sm.add_column(c, "t", "note", "TEXT")),
]
EXP = {"t": ("id", "note")}


def test_fresh_file_gets_every_migration_and_version(tmp_path):
    c = _conn(tmp_path / "a.sqlite")
    assert migrate(c, M, EXP) == [1, 2]
    assert sm.current_version(c) == 2
    c.execute("INSERT INTO t(id, note) VALUES ('x','y')")   # trigger with inner ';' parsed whole


def test_idempotent(tmp_path):
    c = _conn(tmp_path / "a.sqlite")
    migrate(c, M, EXP)
    assert migrate(c, M, EXP) == []
    assert sm.current_version(c) == 2


def test_legacy_file_without_version_is_adopted(tmp_path):
    p = tmp_path / "old.sqlite"
    c = _conn(p)
    c.execute("CREATE TABLE t (id TEXT PRIMARY KEY)")
    c.execute("INSERT INTO t VALUES ('keep')")
    c.commit()
    assert sm.current_version(c) == 0
    migrate(c, M, EXP)
    assert sm.current_version(c) == 2
    assert c.execute("SELECT id FROM t").fetchall() == [("keep",)]


def test_legacy_file_already_at_final_shape_is_adopted_unchanged(tmp_path):
    c = _conn(tmp_path / "old.sqlite")
    c.execute("CREATE TABLE t (id TEXT PRIMARY KEY, note TEXT)")
    c.commit()
    migrate(c, M, EXP)
    assert sm.current_version(c) == 2


def test_failure_rolls_everything_back_and_leaves_version_zero(tmp_path):
    c = _conn(tmp_path / "a.sqlite")
    bad = M + [Migration(3, "boom", sql="CREATE TABLE u (a); SELECT * FROM nope")]
    with pytest.raises(sqlite3.Error):
        migrate(c, bad)
    assert sm.current_version(c) == 0
    assert not sm.has_table(c, "t") and not sm.has_table(c, "u")
    assert not c.in_transaction


def test_unfixable_shape_is_refused_and_untouched(tmp_path):
    c = _conn(tmp_path / "old.sqlite")
    c.execute("CREATE TABLE t (other TEXT)")        # an `id`-less table the migrations cannot repair
    c.commit()
    with pytest.raises(SchemaMismatch):
        migrate(c, M, EXP)
    assert sm.current_version(c) == 0
    assert sm.columns(c, "t") == ["other"]


def test_applied_predicate_skips_a_step_on_a_legacy_file(tmp_path):
    c = _conn(tmp_path / "old.sqlite")
    c.execute("CREATE TABLE t (id TEXT, note TEXT)")
    c.commit()
    ran = []
    ms = [Migration(1, "b", sql="CREATE TABLE IF NOT EXISTS t (id TEXT)"),
          Migration(2, "n", fn=lambda cc: ran.append(1), applied=lambda cc: sm.has_column(cc, "t", "note"))]
    migrate(c, ms)
    assert ran == []
    assert sm.current_version(c) == 2


def test_newer_file_is_opened_as_is(tmp_path):
    c = _conn(tmp_path / "n.sqlite")
    c.execute("PRAGMA user_version = 9")
    assert migrate(c, M, EXP) == []
    assert sm.current_version(c) == 9


def test_numbering_must_be_contiguous(tmp_path):
    with pytest.raises(ValueError):
        migrate(_conn(tmp_path / "a.sqlite"), [Migration(2, "x", sql="SELECT 1")])


def test_two_openers_apply_each_migration_once(tmp_path):
    p = tmp_path / "race.sqlite"
    counter = []
    ms = [Migration(1, "b", fn=lambda c: (counter.append(1), c.execute("CREATE TABLE t (id)")))]
    errs = []

    def go():
        try:
            migrate(_conn(p), ms)
        except Exception as e:  # pragma: no cover
            errs.append(e)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert counter == [1]
