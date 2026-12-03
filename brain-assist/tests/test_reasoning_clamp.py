# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §831: Qwen exposes low/medium/high and NOT xhigh; a level a model lacks is mapped to the nearest it has,
never sent to the backend as an error; ERI Code does not follow the chat's new reasoning default."""
import json

from assist import model_registry as mr
from assist.code import model_choice as mc

QWEN = {"preset": "qwen3.8"}


def test_nearest_level():
    assert mr.nearest_level("xhigh", ["low", "medium", "high"]) == "high"
    assert mr.nearest_level("max", ["low", "medium", "high"]) == "high"
    assert mr.nearest_level("minimal", ["low", "medium", "high"]) == "low"
    assert mr.nearest_level("high", ["low", "medium", "high"]) == "high"
    assert mr.nearest_level("xhigh", ["low", "medium"]) == "medium"
    assert mr.nearest_level("turbo", ["low", "high"]) == ""          # not a known level: no guess
    assert mr.nearest_level("high", []) == ""
    assert mr.nearest_level("medium", ["low", "high"]) == "low"      # a tie goes to the lower level


def test_clamp_option():
    opts = ["off", "low", "medium", "high"]
    assert mr.clamp_option("xhigh", opts) == "high"
    assert mr.clamp_option("off", opts) == "off"
    assert mr.clamp_option("on", opts) is None
    assert mr.clamp_option(None, opts) is None


def test_qwen_levels_never_include_xhigh_or_max():
    th = mr.parse_thinking({"model": "qwen-x", "off": {"enable_thinking": False},
                            "levels": {"low": {"reasoning_effort": "low"}, "high": {"reasoning_effort": "xhigh"},
                                       "xhigh": {"reasoning_effort": "xhigh"}, "max": {"reasoning_effort": "xhigh"}},
                            "default_level": "xhigh"}, "t", "qwen-x")
    assert list(th["levels"]) == ["low", "high"] and th["default_level"] == "high"
    assert list(th["kwargs"]["levels"]) == ["low", "high"]
    assert mr.caps(th)["reasoning_options"] == ["off", "low", "high"]


def test_qwen_preset_is_low_medium_high_with_high_default():
    c = mr.caps(mr.parse_thinking(QWEN, "t", "base"))
    assert c["reasoning_levels"] == ["low", "medium", "high"] and c["default_reasoning_level"] == "high"


def test_a_model_that_supports_xhigh_keeps_it():
    th = mr.parse_thinking({"model": "claude-x", "off": {},
                            "levels": {"low": {"reasoning_effort": "low"}, "xhigh": {"reasoning_effort": "xhigh"}},
                            "default_level": "low"}, "t", "claude-x")
    assert list(th["levels"]) == ["low", "xhigh"]


def test_resolvers_clamp_an_unsupported_level():
    th = mr.parse_thinking(QWEN, "t", "base")
    assert mr.resolve_thinking_kwargs(th, True, "xhigh") == {"enable_thinking": True, "reasoning_effort": "xhigh"}  # = high
    assert mr.resolve_thinking_kwargs(th, True, "xhigh") == mr.resolve_thinking_kwargs(th, True, "high")
    assert mr.resolve_thinking_kwargs(th, True, "minimal") == mr.resolve_thinking_kwargs(th, True, "low")
    alias = {"off": "a-off", "on": "a-med", "levels": {"low": "a-low", "medium": "a-med"}, "default_level": "medium"}
    assert mr.resolve_thinking(alias, True, "xhigh") == "a-med"


def test_code_default_option_ignores_the_new_chat_default_until_saved(monkeypatch, tmp_path):
    prefs = tmp_path / "chat_prefs.json"
    prefs.write_text(json.dumps({"users": {"saved": {"reasoning_default": True, "reasoning_level": "medium"}}}))
    monkeypatch.setenv("CHAT_PREFS_STORE", str(prefs))
    monkeypatch.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8", "model": "base-27b"}))
    monkeypatch.setenv("ASSIST_MODEL", "base-nothink")
    from assist import chat_prefs, config
    config.reset()
    mr.reset()
    try:
        # nobody saved anything: the chat default (True) does not make a Code session start thinking
        assert mc.default_option("base-nothink", chat_prefs.get("nobody"), person="nobody") == "off"
        # a person who saved «on at medium» keeps that, and xhigh stored by an older client maps to the nearest
        assert mc.default_option("base-nothink", chat_prefs.get("saved"), person="saved") == "medium"
        assert mc.default_option("base-nothink", {"reasoning_default": True, "reasoning_level": "xhigh"}) == "high"
    finally:
        config.reset()
        mr.reset()


# ── SPEC §828: the default reasoning is a setting per model ─────────────────

def _paid(**kw):
    from assist import paid_models
    return mr.parse_thinking(paid_models.thinking_config("p/claude-x", "claude-x", kw.get("can_disable")), "t", "p/claude-x")


def test_class_defaults_local_recommended_and_api_medium():
    local = mr.caps(mr.parse_thinking(QWEN, "t", "base"))
    assert local["default_reasoning_option"] == "high" and local["can_disable_thinking"] is True
    api = mr.caps(_paid())
    assert api["default_reasoning_option"] == "medium" and api["reasoning_options"] == ["off", "low", "medium", "high"]


def test_a_models_own_default_overrides_the_class_default():
    th = mr.apply_default(mr.parse_thinking(QWEN, "t", "base"), "low")
    assert mr.caps(th)["default_reasoning_option"] == "low" and mr.caps(th)["default_reasoning_level"] == "low"
    # the request without a level (the app's «on») resolves to that level too
    assert mr.resolve_thinking_kwargs(th, True, None) == {"enable_thinking": True, "reasoning_effort": "low"}
    off = mr.caps(mr.apply_default(_paid(), "off"))
    assert off["default_reasoning_option"] == "off" and off["default_reasoning_level"] == "medium"
    assert mr.caps(mr.apply_default(_paid(), "xhigh"))["default_reasoning_option"] == "high"     # nearest it supports
    assert mr.caps(mr.apply_default(_paid(), ""))["default_reasoning_option"] == "medium"        # cleared = class default


def test_a_model_that_cannot_disable_thinking_never_defaults_to_off():
    th = _paid(can_disable=False)
    c = mr.caps(th)
    assert "off" not in c["reasoning_options"] and c["can_disable_thinking"] is False
    assert mr.caps(mr.apply_default(th, "off"))["default_reasoning_option"] == "medium"
    # the name table still says what it always said: an o-series / gpt-oss / R1 model has no «off»
    from assist import paid_models
    c2 = mr.caps(mr.parse_thinking(paid_models.thinking_config("p/o3", "o3"), "t", "p/o3"))
    assert c2["can_disable_thinking"] is False and "off" not in c2["reasoning_options"]
    # unknown model, nothing declared: it can be disabled (default true)
    assert mr.caps(_paid())["can_disable_thinking"] is True


def test_paid_model_page_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("PAID_MODELS_STORE", str(tmp_path / "p.sqlite"))
    from assist import paid_models
    m = {"id": "p/claude-x", "upstream": "claude-x", "reasoning": 1, "default_reasoning": "high", "can_disable": None}
    r = paid_models.reasoning_settings(m)
    assert r["reasoning_options"] == ["off", "low", "medium", "high"]
    assert r["default_reasoning_level"] == "high" and r["effective_reasoning_level"] == "high"
    assert paid_models.reasoning_settings({**m, "default_reasoning": None})["effective_reasoning_level"] == "medium"
    assert paid_models.reasoning_settings({**m, "reasoning": 0})["reasoning_options"] == []
    assert paid_models.reasoning_settings({**m, "can_disable": 0})["can_disable_decided"] is True


def test_local_model_default_is_stored_and_read(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setenv("LOCAL_MODELS_STORE", str(tmp_path / "l.json"))
    from assist import local_models
    asyncio.run(local_models.patch_model("owner", "base-nothink", {"default_reasoning_level": "medium"}))
    assert local_models.stored("base-nothink")["default_reasoning"] == "medium"
    asyncio.run(local_models.patch_model("owner", "base-nothink", {"default_reasoning_level": ""}))
    assert "default_reasoning" not in local_models.stored("base-nothink")
    import pytest
    with pytest.raises(local_models.LocalModelsError):
        asyncio.run(local_models.patch_model("owner", "base-nothink", {"default_reasoning_level": "turbo"}))
