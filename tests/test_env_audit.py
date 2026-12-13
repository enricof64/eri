# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/env-audit.py: compose defaults with nested `${}` must not be truncated."""
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "env_audit", Path(__file__).resolve().parents[1] / "scripts" / "env-audit.py")
env_audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(env_audit)


def test_nested_default_is_kept_whole():
    line = "      CALDAV_OWNER: ${CALDAV_OWNER:-${INGEST_USER:-${BRAIN_DEFAULT_USER:-owner}}}"
    assert env_audit.compose_vars(line) == [
        ("CALDAV_OWNER", "-", "${INGEST_USER:-${BRAIN_DEFAULT_USER:-owner}}"),
        ("INGEST_USER", "-", "${BRAIN_DEFAULT_USER:-owner}"),
        ("BRAIN_DEFAULT_USER", "-", "owner"),
    ]


def test_flat_and_plain_references():
    assert env_audit.compose_vars("x: ${A_VAR:-b} ${C_VAR} ${D_VAR:?needed}") == [
        ("A_VAR", "-", "b"), ("C_VAR", None, ""), ("D_VAR", "?", "needed")]
