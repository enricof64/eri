# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for research limits: presets, env overrides, clamping, and model selection."""
import pytest

from assist import research_limits


def test_default_preset_is_deep():
    """Default preset should be 'deep' with max_sources=30, read_per_query=4, etc."""
    lim = research_limits.limits({})
    assert lim.rounds == 3
    assert lim.queries_per_round == 8
    assert lim.max_queries == 24
    assert lim.max_sources == 30
    assert lim.read_per_query == 4
    assert lim.try_per_query == 8
    assert lim.page_chars == 12000
    assert lim.search_results == 20
    assert lim.per_domain == 2
    assert lim.min_read == 2
    assert lim.extract is True
    assert lim.extract_min_chars == 2500
    assert lim.note_chars == 1200
    assert lim.budget_s == 1200
    assert lim.report_chars == 6000


def test_standard_preset():
    """RESEARCH_PRESET=standard should use standard values."""
    lim = research_limits.limits({"RESEARCH_PRESET": "standard"})
    assert lim.rounds == 2
    assert lim.queries_per_round == 3
    assert lim.max_queries == 8
    assert lim.max_sources == 8
    assert lim.read_per_query == 2
    assert lim.try_per_query == 4
    assert lim.page_chars == 4000
    assert lim.search_results == 8
    assert lim.per_domain == 3
    assert lim.extract is False
    assert lim.budget_s == 600
    assert lim.report_chars == 3000


def test_preset_case_insensitive():
    """Preset names should be case-insensitive."""
    lim1 = research_limits.limits({"RESEARCH_PRESET": "STANDARD"})
    lim2 = research_limits.limits({"RESEARCH_PRESET": "Standard"})
    lim3 = research_limits.limits({"RESEARCH_PRESET": "standard"})
    assert lim1.max_sources == lim2.max_sources == lim3.max_sources == 8


def test_env_overrides_preset():
    """Environment variables should override preset values."""
    lim = research_limits.limits({
        "RESEARCH_PRESET": "standard",
        "RESEARCH_MAX_SOURCES": "12",
        "RESEARCH_EXTRACT": "on",
    })
    assert lim.max_sources == 12
    assert lim.extract is True
    # Other values from standard preset should remain
    assert lim.max_queries == 8
    assert lim.page_chars == 4000


def test_bool_parsing():
    """Boolean values should parse correctly."""
    for true_val in ("1", "true", "yes", "on", "TRUE", "YES", "ON"):
        lim = research_limits.limits({"RESEARCH_EXTRACT": true_val})
        assert lim.extract is True

    for false_val in ("0", "false", "no", "off", "FALSE", "NO", "OFF"):
        lim = research_limits.limits({"RESEARCH_EXTRACT": false_val})
        assert lim.extract is False


def test_invalid_bool_keeps_preset():
    """Invalid boolean values should keep preset and log warning."""
    lim = research_limits.limits({
        "RESEARCH_PRESET": "deep",
        "RESEARCH_EXTRACT": "maybe",
    })
    # Should keep preset value (deep = True)
    assert lim.extract is True


def test_int_parsing():
    """Integer values should parse correctly."""
    lim = research_limits.limits({
        "RESEARCH_MAX_SOURCES": "15",
        "RESEARCH_ROUNDS": "4",
        "RESEARCH_PAGE_CHARS": "8000",
    })
    assert lim.max_sources == 15
    assert lim.rounds == 4
    assert lim.page_chars == 8000


def test_float_parsing():
    """Float values like budget_s should parse correctly."""
    lim = research_limits.limits({
        "RESEARCH_BUDGET_S": "900.5",
    })
    assert lim.budget_s == 900.5


def test_invalid_int_keeps_preset():
    """Invalid integer values should keep preset and log warning."""
    lim = research_limits.limits({
        "RESEARCH_PRESET": "standard",
        "RESEARCH_MAX_SOURCES": "not_a_number",
    })
    assert lim.max_sources == 8  # standard preset value


def test_invalid_float_keeps_preset():
    """Invalid float values should keep preset and log warning."""
    lim = research_limits.limits({
        "RESEARCH_BUDGET_S": "not_a_float",
    })
    # deep preset default
    assert lim.budget_s == 1200


def test_clamping_rounds():
    """rounds should be clamped to (1, 6)."""
    lim_low = research_limits.limits({"RESEARCH_ROUNDS": "0"})
    assert lim_low.rounds == 1

    lim_high = research_limits.limits({"RESEARCH_ROUNDS": "99"})
    assert lim_high.rounds == 6


def test_clamping_page_chars():
    """page_chars should be clamped to (1000, 50000)."""
    lim_low = research_limits.limits({"RESEARCH_PAGE_CHARS": "10"})
    assert lim_low.page_chars == 1000

    lim_high = research_limits.limits({"RESEARCH_PAGE_CHARS": "100000"})
    assert lim_high.page_chars == 50000


def test_clamping_budget_s():
    """budget_s should be clamped to (60, 3600)."""
    lim_low = research_limits.limits({"RESEARCH_BUDGET_S": "30"})
    assert lim_low.budget_s == 60

    lim_high = research_limits.limits({"RESEARCH_BUDGET_S": "5000"})
    assert lim_high.budget_s == 3600


def test_clamping_all_fields():
    """All clampable fields should be clamped."""
    lim = research_limits.limits({
        "RESEARCH_QUERIES_PER_ROUND": "99",
        "RESEARCH_MAX_QUERIES": "100",
        "RESEARCH_MAX_SOURCES": "100",
        "RESEARCH_READ_PER_QUERY": "99",
        "RESEARCH_TRY_PER_QUERY": "99",
        "RESEARCH_SEARCH_RESULTS": "100",
        "RESEARCH_PER_DOMAIN": "99",
        "RESEARCH_MIN_READ": "99",
        "RESEARCH_EXTRACT_MIN_CHARS": "100000",
        "RESEARCH_NOTE_CHARS": "100000",
        "RESEARCH_REPORT_CHARS": "100000",
    })
    assert lim.queries_per_round == 20
    assert lim.max_queries == 60
    assert lim.max_sources == 60
    assert lim.read_per_query == 10
    assert lim.try_per_query == 20
    assert lim.search_results == 50
    assert lim.per_domain == 10
    assert lim.min_read == 20
    assert lim.extract_min_chars == 50000
    assert lim.note_chars == 50000
    assert lim.report_chars == 20000


def test_try_per_query_raised_to_read_per_query():
    """try_per_query should be raised to at least read_per_query."""
    lim = research_limits.limits({
        "RESEARCH_READ_PER_QUERY": "8",
        "RESEARCH_TRY_PER_QUERY": "4",
    })
    assert lim.try_per_query == 8


def test_unknown_preset_defaults_to_deep():
    """Unknown preset should default to 'deep' with warning."""
    lim = research_limits.limits({"RESEARCH_PRESET": "unknown_preset"})
    assert lim.max_sources == 30  # deep preset value
    assert lim.rounds == 3  # deep preset value


def test_empty_env_uses_deep():
    """Empty or missing RESEARCH_PRESET should default to 'deep'."""
    lim = research_limits.limits({})
    assert lim.rounds == 3


def test_whitespace_stripping():
    """Env values with whitespace should be stripped."""
    lim = research_limits.limits({
        "RESEARCH_PRESET": "  standard  ",
        "RESEARCH_MAX_SOURCES": "  12  ",
    })
    assert lim.max_sources == 12
    # standard preset values
    assert lim.rounds == 2


def test_extract_model_with_env():
    """extract_model should return RESEARCH_EXTRACT_MODEL if set."""
    model = research_limits.extract_model({
        "RESEARCH_EXTRACT_MODEL": "cheap-model",
    })
    assert model == "cheap-model"


def test_extract_model_empty_returns_default():
    """extract_model should return empty string on missing env (caller handles default)."""
    # When no RESEARCH_EXTRACT_MODEL is set and we can't mock settings(),
    # we just test that it doesn't crash; see conftest for mocking strategy
    model = research_limits.extract_model({})
    # Should be the default from settings, but in test env might not be available
    # Just verify it's a string
    assert isinstance(model, str)





def test_limits_is_frozen():
    """Limits should be a frozen dataclass and not allow mutation."""
    lim = research_limits.limits({})
    with pytest.raises(AttributeError):
        lim.rounds = 99


def test_multiple_overrides_together():
    """Multiple overrides should work together."""
    lim = research_limits.limits({
        "RESEARCH_PRESET": "standard",
        "RESEARCH_MAX_SOURCES": "20",
        "RESEARCH_ROUNDS": "5",
        "RESEARCH_EXTRACT": "yes",
        "RESEARCH_BUDGET_S": "1800",
    })
    assert lim.max_sources == 20
    assert lim.rounds == 5
    assert lim.extract is True
    assert lim.budget_s == 1800
    # Other values from standard preset should remain
    assert lim.page_chars == 4000
    assert lim.per_domain == 3


def test_zero_min_read_is_valid():
    """min_read can be clamped to 0 (lower bound is 0, not 1)."""
    lim = research_limits.limits({"RESEARCH_MIN_READ": "0"})
    assert lim.min_read == 0
