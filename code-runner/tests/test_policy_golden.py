# SPDX-License-Identifier: MPL-2.0
"""The policy shared with the `eri` CLI (ADR 0006, SPEC §93.7).

`apps/eri-cli/core/policy/rules.json` and `golden.jsonl` are read by the CLI's
TypeScript port of this policy; here they must agree with policy.py, so a
rule changed on one side and not on the other fails on both.
"""
import json
from pathlib import Path

import pytest

from code_runner import policy as P

ROOT = Path(__file__).resolve().parents[2] / "apps" / "eri-cli" / "core" / "policy"


def test_rules_json_is_policy_py():
    rules = json.loads((ROOT / "rules.json").read_text())
    assert [(r["pattern"], r["reason"]) for r in rules["deny"]] == list(P.DEFAULT_DENY)
    assert [(r["pattern"], r["reason"], r["scope"]) for r in rules["ask"]] == P._default_ask(False)
    assert [(r["pattern"], r["reason"], r["scope"]) for r in rules["ask_full_access"]] == P._default_ask(True)


def _vectors():
    return [json.loads(line) for line in (ROOT / "golden.jsonl").read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("full", [False, True])
def test_golden_vectors(full):
    pol = P.Policy.load(path="", full_access=full)
    rows = [v for v in _vectors() if v["full_access"] is full]
    assert len(rows) > 80
    for v in rows:
        d = pol.decide(v["tool"], v["args"], private_read=v["private_read"])
        got = {"action": d.action, "reason": d.reason}
        if d.action == "ask":
            got["scope"] = d.scope
            if d.no_auto:
                got["no_auto"] = True
        assert got == v["want"], (v["tool"], v["args"], v["private_read"])
