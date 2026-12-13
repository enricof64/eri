# SPDX-License-Identifier: AGPL-3.0-only
"""Reference copy of the "ERI Fiscale Francia" agent instructions: every tool it names must be one the fisco-fr
connector really offers (a wrong name -> `tool.not_offered`, and the mandatory citation check never runs), and the
yes/no-verdict rule must be present. The stored agent is user data: the owner applies the text by hand."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROMPT = (ROOT / "docs/brain-assist/agent-prompts/eri-fiscale-francia.md").read_text()
SUB = json.loads((ROOT / "brain-assist/assist/tools/subpacks.json").read_text())


def offered():
    return {t for g in SUB["connectors"]["mcp-fisco-fr"]["groups"] for t in g["tools"]}


def test_prompt_names_only_offered_tools():
    ok = offered()
    full = set(re.findall(r"mcp__fisco-fr__([a-z_]+)", PROMPT))
    assert full and full <= ok, full - ok
    assert "verifica_citations" not in PROMPT.replace("there is no `verifica_citations`", "")
    assert "mcp__fisco-fr__verifica_citazioni" in PROMPT


def test_bullet_tools_are_offered():
    ok = offered()
    bullets = re.findall(r"^- (?:mcp__fisco-fr__)?([a-z_]+(?: / [a-z_]+)*):", PROMPT, re.M)
    names = {n for b in bullets for n in b.split(" / ")}
    assert names and names <= ok | {"NO", "CALCULATION"}, names - ok


def test_verdict_rule_present():
    for s in ("VERDICT FIRST, BUT CORRECT", "matches your reasoning conclusion", "(1) opening the right (eligibility), (2) full rate (taux plein), (3) the amount",
              'start with "Yes, ... but ..."', "answer both explicitly in the first two lines", "883/2004"):
        assert s in PROMPT, s
