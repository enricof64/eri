# SPDX-License-Identifier: MPL-2.0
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


def test_only_operator_pages_document_a_variable():
    assert env_audit.is_ops_doc("docs/operate/env/ingest.md")
    assert env_audit.is_ops_doc("docs/deploy/backup-restore.md")
    for weak in ("docs/brain-assist/spec/0001-x.md", "docs/design/2026-12-01-x.md",
                 "docs/history/rename.md", "CHANGELOG.md", "docs/ROADMAP.md"):
        assert not env_audit.is_ops_doc(weak), weak


def test_doc_baseline_matches_the_tree():
    """check() fails on a new name documented only in SPEC/design pages, and on a stale baseline entry."""
    assert env_audit.check(env_audit.scan(), env_audit.rows(env_audit.scan())) == 0
    rs = env_audit.rows(env_audit.scan())
    weak = {r["name"] for r in rs if r["documented"] != "-" and r["ops_documented"] == "no"}
    assert weak == set(env_audit.DOC_BASELINE.read_text(encoding="utf-8").split())
