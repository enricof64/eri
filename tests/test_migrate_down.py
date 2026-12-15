# SPDX-License-Identifier: MPL-2.0
"""scripts/migrate-down.sh: plan, backup pre-condition and refusal at an irreversible migration.

`docker` is a stub on PATH: `compose exec ... psql -c SELECT version...` answers with the
applied versions and every other call is recorded, so nothing real is touched."""
import gzip
import os
import stat
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "migrate-down.sh"
APPLIED = "0014_notes\n0013_ticket_goals\n0012_project_color\n"


def run(tmp_path, *args, applied=APPLIED):
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    stub = bin_ / "docker"
    stub.write_text('#!/bin/sh\necho "$@" >> "%s"\ncase "$*" in\n  *"SELECT version"*) printf "%%s" "%s" ;;\nesac\ncat > /dev/null 2>&1 < /dev/null\n' % (log, applied))
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    (tmp_path / "docker-compose.yml").write_text("services: {}\n")
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    r = subprocess.run(["bash", str(SCRIPT), *args], cwd=tmp_path, env=env, capture_output=True, text=True)
    return r, (log.read_text() if log.exists() else "")


def backup(tmp_path):
    p = tmp_path / "backup.sql.gz"
    p.write_bytes(gzip.compress(b"--\n-- PostgreSQL database dump\n--\nselect 1;\n"))
    return str(p)


def test_without_a_backup_it_prints_the_command_and_writes_nothing(tmp_path):
    r, log = run(tmp_path, "-n", "2")
    assert r.returncode == 2
    assert "0014_notes" in r.stdout and "0013_ticket_goals" in r.stdout and "0012" not in r.stdout
    assert "pg_dump" in r.stdout and "--backup-file" in r.stdout
    assert "stop" not in log and "-f -" not in log


def test_dry_run_with_a_backup_changes_nothing(tmp_path):
    r, log = run(tmp_path, "-n", "1", "--dry-run", "--backup-file", backup(tmp_path))
    assert r.returncode == 0 and "dry run" in r.stdout
    assert "stop" not in log


def test_a_bad_backup_is_refused(tmp_path):
    bad = tmp_path / "bad.sql.gz"
    bad.write_text("not gzip")
    r, log = run(tmp_path, "--backup-file", str(bad))
    assert r.returncode == 1 and "not a valid gzip" in r.stderr
    assert "stop" not in log


def test_a_gzip_that_is_not_a_dump_is_refused(tmp_path):
    f = tmp_path / "empty.sql.gz"
    f.write_bytes(gzip.compress(b"\n"))
    r, log = run(tmp_path, "--backup-file", str(f))
    assert r.returncode == 1 and "pg_dump" in r.stderr and "stop" not in log


def test_it_refuses_at_an_irreversible_migration(tmp_path):
    r, log = run(tmp_path, "-n", "2", "--backup-file", backup(tmp_path),
                 applied="0004_brain_insights\n0003_scope_grants\n")
    assert r.returncode == 1 and "0003_scope_grants has no rollback" in r.stderr
    assert "Nothing was undone" in r.stderr and "stop" not in log


def test_it_stops_mem0_api_then_undoes_in_order(tmp_path):
    r, log = run(tmp_path, "-n", "2", "--backup-file", backup(tmp_path))
    assert r.returncode == 0, r.stderr
    calls = log.splitlines()
    stop = next(i for i, c in enumerate(calls) if "stop eri-brain-api" in c)
    downs = [i for i, c in enumerate(calls) if "--single-transaction" in c]
    assert len(downs) == 2 and stop < downs[0]
    assert "eri-brain-api is STOPPED on purpose" in r.stdout
