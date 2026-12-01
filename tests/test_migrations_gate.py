# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/migrations_gate.py: every migration is reversible or says it is not."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import migrations_gate as gate  # noqa: E402

DOWN_OK = "DROP TABLE IF EXISTS t;\nDELETE FROM schema_migrations WHERE version = '{v}';\n"


def tree(tmp_path, ups=None, downs=None, manifest=None):
    db = tmp_path / gate.DB
    (db / "migrations").mkdir(parents=True)
    (db / "rollback").mkdir()
    for name, body in (ups or {}).items():
        (db / "migrations" / f"{name}.sql").write_text(body)
    for name, body in (downs or {}).items():
        (db / "rollback" / f"{name}.sql").write_text(body)
    if manifest is not None:
        (db / "rollback" / "IRREVERSIBLE").write_text(manifest)
    return tmp_path


def test_the_real_tree_passes():
    result, problems = gate.classify()
    assert problems == []
    assert result["0001_baseline"][0] == "irreversible"
    assert result["0014_notes"][0] == "down"


def test_new_migration_with_a_down_passes(tmp_path):
    r = tree(tmp_path, {"0020_x": "CREATE TABLE t();"}, {"0020_x": DOWN_OK.format(v="0020_x")})
    assert gate.classify(r)[1] == []


def test_new_migration_with_a_marker_passes(tmp_path):
    r = tree(tmp_path, {"0020_x": "-- irreversible: drops the legacy column for good\nALTER TABLE a DROP COLUMN b;"})
    result, problems = gate.classify(r)
    assert problems == [] and result["0020_x"] == ("irreversible", "drops the legacy column for good")


def test_new_migration_with_neither_fails(tmp_path):
    problems = gate.classify(tree(tmp_path, {"0020_x": "CREATE TABLE t();"}))[1]
    assert len(problems) == 1 and problems[0].startswith("0020_x")


def test_marker_needs_a_real_reason(tmp_path):
    assert gate.classify(tree(tmp_path / "a", {"0020_x": "-- irreversible: no\nSELECT 1;"}))[1]
    assert gate.classify(tree(tmp_path / "b", {"0020_x": "-- irreversible:\nSELECT 1;"}))[1]


def test_both_is_ambiguous(tmp_path):
    r = tree(tmp_path, {"0020_x": "-- irreversible: really not undoable\nSELECT 1;"}, {"0020_x": DOWN_OK.format(v="0020_x")})
    assert "declared twice" in gate.classify(r)[1][0]


def test_a_down_must_delete_its_schema_migrations_row(tmp_path):
    r = tree(tmp_path, {"0020_x": "SELECT 1;"}, {"0020_x": "DROP TABLE IF EXISTS t;\n-- DELETE FROM schema_migrations WHERE version = '0020_x';\n"})
    assert "must end by deleting its row" in gate.classify(r)[1][0]
    r2 = tree(tmp_path / "b", {"0020_x": "SELECT 1;"}, {"0020_x": DOWN_OK.format(v="0021_other")})
    assert gate.classify(r2)[1]


def test_orphan_down_fails(tmp_path):
    assert "has no migration" in gate.classify(tree(tmp_path, {}, {"0020_x": DOWN_OK.format(v="0020_x")}))[1][0]


def test_manifest_is_for_legacy_versions_only(tmp_path):
    ok = tree(tmp_path / "a", {"0003_g": "SELECT 1;"}, manifest="0003_g: grants live only in this table\n")
    assert gate.classify(ok)[1] == []
    late = tree(tmp_path / "b", {"0020_x": "SELECT 1;"}, manifest="0020_x: because I said so, really\n")
    assert "only migrations up to" in gate.classify(late)[1][0]


def test_a_template_is_not_a_migration(tmp_path):
    r = tree(tmp_path, {"0001_a": "-- irreversible: baseline of the schema\nSELECT 1;"})
    (r / gate.DB / "migrations" / "0002_example.sql.template").write_text("SELECT 1;")
    assert gate.classify(r)[1] == []


def test_cli_exit_codes_and_new_migrations_vs_base(tmp_path, capsys):
    r = tree(tmp_path, {"0001_a": "-- irreversible: baseline of the schema\nSELECT 1;"})
    git = lambda *a: subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@example.test", *a],
                                    check=True, capture_output=True)
    git("init", "-q", "-b", "main"); git("add", "."); git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "feature")
    (r / gate.DB / "migrations" / "0002_new.sql").write_text("CREATE TABLE t();")
    git("add", "."); git("commit", "-q", "-m", "adds a migration with no down")
    assert gate.added_vs_base("main", r) == ["0002_new"]
    assert gate.main(["--root", str(r), "--base", "main"]) == 1
    assert "NEW  0002_new" in capsys.readouterr().out
    (r / gate.DB / "rollback" / "0002_new.sql").write_text(DOWN_OK.format(v="0002_new"))
    assert gate.main(["--root", str(r), "--base", "main"]) == 0
    assert "new here: 0002_new" in capsys.readouterr().out
