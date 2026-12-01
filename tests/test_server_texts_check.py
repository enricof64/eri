# SPDX-License-Identifier: AGPL-3.0-only
"""Offline tests of .github/scripts/server-texts-check.py (decrement-only ratchet)."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/server-texts-check.py"
spec = importlib.util.spec_from_file_location("server_texts_check", SCRIPT)
stc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stc)


@pytest.mark.parametrize("text,it", [
    ("Non sono riuscito a scaricare la nota vocale", True),
    ("Oggi compie gli anni Erin", True),
    ("The model could not answer, try again", False),
    ("whatsapp:read", False),
])
def test_looks_italian(text, it):
    assert stc.looks_italian(text) is it


def test_scan_skips_docstrings_logs_lang_dicts_and_allow(tmp_path):
    f = tmp_path / "m.py"
    f.write_text(
        '"""Non è una stringa utente, è un docstring."""\n'
        'log.info("non sono riuscito a farlo")\n'
        'T = {"it": "Non sono riuscito a farlo", "en": "I could not"}\n'
        'A = "Non sono riuscito a farlo"  # i18n:allow historical\n'
        'B = "Non sono riuscito a farlo"\n'
        'def f(lang="it"): pass\n'
        'x = os.getenv("ASSIST_LANG", "it")\n')
    lits, defs = stc.scan_file(f)
    assert [ln for ln, _ in lits] == [5]
    assert [ln for ln, _ in defs] == [6, 7]


def test_repo_is_within_baseline():
    assert stc.main([]) == 0
