# SPDX-License-Identifier: MPL-2.0
"""Migration 0042 (per-person assistant name): additive, idempotent, nobody's behaviour changes; the registry bootstrap in
eri-brain-api creates the very same column."""
import re
from pathlib import Path

from brain_core.db import migrate

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0042_user_assistant_name.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0042_user_assistant_name.sql").read_text(encoding="utf-8")
IDENTITY = (HERE.parents[2] / "eri-brain-api" / "brain_api" / "identity.py").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.lstrip().startswith("--"))


def test_discovered_in_order():
    versions = [m.version for m in migrate.discover_migrations(HERE / "migrations")]
    assert "0042_user_assistant_name" in versions
    assert versions == sorted(versions)


def test_one_nullable_column_without_default_so_nobody_changes():
    adds = re.findall(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+) ([^;]+);", _code(UP))
    assert adds == [("brain_users", "assistant_name", "text")]
    code = _code(UP).upper()
    for forbidden in ("NOT NULL", "DEFAULT", "UPDATE ", "DELETE ", "DROP ", "INSERT "):
        assert forbidden not in code, forbidden


def test_the_registry_bootstrap_creates_the_same_column():
    m = re.search(r"ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS assistant_name (\w+)\s*;", IDENTITY)
    assert m and m.group(1).lower() == "text"


def test_the_rollback_drops_exactly_that():
    code = _code(DOWN)
    assert "ALTER TABLE brain_users DROP COLUMN IF EXISTS assistant_name;" in code
    assert "DELETE FROM schema_migrations WHERE version = '0042_user_assistant_name'" in code


def test_no_personal_data():
    for text in (UP, DOWN):
        assert not re.search(r"@[a-z0-9-]+\.[a-z]{2,}", text)
