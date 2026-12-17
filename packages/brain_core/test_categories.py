# SPDX-License-Identifier: MPL-2.0
from brain_core import categories as c


def test_default_is_five_generic_buckets():
    assert c.categories({}) == ["personal", "work", "health", "finance", "travel"]
    assert "homelab" not in c.categories({}) and "coding" not in c.categories({})
    assert c.is_configured({}) is False


def test_parse_normalises_and_dedupes():
    assert c.parse(" A, b ,a;C ,, bad word,x" ) == ["a", "b", "c", "x"]
    assert c.parse("") == [] and c.parse(None) == []


def test_configured_list_wins_and_garbage_falls_back():
    env = {"ERI_CATEGORIES": "personal,homelab,coding"}
    assert c.categories(env) == ["personal", "homelab", "coding"] and c.is_configured(env)
    assert c.categories({"ERI_CATEGORIES": "!!, ??"}) == list(c.DEFAULT_CATEGORIES)


def test_normalize_and_fallback():
    env = {"ERI_CATEGORIES": "alpha,beta"}
    assert c.normalize(" BETA ", env) == "beta" and c.normalize("gamma", env) is None
    assert c.fallback(env) == "alpha" and c.fallback({}) == "personal"
    assert c.pipe(env) == "alpha|beta" and c.pattern(env) == "^(alpha|beta)$"
