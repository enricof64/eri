# SPDX-License-Identifier: MPL-2.0
"""Migration 0037 (token idle timeout, first use): additive, idempotent, nothing existing changes meaning."""
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0037_token_idle.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0037_token_idle.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.lstrip().startswith("--"))


def test_the_new_columns_are_nullable_with_no_default_so_no_token_is_locked_out():
    code = _code(UP)
    assert re.search(r"ADD COLUMN IF NOT EXISTS idle_days integer CHECK \(idle_days IS NULL OR idle_days > 0\);", code)
    assert "ADD COLUMN IF NOT EXISTS first_used_at timestamptz;" in code
    assert "NOT NULL" not in code and "DEFAULT" not in code.upper()
    assert "idle_days =" not in code            # existing rows are never given an idle timeout


def test_the_backfill_only_touches_rows_without_a_first_use():
    assert "WHERE first_used_at IS NULL" in _code(UP)


def test_the_rollback_drops_exactly_what_the_migration_adds():
    code = _code(DOWN)
    assert "DROP COLUMN IF EXISTS first_used_at" in code and "DROP COLUMN IF EXISTS idle_days" in code
    assert "schema_migrations WHERE version = '0037_token_idle'" in code
