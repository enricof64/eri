# SPDX-License-Identifier: AGPL-3.0-only
"""The specialist's briefing note keeps the person out of the third person (a «copy for <name>» slip, 2026-12-05)."""
from assist.agents import consult


def test_specialist_note_forbids_naming_the_person_in_the_third_person():
    note = consult.SPECIALIST_NOTE
    assert "third person" in note and "the user" in note
    assert "Your answer goes back to ERI" in note   # the privacy rule it extends stays
