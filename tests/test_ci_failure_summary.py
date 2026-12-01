# SPDX-License-Identifier: AGPL-3.0-only
"""The CI failure summary (pr.yml gate) and fail-fast share one INFRA regex."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _infra(path):
    m = re.search(r"INFRA='([^']+)'", (ROOT / path).read_text())
    assert m, path
    return m.group(1)


def test_infra_regex_is_identical():
    assert _infra(".github/workflows/pr.yml") == _infra(".github/actions/fail-fast/action.yml")


def test_full_ci_description_is_machine_parsable():
    s = (ROOT / ".github/workflows/pr.yml").read_text()
    assert s.count('"full: tests=$TEST images=$IMMAGINI android=$ANDROID"') == 3
