# SPDX-License-Identifier: AGPL-3.0-only
"""One-line model descriptions for the picker (SPEC §723): explicit wins, the tier of the name otherwise, none if the
name says nothing. Fictional ids only."""
from assist import model_blurbs as mb
from assist import model_registry as mr


def test_explicit_description_wins_and_is_trimmed():
    assert mb.clean("  hello  ") == {"it": "hello", "en": "hello"}
    assert mb.clean({"it": "ciao", "en": "hi", "fr": "x"}) == {"it": "ciao", "en": "hi"}
    assert mb.clean({"it": "x" * 500})["it"] == "x" * mb.MAX
    assert mb.clean(5) is None and mb.clean("") is None and mb.clean({}) is None
    assert mb.lookup("Claude Opus 9", "o", {"it": "mio", "en": "mine"}) == {"it": "mio", "en": "mine"}


def test_name_tiers_and_silence():
    assert "veloce" in mb.lookup("Foo 1 Flash", "foo/flash")["it"]
    assert "Claude" in mb.lookup("Claude Opus 9", "x")["en"]
    assert "flagship" in mb.lookup("Bar Prime", "bar")["en"]
    assert mb.lookup("Gemini 4 Hydrogen", "g/hydrogen") is None      # the name says nothing: no sentence
    assert mb.lookup("Local 27B", "local-27b") is None


def test_the_registry_file_carries_the_description_to_the_picker_row():
    reg, _ = mr.parse({"providers": [{"id": "litellm", "kind": "litellm"}],
                       "models": [{"id": "m1", "provider": "litellm", "label": "Plain", "uses": ["chat"],
                                   "description": {"it": "uno", "en": "one"}},
                                  {"id": "m2", "provider": "litellm", "label": "Foo Flash", "uses": ["chat"]},
                                  {"id": "m3", "provider": "litellm", "label": "Quiet", "uses": ["chat"]}],
                       "defaults": {}})
    rows = {r["id"]: r for r in mr.visible("enrico", "chat", reg)}
    assert rows["m1"]["description"] == {"it": "uno", "en": "one"}
    assert "Flash" not in rows["m2"]["description"]["en"] and rows["m2"]["description"]["it"]
    assert "description" not in rows["m3"]
