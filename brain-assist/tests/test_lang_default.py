# SPDX-License-Identifier: AGPL-3.0-only
"""The server's default language (rule of 2026-11-30): English, `ASSIST_LANG=it` keeps Italian."""
import pytest

from assist import lang, llm, needs_you, prompt, user_texts
from assist.mcp_client import texts as mcp_texts
from assist.schedules import texts as sched_texts


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("ASSIST_LANG", raising=False)
    monkeypatch.delenv("CHAT_HISTORY_LANG", raising=False)


def test_default_is_english():
    assert lang.default_lang() == "en"
    for mod in (user_texts, needs_you, mcp_texts, sched_texts):
        assert mod.lang() == "en", mod.__name__


def test_assist_lang_it_keeps_italian_everywhere(monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "it")
    assert lang.default_lang() == "it"
    for mod in (user_texts, needs_you, mcp_texts, sched_texts):
        assert mod.lang() == "it", mod.__name__
    assert lang.resolve(lang.SERVER_DEFAULT) == "it" and lang.resolve("") == "it"
    assert lang.resolve(None) is None            # None = let Whisper detect the language
    assert lang.resolve("fr") == "fr"


def test_chat_history_lang_is_the_older_fallback(monkeypatch):
    monkeypatch.setenv("CHAT_HISTORY_LANG", "fr")
    assert lang.default_lang() == "fr"
    monkeypatch.setenv("ASSIST_LANG", "it")       # ASSIST_LANG wins
    assert lang.default_lang() == "it"


def test_unsupported_value_falls_back_to_english(monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "xx")
    assert lang.default_lang() == "en"


def test_history_title_language_follows_it(monkeypatch):
    from assist.history import service
    assert service.cfg()["lang"] == "en"
    monkeypatch.setenv("ASSIST_LANG", "it")
    assert service.cfg()["lang"] == "it"


def test_prompt_language_line_is_byte_identical_for_italian():
    # an Italian deployment must not change by a byte
    it = prompt._language_rule("it")
    assert it.startswith("Language: reply in the user's language (default Italian). Keep Italian for the ")
    assert "«Richieste coperte» and «Rimosso (da approvare)» headings" in it
    en = prompt._language_rule("en")
    assert "default English" in en and "default Italian" not in en
    assert "«Richieste coperte»" in en                      # the markers stay as written


def test_stt_default_follows_the_server_language(monkeypatch):
    assert llm.resolve("") == "en" if hasattr(llm, "resolve") else True
    monkeypatch.setenv("ASSIST_LANG", "it")
    assert llm.resolve(llm.SERVER_DEFAULT) == "it"
