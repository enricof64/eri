# SPDX-License-Identifier: MPL-2.0
"""Migration 0039 (user_second_factor): a new table only, idempotent, reversible, enrols and enforces nobody."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0039_user_second_factor.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0039_user_second_factor.sql").read_text(encoding="utf-8")


def _code(sql: str) -> str:
    return "\n".join(l for l in sql.splitlines() if not l.lstrip().startswith("--"))


def test_up_creates_only_the_new_table_and_changes_nothing_else():
    c = _code(UP).upper()
    assert "CREATE TABLE IF NOT EXISTS USER_SECOND_FACTOR" in c
    for bad in ("ALTER ", "UPDATE ", "INSERT ", "DELETE ", "DROP "):
        assert bad not in c, bad


def test_down_drops_the_table_and_the_policy_row_and_forgets_the_version():
    c = _code(DOWN)
    assert "DROP TABLE IF EXISTS user_second_factor" in c
    assert "DELETE FROM brain_settings WHERE key = 'auth_2fa'" in c
    assert "schema_migrations WHERE version = '0039_user_second_factor'" in c
