# SPDX-License-Identifier: AGPL-3.0-only
"""LLM-quality audit 2026-12-04, N2: the router, the pack triggers and the «no tool» safety net work in English and
French, not only Italian."""
from datetime import date

import pytest

from assist import router
from assist.tools import packs


@pytest.mark.parametrize("text,group,prefetch", [
    ("What's on my calendar tomorrow?", "calendar", "calendar_list"),
    ("Quels sont mes rendez-vous demain ?", "calendar", "calendar_list"),
    ("Do I have anything due this week?", "tasks", "task_list"),
    ("Which lights are on?", "home", "home_state"),
    ("Allume la lumière du salon", "home", "home_state"),
    ("What's the weather like in Paris?", "weather", "weather"),
    ("Quel temps fait-il à Lyon ?", "weather", "weather"),
])
def test_en_fr_requests_reach_their_group_and_prefetch(text, group, prefetch):
    r = router.route(text, today=date(2026, 12, 4))
    assert group in r.groups
    assert prefetch in [n for n, _ in r.prefetch]


@pytest.mark.parametrize("text", ["Where is my passport?", "Où est mon passeport ?", "When does my contract expire?",
                                  "Quand expire mon contrat ?", "Do I owe anything on the mortgage?"])
def test_personal_questions_in_en_fr_prefetch_memories(text):
    assert router.route(text).brain_intent is True


@pytest.mark.parametrize("text", ["hello there", "How are you?", "Merci beaucoup", "Tell me a joke"])
def test_small_talk_triggers_nothing(text):
    r = router.route(text)
    assert r.prefetch == [] and r.packs == [] and not r.brain_intent


def test_calendar_day_words_in_three_languages():
    d = date(2026, 12, 4)

    def span(t):
        (_, args), = [p for p in router.route(t, today=d).prefetch if p[0] == "calendar_list"]
        return args["start"], args["end"]
    assert span("my calendar tomorrow") == ("2026-12-05", "2026-12-06")
    assert span("mon agenda demain") == ("2026-12-05", "2026-12-06")
    assert span("my calendar the day after tomorrow") == ("2026-12-06", "2026-12-07")
    assert span("mon agenda après-demain") == ("2026-12-06", "2026-12-07")
    assert span("my calendar this week") == ("2026-12-04", "2026-12-11")
    assert span("mon agenda cette semaine") == ("2026-12-04", "2026-12-11")


def test_a_write_in_en_fr_is_not_prefetched_as_a_read():
    for t in ("Add milk to my to-do list", "Ajoute du lait à ma liste de tâches"):
        assert "task_list" not in [n for n, _ in router.route(t).prefetch]


@pytest.mark.parametrize("text,pack", [
    ("What's on my calendar tomorrow?", "agenda"),
    ("Quels sont mes rendez-vous demain ?", "agenda"),
    ("Show my unpaid invoices", "documents"),
    ("Trouve ma facture d'électricité", "documents"),
    ("Turn off the lights in the kitchen", "home"),
    ("Éteins les lumières du salon", "home"),
    ("Find a pharmacy near me", "places"),
    ("Une pharmacie près de moi", "places"),
])
def test_packs_preload_in_en_fr(text, pack):
    r = router.route(text)
    assert pack in packs.preload(text, r.groups) or pack in packs.preload_generous(text, r.groups)


@pytest.mark.parametrize("text", [
    "I don't have access to your calendar tool.",
    "I'm unable to access the mail tool right now.",
    "Je n'ai pas accès à votre calendrier.",
    "Je ne peux pas consulter votre agenda, aucun outil n'est disponible.",
    "Malheureusement, je ne peux pas envoyer de courriel.",
])
def test_no_tool_claims_in_en_fr_trigger_the_safety_net(text):
    assert packs.says_no_tool(text)


@pytest.mark.parametrize("text", ["Tomorrow you have two meetings.", "Demain vous avez deux réunions.",
                                  "Je n'ai pas compris votre question, pouvez-vous préciser ?"])
def test_ordinary_answers_do_not(text):
    assert not packs.says_no_tool(text)
