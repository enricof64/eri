# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §199: sampling profiles of the local model."""
from assist import llm, sampling


def test_profile_for_defaults_and_unknown():
    assert sampling.profile_for({}, "chat") == "bilanciato"
    assert sampling.profile_for({}, "code") == "preciso"
    assert sampling.profile_for({"sampling_chat": "creativo"}, "chat") == "creativo"
    assert sampling.profile_for({"sampling_chat": "nope"}, "chat") == "bilanciato"


def test_params_thinking_vs_plain():
    assert sampling.params("bilanciato", True) == {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0}
    plain = sampling.params("bilanciato", False)
    assert plain["temperature"] == 0.7 and plain["top_p"] == 0.8 and plain["presence_penalty"] == 0.5
    assert sampling.params("???", True) == {}


def test_payload_uses_profile_only_when_set_and_local(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: m == "paid")
    monkeypatch.setattr(llm, "_alias_thinks", lambda m: m == "eri-high")
    base = llm._payload([], None, "eri-nothink", 10)
    assert base["temperature"] == 0.4 and "top_k" not in base           # no profile: legacy value
    tok = llm.SAMPLING.set("bilanciato")
    try:
        assert llm._payload([], None, "eri-nothink", 10)["temperature"] == 0.7
        think = llm._payload([], None, "eri-high", 10)
        assert think["temperature"] == 1.0 and think["top_k"] == 20
        assert "top_k" not in llm._payload([], None, "paid", 10)         # an API model keeps its defaults
    finally:
        llm.SAMPLING.reset(tok)
    assert llm._payload([], None, "eri-nothink", 10)["temperature"] == 0.4


def test_code_entry_carries_the_profile_for_local_models_only(monkeypatch):
    from assist import chat_prefs, model_registry as mr
    from assist.code import model_choice
    monkeypatch.setattr(chat_prefs, "get", lambda u: {"sampling_code": "creativo"})
    local = mr.Model.__new__(mr.Model)
    object.__setattr__(local, "paid", False)
    row = model_choice.with_sampling({"id": "x"}, local, mr.REASONING_ON, "enrico")
    assert row["sampling"] == sampling.params("creativo", True)
    off = model_choice.with_sampling({"id": "x"}, local, mr.REASONING_OFF, "enrico")
    assert off["sampling"] == sampling.params("creativo", False)
    paid = mr.Model.__new__(mr.Model)
    object.__setattr__(paid, "paid", True)
    assert "sampling" not in model_choice.with_sampling({"id": "x"}, paid, None, "enrico")


def test_tool_steps_never_get_a_presence_penalty(monkeypatch):
    monkeypatch.setattr(llm, "_is_cloud", lambda m: False)
    monkeypatch.setattr(llm, "_alias_thinks", lambda m: False)
    tok = llm.SAMPLING.set("creativo")
    try:
        with_tools = llm._payload([], [{"type": "function", "function": {"name": "x"}}], "eri-nothink", 10)
        assert with_tools["presence_penalty"] == 0.0 and with_tools["temperature"] == 0.9   # temperature kept
        assert llm._payload([], None, "eri-nothink", 10)["presence_penalty"] == 0.8
    finally:
        llm.SAMPLING.reset(tok)
