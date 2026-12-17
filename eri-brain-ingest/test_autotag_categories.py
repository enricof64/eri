# SPDX-License-Identifier: MPL-2.0
"""ERI_CATEGORIES in the auto-tagger: the prompt lists the install's buckets, a category outside the list is dropped."""
from test_support import ING  # noqa: F401
from ingest_core import autotag


def test_default_prompt_has_five_generic_buckets(monkeypatch):
    monkeypatch.delenv("ERI_CATEGORIES", raising=False)
    f = autotag.category_prompt_fields()
    assert f["categories"] == "personal|work|health|finance|travel" and f["count"] == "five"
    text = autotag.AUTOTAG_PROMPT.format(title="t", excerpt="e", **f)
    assert "homelab" not in text and "coding" not in text
    assert "<personal|work|health|finance|travel>" in text and 'personal = everything else' in text


def test_configured_list_reaches_the_prompt(monkeypatch):
    monkeypatch.setenv("ERI_CATEGORIES", "personal,homelab,coding")
    f = autotag.category_prompt_fields()
    text = autotag.AUTOTAG_PROMPT.format(title="t", excerpt="e", **f)
    assert "<personal|homelab|coding>" in text and "three values" in text
    assert "homelab = servers" in text and "coding = software" in text


def test_first_word_is_the_fallback_without_personal(monkeypatch):
    monkeypatch.setenv("ERI_CATEGORIES", "alpha,beta")
    f = autotag.category_prompt_fields()
    assert f["fallback"] == "alpha" and "alpha = everything else" in f["category_help"]
