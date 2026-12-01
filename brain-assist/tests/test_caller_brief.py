# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §189.32: the caller brief shown in ERI Telefono's call screen."""
from datetime import date

from assist import caller_brief as cb

T = date(2026, 11, 9)


def test_clean_strips_tags_headers_and_provenance():
    raw = ("[wa-analisi 2026-09] Fatti dalla cronologia WhatsApp: Ama il trekking in montagna. "
           "Estratti dalle chat e fusi il 2026-09-09, approvati dall'utente.")
    assert cb.clean(raw) == "Ama il trekking in montagna."
    assert cb.clean("<p>Ciao <b>Anna</b></p>") == "Ciao Anna"
    assert cb.clean(None) == ""


def test_relative_dates_in_italian():
    assert cb.relative("2026-11-09", T) == "oggi"
    assert cb.relative("2026-11-08", T) == "ieri"
    assert cb.relative("2026-11-05", T) == "4 giorni fa"
    assert cb.relative("2026-10-31", T) == "una settimana fa"
    assert cb.relative("2026-10-06", T) == "un mese fa"
    assert cb.relative("2026-06-01", T) == "5 mesi fa"
    assert cb.relative("2024-01-01", T) == "2 anni fa"
    assert cb.relative("nope", T) == ""


def test_brief_is_three_clean_lines():
    contact = {
        "last_talk": {"source": "activity", "date": "2026-10-06",
                      "text": "[wa-analisi 2026-09] Parlato della caldaia da sistemare. Poi altro."},
        "open_tasks": [{"title": "Chiamare il tecnico"}, {"title": "Comprare il regalo"}, {"title": "Terzo"}],
        "description": "", "notes": [{"body": "Fatti dalla cronologia WhatsApp: Lavora in ospedale. "
                                              "Estratti dalle chat e fusi il 2026-09-09."}],
    }
    b = cb.build(contact, T)
    assert b["lines"][0] == "Sentiti un mese fa: Parlato della caldaia da sistemare"
    assert b["lines"][1] == "Da fare: Chiamare il tecnico; Comprare il regalo (+1)"
    assert b["lines"][2] == "Lavora in ospedale"
    assert len(b["lines"]) == 3
    assert not any("[" in x or "fusi" in x or "2026-09" in x for x in b["lines"])


def test_brief_without_data_is_empty():
    assert cb.build({}, T)["lines"] == []


def test_long_sentences_are_cut_on_a_word():
    s = cb.first_sentence("parola " * 40, 30)
    assert s.endswith("…") and len(s) <= 30
