# SPDX-License-Identifier: MPL-2.0
"""The shared golden cases (shared/docker-proxy-golden/cases.jsonl) hold for this implementation.

The Rust port (rust/bins/eri-docker-proxy) reads the same file in `cargo test`.
Regenerate after a deliberate rule change: python3 shared/docker-proxy-golden/gen.py
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

import golden_harness as H

# The cases are recorded from CPython 3.14, the Python of the image and of CI: Unicode tables, `json`,
# `urllib.parse` and asyncio's stream semantics are part of what they pin. Another version can differ
# without the proxy being wrong.
pytestmark = pytest.mark.skipif(sys.version_info[:2] != (3, 14),
                                reason="golden cases are recorded with Python 3.14 (the image's Python)")

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "shared" / "docker-proxy-golden" / "cases.jsonl"
CASES = [json.loads(line) for line in GOLDEN.read_text().splitlines() if line.strip()]


def test_the_file_covers_every_kind():
    kinds = {c["kind"] for c in CASES}
    assert kinds == {"route", "image", "create", "start", "labelled", "config", "size", "forbidden", "platform", "wire"}
    assert len(CASES) > 800


@pytest.mark.parametrize("case", CASES, ids=[f'{c["id"]}-{c["kind"]}' for c in CASES])
def test_golden(case):
    want = case["out"]
    got = H.run(case)
    assert got == want


def test_golden_is_current():
    """The committed file is what gen.py produces now (a rule changed without regenerating fails here)."""
    gen = GOLDEN.parent / "gen.py"
    assert subprocess.run([sys.executable, str(gen), "--check"]).returncode == 0
