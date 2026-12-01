# SPDX-License-Identifier: AGPL-3.0-only
"""The read-only classifier shared with the `eri` CLI (ADR 0004, ADR 0006).

`eri-pi/core/policy/readonly_golden.jsonl` holds the verdict of
`readonly.classify` (sandbox flavour) for a corpus of commands; the CLI's
TypeScript port (`eri-pi/core/src/readonly.ts`) must give the same
verdicts on every line. Here the file must equal what this module computes now,
so a rule changed on one side and not on the other fails on both.
Regenerate with `eri-pi/core/policy/gen_readonly_golden.py`.
"""
import json
from pathlib import Path

from code_runner import readonly

GOLDEN = Path(__file__).resolve().parents[2] / "eri-pi" / "core" / "policy" / "readonly_golden.jsonl"


def test_golden_is_what_the_classifier_says_now():
    rows = [json.loads(line) for line in GOLDEN.read_text(encoding="utf-8").split("\n") if line.strip()]
    assert len(rows) > 300
    assert any(r["readonly"] for r in rows) and any(not r["readonly"] for r in rows)
    for r in rows:
        v = readonly.classify(r["cmd"])
        assert (v.readonly, v.reason) == (r["readonly"], r["reason"]), r["cmd"]
