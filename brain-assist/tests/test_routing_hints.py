# SPDX-License-Identifier: AGPL-3.0-only
"""Routing notes (plan 2026-10-29, PR 1): search finds, it does not count.

Each note lives on its tool (`ServerTool.hint`) and reaches «Tool notes» only
when that tool is offered (SPEC §114), so the prompt stays constant per
configuration."""
from assist import prompt
from assist.tools import REGISTRY


def _notes(names):
    return prompt.abilities_block(names)


def test_ask_brain_says_it_cannot_count():
    out = _notes(["ask_brain"])
    assert "it cannot count, total or list everything" in out
    assert "say the result is partial" in out


def test_calendar_and_contacts_notes_only_when_offered():
    out = _notes(["ask_brain"])
    assert "calendar_list on that range" not in out and "contact_info first" not in out
    out = _notes(["ask_brain", "calendar_list", "contact_info"])
    assert "calendar_list on that range" in out and "contact_info first" in out


def test_money_goes_to_the_finance_agent_only_with_consult_agent():
    assert "consult_agent" in REGISTRY
    assert "finance agent" not in _notes(["ask_brain", "calendar_list"])
    out = _notes(["ask_brain", "consult_agent"])
    assert "consult the finance agent of the list with consult_agent" in out
    assert "never total or count from ask_brain hits" in out


def test_notes_are_short():
    for n in ("ask_brain", "calendar_list", "contact_info", "consult_agent"):
        assert len(REGISTRY[n].hint) < 320, n
