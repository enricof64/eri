# SPDX-License-Identifier: AGPL-3.0-only
"""Offline tests of .github/scripts/prompt-language-check.py: the tool descriptions
of the domain agents and the dashboard prompts must be English."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/prompt-language-check.py"
spec = importlib.util.spec_from_file_location("prompt_language_check", SCRIPT)
plc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plc)


@pytest.mark.parametrize("text,italian", [
    ("Cerca nel ricettario Mealie per testo, tag o utensile", True),
    ("vuoto = quelli registrati in cucina", True),
    ("Allergie e condizioni più note", True),
    ("Search the recipe book by text, tag or tool", False),
    ("nome='stagione' = what is in season this month", False),
    ("Dividends and interest per year, per account and per security", False),
    ("cut or food: 'T-bone', 'costata', 'petto di pollo'", False),
    ("tutti|personale|cointestato", False),            # enum values are identifiers
])
def test_looks_italian(text, italian):
    assert plc.looks_italian(text) is italian


def test_js_prompt_pattern():
    assert plc.JS_PATTERN.search("return `Sei ${name}, assistente vocale`")
    assert plc.JS_PATTERN.search("Rispondi in italiano con frasi brevi")
    assert not plc.JS_PATTERN.search("You are Nova, the assistant")


def test_agent_descriptions_reads_summary_description_and_route_docstrings(tmp_path):
    f = tmp_path / "app.py"
    f.write_text(
        "@app.get('/x', summary='Cerca nel ricettario per testo')\n"
        "async def x(q: str = Query(..., description='vuoto = tutti')):\n"
        "    '''Calcolo deterministico: usalo prima di dare i tempi.'''\n")
    got = [t for _, t in plc.agent_descriptions(f)]
    assert any("ricettario" in t for t in got) and any("vuoto" in t for t in got)
    assert any("Calcolo" in t for t in got)


def test_repo_is_clean():
    assert plc.main() == 0
