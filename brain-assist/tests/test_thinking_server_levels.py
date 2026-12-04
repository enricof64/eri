# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §831: the reasoning levels are SERVER-owned. A model's record lists its options (ids, order, labels,
default, which one is off) and the kwargs of each; any id the model lacks resolves to its default, never an error."""
import pytest

from assist import llm, model_registry as mr, thinking_presets

Q4 = {"preset": "qwen4"}
Q38 = {"preset": "qwen3.8"}


def _caps(raw, model="m"):
    return mr.caps(mr.parse_thinking(raw, "t", model))


def test_qwen38_golden_unchanged():
    th = mr.parse_thinking(Q38, "t", "m")
    c = mr.caps(th)
    assert c["reasoning_options"] == ["off", "low", "medium", "high"]
    assert c["reasoning_levels"] == ["low", "medium", "high"] and c["default_reasoning_option"] == "high"
    assert mr.resolve_thinking_kwargs(th, False, None) == {"enable_thinking": False}
    assert mr.resolve_thinking_kwargs(th, True, "low") == {"enable_thinking": True, "reasoning_effort": "low"}
    assert mr.resolve_thinking_kwargs(th, True, "medium") == {"enable_thinking": True, "reasoning_effort": "medium"}
    assert mr.resolve_thinking_kwargs(th, True, "high") == {"enable_thinking": True, "reasoning_effort": "xhigh"}
    assert mr.resolve_thinking_kwargs(th, True, None) == {"enable_thinking": True, "reasoning_effort": "xhigh"}


def test_qwen4_options_are_exactly_off_high_xhigh():
    c = _caps(Q4)
    assert c["reasoning_options"] == ["off", "high", "xhigh"]
    assert [d["id"] for d in c["reasoning_options_detail"]] == ["off", "high", "xhigh"]
    assert c["default_reasoning_option"] == "high"
    flags = {d["id"]: d for d in c["reasoning_options_detail"]}
    assert flags["off"]["off"] is True and flags["high"]["off"] is False and flags["high"]["default"] is True
    assert flags["high"]["label"]["en"] and flags["high"]["label"]["it"]
    # the per-id kwargs are server-only
    assert "kwargs" not in str(c)


def test_qwen4_kwargs_off_alone_and_levels_never_conflict():
    th = mr.parse_thinking(Q4, "t", "m")
    assert mr.resolve_thinking_kwargs(th, False, None) == {"enable_thinking": False}
    assert mr.resolve_thinking_kwargs(th, True, "high") == {"reasoning_effort": "high"}
    assert mr.resolve_thinking_kwargs(th, True, "xhigh") == {"reasoning_effort": "xhigh"}
    for junk in ("medium", "low", "minimal", "max", "off", "zzz"):
        kw = mr.resolve_thinking_kwargs(th, True, junk)
        assert kw == {"reasoning_effort": "high"}, junk
        assert "enable_thinking" not in kw


def test_clamp_option_for_qwen4_never_errors():
    c = _caps(Q4)
    for old in ("medium", "low", "junk", None):
        assert mr.clamp_option(old, c["reasoning_options"], c["default_reasoning_option"]) == "high"


def test_payload_gate_never_sends_conflicting_settings():
    assert thinking_presets.legal_kwargs({"enable_thinking": False, "reasoning_effort": "high"}) == {"enable_thinking": False}
    assert thinking_presets.legal_kwargs({"enable_thinking": True, "reasoning_effort": "off"}) == {"enable_thinking": False}
    assert thinking_presets.legal_kwargs({"reasoning_effort": "off"}) == {"enable_thinking": False}
    assert thinking_presets.legal_kwargs({"reasoning_effort": "xhigh"}) == {"reasoning_effort": "xhigh"}
    p = llm._payload([{"role": "user", "content": "x"}], None, "m", 64,
                     template_kwargs={"enable_thinking": False, "reasoning_effort": "high"})
    assert p["chat_template_kwargs"] == {"enable_thinking": False}


FAKE = {"model": "fake", "off": {"x": 0},
        "levels": {"a": {"k": "A"}, "b": {"k": "B"}, "c": {"k": "C"}},
        "default_level": "b",
        "labels": {"a": {"en": "Alpha"}, "off": {"en": "Nope", "fr": "Non"}}}


def test_fake_record_with_made_up_ids_is_rendered_and_resolved_without_hardcoding():
    th = mr.parse_thinking(FAKE, "t", "fake")
    c = mr.caps(th)
    assert c["reasoning_options"] == ["off", "a", "b", "c"]
    d = {x["id"]: x for x in c["reasoning_options_detail"]}
    assert d["a"]["label"] == {"en": "Alpha"}                  # the record's own wording
    assert d["c"]["label"] == {"en": "c"}                      # no label anywhere: the id
    assert d["off"]["label"]["fr"] == "Non" and d["b"]["default"] is True
    assert mr.resolve_thinking_kwargs(th, True, "c") == {"k": "C"}
    assert mr.resolve_thinking_kwargs(th, True, "high") == {"k": "B"}     # not offered: the default
    assert mr.clamp_option("medium", c["reasoning_options"], c["default_reasoning_option"]) == "b"


@pytest.mark.parametrize("raw", [Q4, Q38])
def test_effective_default_is_reported(raw):
    c = _caps(raw)
    assert c["default_reasoning_option"] in c["reasoning_options"]
