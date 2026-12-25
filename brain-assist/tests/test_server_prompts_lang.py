# SPDX-License-Identifier: MPL-2.0
"""Model prompts follow the person's/server's language (SPEC §421, i18n).

The «reply in Italian» instructions are `<<language>>` tokens filled by `lang.localize`.
With `ASSIST_LANG=it` the prompt must be byte-identical to what it was before the tokens
(golden hashes in golden_prompts_it.json, taken from main before the change); with `en`
no Italian instruction is left."""
import hashlib
import importlib
import json
from pathlib import Path

import pytest

from assist import lang

GOLD = json.loads((Path(__file__).parent / "golden_prompts_it.json").read_text())


def _const(key):
    mod, name = key.split(":")
    return getattr(importlib.import_module("assist." + mod), name)


@pytest.mark.parametrize("key", sorted(GOLD))
def test_prompt_unchanged_for_it(key, monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "it")
    # the assistant's name is a `{assistant}` slot now: with the default name «ERI» the bytes are the historical ones
    got = lang.localize(_const(key)).replace("{assistant}", "ERI")
    assert hashlib.sha256(got.encode()).hexdigest() == GOLD[key], key


@pytest.mark.parametrize("key", sorted(GOLD))
def test_prompt_follows_language(key, monkeypatch):
    raw = _const(key)
    for code, name in (("en", "English"), ("fr", "French")):
        monkeypatch.setenv("ASSIST_LANG", code)
        out = lang.localize(raw)
        assert "<<language>>" not in out and "<<LANGUAGE>>" not in out
        if "<<language>>" in raw or "<<LANGUAGE>>" in raw:
            assert name in out or name.upper() in out
        # the edition's section headings are parsed by news/digest.py (`## Il punto`): they stay Italian
        out = out.replace("Keep the headings in Italian as shown", "")
        assert "in Italian" not in out and "IN ITALIAN" not in out


def test_language_name_and_tokens(monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "en")
    assert lang.language_name() == "English" and lang.language_name("fr") == "French"
    assert lang.language_name("xx") == "English"
    assert lang.localize("in <<language>>, IN <<LANGUAGE>>", "it") == "in Italian, IN ITALIAN"
    assert lang.localize("in <<language>>") == "in English"
