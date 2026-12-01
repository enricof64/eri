# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/sqlite-snapshot.py: consistent SQLite copies before the file backup."""
import importlib.util
import os
import sqlite3
import stat
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "sqlite-snapshot.py"
_spec = importlib.util.spec_from_file_location("sqlite_snapshot", SCRIPT)
snap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(snap)


def _db(path, rows, wal=False):
    con = sqlite3.connect(path)
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    return con


def _mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


def test_wal_database_copied_with_uncheckpointed_rows(tmp_path):
    src = tmp_path / "data"
    src.mkdir()
    live = _db(src / "history.sqlite", 50, wal=True)       # stays open: rows only in the -wal
    live.execute("PRAGMA wal_autocheckpoint=0")
    live.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(50, 80)])
    live.commit()
    assert (src / "history.sqlite-wal").stat().st_size > 0
    (src / "push.json").write_text('{"version": 1}')
    (src / "agents.sqlite.bak-20261011").write_bytes(b"old")
    (src / "x.json.tmp").write_text("half")
    dest = tmp_path / "snap"
    logs = []
    assert snap.run([f"brain-assist={src}"], str(dest), keep=3, stamp="20261013-010000",
                    log=logs.append) == 0
    out = dest / "brain-assist" / "20261013-010000"
    names = sorted(os.listdir(out))
    assert names == ["history.sqlite", "push.json"], names
    con = sqlite3.connect(out / "history.sqlite")
    assert con.execute("SELECT count(*) FROM t").fetchone()[0] == 80
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    con.close()
    live.close()
    assert _mode(out / "history.sqlite") == 0o600 and _mode(out / "push.json") == 0o600
    assert _mode(dest) == 0o700 and _mode(out) == 0o700
    assert "1 sqlite + 1 other" in logs[0]


def test_retention_keeps_newest_and_prunes_only_after_success(tmp_path):
    src = tmp_path / "data"
    src.mkdir()
    _db(src / "a.sqlite", 1).close()
    dest = tmp_path / "snap"
    for i in range(4):
        assert snap.run([f"svc={src}"], str(dest), keep=2, stamp=f"2026101{i}-010000", log=lambda m: None) == 0
    assert sorted(os.listdir(dest / "svc")) == ["20261012-010000", "20261013-010000"]
    # a failing run (missing source) keeps every existing snapshot
    assert snap.run([f"svc={tmp_path / 'gone'}"], str(dest), keep=1, stamp="20261014-010000",
                    log=lambda m: None) == 1
    assert sorted(os.listdir(dest / "svc")) == ["20261012-010000", "20261013-010000"]


def test_corrupt_database_fails_without_leaving_a_snapshot(tmp_path):
    src = tmp_path / "data"
    src.mkdir()
    good = _db(src / "a.sqlite", 3)
    good.close()
    raw = bytearray((src / "a.sqlite").read_bytes())
    raw[100:] = b"\xff" * (len(raw) - 100)                  # header intact, pages garbage
    (src / "b.sqlite").write_bytes(bytes(raw))
    dest = tmp_path / "snap"
    logs = []
    assert snap.run([f"svc={src}"], str(dest), keep=3, stamp="20261013-010000", log=logs.append) == 1
    assert os.listdir(dest / "svc") == []                   # no half snapshot, no .tmp left
    assert "FAILED" in logs[0]


def test_snapshot_dir_inside_source_is_not_copied_into_itself(tmp_path):
    src = tmp_path / "data"
    src.mkdir()
    _db(src / "a.sqlite", 1).close()
    dest = src / "snapshots"
    assert snap.run([str(src)], str(dest), keep=2, stamp="20261013-010000", log=lambda m: None) == 0
    assert sorted(os.listdir(dest / "data" / "20261013-010000")) == ["a.sqlite"]


def test_cli_rejects_bad_keep(tmp_path, capsys):
    import pytest
    with pytest.raises(SystemExit) as e:
        snap.main(["--dest", str(tmp_path), "--keep", "0", str(tmp_path)])
    assert e.value.code == 2
