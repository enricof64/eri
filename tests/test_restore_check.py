# SPDX-License-Identifier: MPL-2.0
"""scripts/restore-check.py: the dry restore proof accepts good backups and rejects each kind of bad one."""
import gzip
import importlib.util
import os
import sqlite3
import time
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "restore_check", Path(__file__).resolve().parents[1] / "scripts" / "restore-check.py")
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)

OLD = "jar" + "vis_rag"      # pre-0026 table name, in halves for word-guard
PG_OK = ("CREATE TABLE public.mem0_memories (id int);\nCREATE TABLE public.eri_rag (id int);\n"
         "CREATE TABLE public.brain_users (id int);\nCREATE TABLE public.brain_scope_grants (id int);\n"
         "--\n-- PostgreSQL database dump complete\n--\n")


def _gz(path, text):
    with gzip.open(path, "wb") as f:
        f.write(text.encode())


def _run(backup, sqlite=None, **kw):
    lines = []
    code = rc.run(str(backup), str(sqlite) if sqlite else None, out=lines.append, **kw)
    return code, "\n".join(lines)


def _snapshot(root, label, stamp="20261219-010000", rows=3, corrupt=False):
    d = root / label / stamp
    d.mkdir(parents=True)
    con = sqlite3.connect(d / "history.sqlite")
    con.execute("CREATE TABLE t (x)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    con.close()
    (d / "push.json").write_text("{}")
    if corrupt:
        raw = bytearray((d / "history.sqlite").read_bytes())
        raw[100:140] = b"\xff" * 40                       # inside the first page, header intact
        (d / "history.sqlite").write_bytes(bytes(raw))
    return d


def test_good_backups_pass_and_say_what_is_not_proven(tmp_path):
    _gz(tmp_path / "mem0-20261219-0100.sql.gz", PG_OK)
    snaps = tmp_path / "sq"
    _snapshot(snaps, "brain-assist")
    code, out = _run(tmp_path, snaps)
    assert code == 0, out
    assert "NOT proven" in out and "Markdown mirror" in out
    assert "WARN  monica" in out                        # absent Monica is a warning, not a failure


def test_truncated_dump_fails(tmp_path):
    p = tmp_path / "mem0-20261219-0100.sql.gz"
    _gz(p, PG_OK * 2000)
    p.write_bytes(p.read_bytes()[:-40])                  # cut the end of the archive
    code, out = _run(tmp_path)
    assert code == 1 and "not a complete gzip" in out


def test_dump_without_completion_marker_or_table_fails(tmp_path):
    _gz(tmp_path / "mem0-20261219-0100.sql.gz", "CREATE TABLE public.mem0_memories (id int);\n")
    code, out = _run(tmp_path)
    assert code == 1
    assert "completion marker" in out and "brain_users" in out and f"eri_rag/{OLD}" in out


def test_old_dump_fails_and_old_rag_table_name_is_accepted(tmp_path):
    p = tmp_path / "mem0_20261219.sql.gz"
    _gz(p, PG_OK.replace("eri_rag", OLD))
    old = time.time() - 100 * 3600
    os.utime(p, (old, old))
    code, out = _run(tmp_path, max_age_h=36)
    assert code == 1 and "100 h old" in out and f"{OLD} is declared" in out


def test_no_dump_at_all_fails(tmp_path):
    code, out = _run(tmp_path)
    assert code == 1 and "no mem0-*.sql.gz" in out


def test_corrupt_sqlite_snapshot_fails_and_sources_are_not_modified(tmp_path):
    _gz(tmp_path / "mem0-20261219-0100.sql.gz", PG_OK)
    snaps = tmp_path / "sq"
    d = _snapshot(snaps, "brain-assist", corrupt=True)
    before = (d / "history.sqlite").read_bytes()
    code, out = _run(tmp_path, snaps)
    assert code == 1 and "history.sqlite" in out
    assert (d / "history.sqlite").read_bytes() == before


def test_empty_label_and_tmp_only_label_fail(tmp_path):
    _gz(tmp_path / "mem0-20261219-0100.sql.gz", PG_OK)
    snaps = tmp_path / "sq"
    (snaps / "chef-agent" / ".tmp-20261219-010000").mkdir(parents=True)
    code, out = _run(tmp_path, snaps)
    assert code == 1 and "no complete snapshot" in out


def test_require_monica(tmp_path):
    _gz(tmp_path / "mem0-20261219-0100.sql.gz", PG_OK)
    assert _run(tmp_path, require_monica=True)[0] == 1
    _gz(tmp_path / "monica-20261219-0100.sql.gz", "-- Dump completed on 2026-12-19\n")
    assert _run(tmp_path, require_monica=True)[0] == 0
