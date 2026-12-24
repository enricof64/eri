# SPDX-License-Identifier: MPL-2.0
"""Migration 0039 (Connect Microsoft for ERI Mail): new tables only, idempotent, exact rollback, no clear-text token column."""
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
UP = (HERE / "migrations" / "0039_microsoft_mail.sql").read_text(encoding="utf-8")
DOWN = (HERE / "rollback" / "0039_microsoft_mail.sql").read_text(encoding="utf-8")
TABLES = {"brain_microsoft_accounts", "brain_microsoft_oauth_states"}


def _code(sql: str) -> str:
    return "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))


def test_new_tables_only_and_idempotent():
    code = _code(UP)
    assert set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", code)) == TABLES
    assert code.count("CREATE TABLE") == len(TABLES)
    for forbidden in ("ALTER ", "DROP ", "DELETE FROM", "UPDATE ", "INSERT ", "BEGIN", "COMMIT"):
        assert forbidden not in code.upper()


def test_no_clear_text_token_column():
    cols = re.findall(r"^\s+(\w+)\s", _code(UP), re.M)
    for col in cols:
        assert not re.match(r"^(refresh_token|access_token|device_code|password|client_secret)$", col)
    assert "secrets" in cols and "sealed" in cols


def test_rollback_drops_exactly_the_tables_and_the_version():
    code = _code(DOWN)
    assert set(re.findall(r"DROP TABLE IF EXISTS (\w+)", code)) == TABLES
    assert "schema_migrations WHERE version = '0039_microsoft_mail'" in code
