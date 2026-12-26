# SPDX-License-Identifier: MPL-2.0
"""The rule matcher of ERI Code and the CLI's answer the same scenarios (SPEC §804).

`apps/eri-cli/core/policy/permission_rules_golden.jsonl` is produced from `apps/eri-cli/core/src/permissions.ts`; `code_runner/permrules.py` must
agree on every line: how a rule is read (`parsed`) and whether it covers the call (`match`).
"""
import json
from pathlib import Path

import pytest

from code_runner.permrules import format_rule, parse_rule, rule_matches

GOLDEN = Path(__file__).resolve().parents[2] / "apps" / "eri-cli" / "core" / "policy" / "permission_rules_golden.jsonl"
VECTORS = [json.loads(line) for line in GOLDEN.read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("v", VECTORS, ids=[f"{i}:{v['rule']}|{v['tool']}" for i, v in enumerate(VECTORS)])
def test_matches_the_cli(v):
    parsed = parse_rule(v["rule"])
    assert (format_rule(parsed) if parsed else None) == v["parsed"]
    got = rule_matches(parsed, v["tool"], v["input"], v["workspace"], v["home"], v["strict"]) if parsed else False
    assert got == v["match"]


def test_the_golden_is_not_empty_and_covers_the_traps():
    assert len(VECTORS) >= 30
    rules = " ".join(v["rule"] for v in VECTORS)
    for needle in ("Bash(", "Read(", "Edit(", "mcp(", "web_search"):
        assert needle in rules
    assert any(not v["strict"] for v in VECTORS), "a deny-style (non strict) scenario"
