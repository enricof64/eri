# SPDX-License-Identifier: AGPL-3.0-only
"""Italian sanity suite: the path the Italian-speaking household runs (`ASSIST_LANG=it`).

The suite runs on the product default, English. This small file runs on Italian
(module-level `lang("it")` marker) and covers what a person reads: user texts,
the system prompt, the briefing, the notifications. CI also runs it once with
`ASSIST_TEST_LANG=it` set for the whole process (see tests/conftest.py), so
code that reads the language at import time is caught too. Keep it small."""
import asyncio
import os

import pytest

from assist import jobs, lang, needs_you, prompt, user_texts
from assist.auth import Principal
from assist.mcp_client import texts as mcp_texts
from assist.schedules import texts as sched_texts

pytestmark = pytest.mark.lang("it")

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")


def test_every_text_module_follows_the_server_language():
    assert lang.default_lang() == "it"
    for mod in (user_texts, needs_you, mcp_texts, sched_texts):
        assert mod.lang() == "it", mod.__name__


def test_user_texts_are_italian():
    assert user_texts.t("proposal_push_title") == "Proposta in attesa"
    assert "aspetta la tua decisione" in user_texts.t("proposal_push_body", agent="ERI")


def test_notification_texts_are_italian():
    assert mcp_texts.t("approval_title_short", assistant="ERI") == "ERI chiede conferma"
    assert mcp_texts.t("approval_unnamed", label="x").startswith("Bersaglio non indicato")
    assert sched_texts.t("failed", name="n") == "Non riuscito: n"


def test_system_prompt_language_rule_is_italian():
    assert "(default Italian)" in prompt._language_rule(lang.default_lang())
    text = asyncio.run(prompt.system_prompt(ALICE))
    assert "Language: reply in the user's language" in text
    if os.environ.get("ASSIST_TEST_LANG") == "it":      # the CI step: the module was imported on `it`
        assert "(default Italian)" in text


def test_briefing_fallback_is_italian():
    assert jobs._briefing_fallback({}) == "Niente in agenda oggi."
    assert jobs._briefing_fallback({"serve_a_te": ["A", "B"]}) == "Serve a te: A; B"
