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


def _scan(tmp_path, body, strict=True):
    f = tmp_path / "svc.py"
    f.write_text(body)
    plc.ROOT_BACKUP = plc.ROOT
    try:
        plc.ROOT = tmp_path
        return list(plc.service_findings(f, strict))
    finally:
        plc.ROOT = plc.ROOT_BACKUP


def test_service_pass_flags_a_forced_output_language_and_italian_prompts(tmp_path):
    body = (
        "import httpx\n"
        "def f(t):\n"
        "    httpx.post('x/chat/completions', json={})\n"
        "    a = 'Return JSON: `fact` (Italian, concise) and the rest of the schema.'\n"
        "    b = 'Estrai i fatti importanti dal testo e restituisci un elenco con la data del documento.'\n"
        "    c = 'Return JSON: `fact` (concise, in the language of the document: do not translate).'\n")
    why = [w for _, _, w in _scan(tmp_path, body)]
    assert any("fixed output language" in w for w in why) and any("Italian/French" in w for w in why)
    assert len(why) == 2          # the language-of-the-document wording is clean


def test_service_pass_skips_files_without_a_model_call_and_allow_marker(tmp_path):
    ui = "MSG = 'Il server non ha risposto in tempo. Riprova tra poco e controlla il nome.'\n"
    assert _scan(tmp_path, ui) == []
    marked = ("import httpx\nhttpx.post('x/chat/completions')\n"
              "S = 'il lo la i gli le un uno una di da del della dei delle dello al alla'  # prompt-lang:allow (data)\n")
    assert _scan(tmp_path, marked) == []


def test_french_prompts_are_flagged(tmp_path):
    body = "import httpx\nhttpx.post('x/chat/completions')\nP = 'Vous êtes un assistant qui résume les documents pour les utilisateurs de la maison.'\n"
    assert [w for _, _, w in _scan(tmp_path, body)]


def test_the_brain_assist_pass_only_flags_italian_instruction_openings(tmp_path):
    assert _scan(tmp_path, "X = 'Elenca in una sola riga i nomi propri nella foto.'\n", strict=False)
    assert not _scan(tmp_path, "X = 'Il server non ha risposto in tempo, riprova tra poco per favore.'\n", strict=False)


def test_repo_is_clean():
    assert plc.main() == 0
