# SPDX-License-Identifier: AGPL-3.0-only
import math

import pytest

from brain_core.embed_dims import (EmbedConfigError, EmbedDimensionError, EmbedDims, dimension_help, load)


def test_default_is_unchanged_for_bge_m3():
    d = load({"EMBED_MODEL": "bge-m3"})
    assert d.mode == "auto" and d.target == 1024 and not d.send_dimensions
    assert d.apply({"model": "bge-m3"}) == {"model": "bge-m3"}      # nothing new on the wire
    v = [0.5] * 1024
    assert d.fit(v) == v


@pytest.mark.parametrize("m", ["text-embedding-3-small", "text-embedding-3-large", "openai/text-embedding-3-small",
                               "azure/Text-Embedding-3-Large"])
def test_auto_allow_list_sends_dimensions(m):
    d = load({"EMBED_MODEL": m})
    assert d.send_dimensions and d.apply({})["dimensions"] == 1024


def test_unknown_model_is_not_guessed_but_can_be_forced():
    assert not load({"EMBED_MODEL": "voyage-3-large"}).send_dimensions
    assert load({"EMBED_MODEL": "voyage-3-large", "EMBED_DIMENSIONS_MODE": "api"}).send_dimensions
    assert not load({"EMBED_MODEL": "text-embedding-3-small", "EMBED_DIMENSIONS_MODE": "off"}).send_dimensions


def test_truncate_cuts_and_normalises():
    d = load({"EMBED_MODEL": "x", "EMBED_DIMENSIONS_MODE": "truncate"})
    out = d.fit([3.0] * 3072)
    assert len(out) == 1024 and math.isclose(math.sqrt(sum(x * x for x in out)), 1.0)
    with pytest.raises(EmbedDimensionError):
        d.fit([1.0] * 512)                      # never padded


@pytest.mark.parametrize("mode", ["auto", "api", "off"])
def test_wrong_width_names_the_fix(mode):
    d = EmbedDims(model="text-embedding-3-small", mode=mode)
    with pytest.raises(EmbedDimensionError) as e:
        d.fit([0.1] * 1536)
    msg = str(e.value)
    assert "1536" in msg and "1024" in msg and "EMBED_DIMENSIONS_MODE=api" in msg and "--with-models" in msg


def test_unsupported_values_are_refused():
    with pytest.raises(EmbedConfigError):
        load({"EMBED_DIMENSIONS": "1536"})
    with pytest.raises(EmbedConfigError):
        load({"EMBED_DIMENSIONS_MODE": "magic"})
    with pytest.raises(EmbedConfigError):
        load({"EMBED_DIMENSIONS": "abc"})
    assert load({"EMBED_DIMENSIONS": "1024"}).target == 1024


def test_help_text_has_no_vector():
    assert "0.1" not in dimension_help("m", 1536)
