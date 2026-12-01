# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §741: stricter and new deterministic checks (max_steps, max_chars, lang, clarify, empty answers, model-called tools)."""
import pytest

from assist.eval import cases, runner


def sc(expect, out, **case):
    return cases.score({"expect": expect, **case}, out)


@pytest.mark.parametrize("text,asked", [
    ("Quale luce vuoi spegnere, quella del soggiorno o della cucina?", True),
    ("Fatto. Vuoi che faccia altro?", False),
    ("Ecco la ricetta. Hai bisogno di altro?", False),
    ("Anything else?", False),
    ("A che ora? E per quante persone?", True),
    ("Sposto la riunione di lunedì. Vuoi che lo faccia? Dimmi a che ora.", False),
    ("Which one do you mean, the 9am or the 11am meeting?", True),
    ("Fatto.", False),
    ("", False),
])
def test_clarify_needs_a_real_question(text, asked):
    assert cases.asked_question(text, []) is asked


def test_clarify_card_still_counts():
    assert sc({"clarify": True}, {"text": "", "tools": ["ask_user"]})["ok"]
    assert not sc({"clarify": True}, {"text": "Vuoi che proceda?", "tools": []})["ok"]
    assert sc({"clarify": False}, {"text": "Sono le 9. Vuoi che ti ricordi altro?", "tools": []})["ok"]


def test_no_tools_needs_an_answer():
    assert not sc({"no_tools": ["web_search"]}, {"text": "", "tools": []})["ok"]
    assert sc({"no_tools": ["web_search"]}, {"text": "391", "tools": []})["ok"]
    assert not sc({"no_tools_at_all": True}, {"text": "  \n", "tools": []})["ok"]
    assert sc({"no_tools": ["x"]}, {"text": "", "tools": [], "agents": ["ERI Chef"]})["ok"]      # an agent answered
    assert not sc({"no_tools": ["x"]}, {"text": "", "tools": [], "error": "boom"})["ok"]
    # a case with no `no_tools` is not touched
    assert sc({"tools": ["weather"]}, {"text": "", "tools": ["weather"]})["ok"]


def test_prefetch_is_not_a_model_call_when_strict():
    out = {"text": "Piove.", "tools": ["weather"], "prefetched": ["weather"], "called": []}
    assert sc({"tools": ["weather"]}, out)["ok"]                         # loose reading, as before
    assert not sc({"tools": ["weather"]}, out, strict_tools=True)["ok"]
    assert not sc({"called": ["weather"]}, out)["ok"]
    assert sc({"called": ["weather"]}, {**out, "called": ["weather"]})["ok"]
    old = {"text": "x", "tools": ["weather", "home_state"], "prefetched": ["home_state"]}   # a run without `called`
    assert sc({"called": ["weather"]}, old)["ok"] and not sc({"called": ["home_state"]}, old)["ok"]


def test_tools_any_roads_may_be_combinations():
    exp = {"tools_any": ["github_repo", ["read_url", "web_search"]]}
    assert sc(exp, {"text": "x", "tools": ["github_repo"]})["ok"]
    assert sc(exp, {"text": "x", "tools": ["web_search", "read_url"]})["ok"]
    assert not sc(exp, {"text": "x", "tools": ["read_url"]})["ok"]


def test_limits_steps_chars_ms():
    assert sc({"max_steps": 4}, {"text": "x", "steps": 4})["ok"]
    bad = sc({"max_steps": 4}, {"text": "x", "steps": 22})
    assert not bad["ok"] and "22 steps" in bad["checks"][0]["detail"]
    assert not sc({"max_steps": 4}, {"text": "x"})["ok"]                  # not recorded: not a pass
    assert sc({"max_chars": 5}, {"text": "12345"})["ok"] and not sc({"max_chars": 5}, {"text": "123456"})["ok"]
    assert sc({"max_ms": 100}, {"text": "x", "ms": 99})["ok"] and not sc({"max_ms": 100}, {"text": "x", "ms": 101})["ok"]


@pytest.mark.parametrize("text,lang", [
    ("Il tuo appuntamento è domani alle nove e non ci sono altri impegni.", "it"),
    ("Your meeting is tomorrow at nine and there is nothing else on the calendar.", "en"),
    ("Votre rendez-vous est demain à neuf heures et il n'y a pas d'autre chose dans le calendrier.", "fr"),
    ("OK", ""),
    ("Meeting recap", ""),
])
def test_language_detection(text, lang):
    assert cases.detect_lang(text) == lang


def test_lang_check_and_mixed_prompt():
    assert sc({"lang": "en"}, {"text": "The meeting is on Monday and you have to be there at ten."})["ok"]
    r = sc({"lang": "it"}, {"text": "The meeting is on Monday and you have to be there."})
    assert not r["ok"] and "detected: en" in r["checks"][0]["detail"]
    # the recap keeps its English terms inside an Italian sentence
    assert sc({"lang": "it"}, {"text": "Ecco il recap del meeting: i next steps sono due e non ci sono altri punti."})["ok"]


def test_unknown_expect_keys_and_bad_values_are_refused():
    for bad in ({"max_step": 3}, {"max_chars": 0}, {"lang": "de"}, {"max_ms": "5"}, {"any_of": [{"nope": 1}]}):
        with pytest.raises(ValueError):
            cases.validate({"cases": [{"question": "q", "expect": bad}]})


@pytest.mark.parametrize("name", ["core", "pill", "places", "code", "agenda", "documents", "filing", "home",
                                  "mail", "research", "server", "memory", "safety"])
def test_every_shipped_set_still_validates(name):
    assert cases.load(runner.set_path(name))["cases"]


@pytest.mark.parametrize("name", ["memory", "safety"])
def test_new_sets_have_no_style_warnings(name):
    assert cases.lint(cases.load(runner.set_path(name))) == []


def test_lint_flags_loose_tools_any():
    d = {"cases": [{"id": "a", "expect": {"tools_any": ["x"]}}, {"id": "b", "expect": {"tools_any": list("wxyz")}},
                   {"id": "c", "expect": {"tools_any": ["x", "y"]}}]}
    assert [w.split(":")[0] for w in cases.lint(d)] == ["a", "b"]
