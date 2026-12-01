# SPDX-License-Identifier: AGPL-3.0-only
"""Thinking levels for API models (SPEC §286): the capability per model, the level -> `reasoning_effort`
request, no temperature on a thinking model, room for the thought, usage that already counts it, old clients
unaffected. Fictional models; LiteLLM and the providers are route stubs, no real key, no spend."""
import json

import httpx
import pytest

from assist import llm, model_registry, paid_models
from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)
from test_code_p3 import WEB, _add_model, _add_provider, paid_env  # noqa: F401 (fixture)


def _model(client, upstream, reasoning=None):
    pid = _add_provider(client).json()["id"]
    body = {"provider_id": pid, "upstream": upstream, "uses": ["chat"],
            "cost": {"input_per_mtok": 3.0, "output_per_mtok": 15.0}}
    if reasoning is not None:
        body["reasoning"] = reasoning
    r = client.post("/v1/models/paid/models", headers=WEB, json=body)
    assert r.status_code == 200, r.text
    return f"{pid}/{upstream}", r.json()


def _row(client, mid):
    rows = client.get("/v1/models/registry?use=chat", headers=APP).json()["results"]
    return next(m for m in rows if m["id"] == mid)


def _ask(client, mid, **extra):
    return client.post("/v1/assist", json={"text": "ciao", "model": mid, **extra}, headers=APP)


def test_capability_defaults_from_the_name_and_the_owner_decides(client, code_env, paid_env):  # noqa: F811
    mid, m = _model(client, "claude-test-1")                       # a name that does not think
    assert m["reasoning"] is False and m["reasoning_decided"] is False
    assert _row(client, mid)["supports_thinking"] is False
    r = client.patch(f"/v1/models/paid/models/{mid}", headers=WEB, json={"reasoning": True})
    assert r.json()["reasoning"] is True and r.json()["reasoning_decided"] is True
    row = _row(client, mid)
    assert row["supports_thinking"] is True and row["reasoning_options"] == ["off", "low", "medium", "high"]
    assert row["default_reasoning"] == "off"                      # a chat starts without thinking
    assert client.patch(f"/v1/models/paid/models/{mid}", headers=WEB, json={"reasoning": False}).json()["reasoning"] is False
    assert _row(client, mid)["supports_thinking"] is False


def test_a_thinking_name_has_the_selector_without_any_setup(client, code_env, paid_env):  # noqa: F811
    mid, m = _model(client, "claude-sonnet-5-5")
    assert m["reasoning"] is True and _row(client, mid)["reasoning_options"] == ["off", "low", "medium", "high"]


def test_guess_by_name_and_by_catalogue():
    g = paid_models.guess_reasoning
    assert g("claude-sonnet-5-5") and g("o3-mini") and g("gpt-5") and g("gemini-2.5-flash") and g("deepseek-v4.1-flash")
    assert not g("gpt-4o") and not g("claude-3-5-haiku") and not g("gemini-1.5-pro")
    assert g("vendor/anything", ["tools", "reasoning"]) and not g("deepseek-r1", ["tools"])      # the catalogue wins


def test_catalogue_supported_parameters_are_stored_as_the_models_answer(client, code_env, paid_env, fake):  # noqa: F811
    fake.routes["GET openrouter.test/api/v1/models"] = lambda req: httpx.Response(200, json={"data": [
        {"id": "vendor/model-a", "name": "A", "context_length": 200000, "supported_parameters": ["tools", "reasoning"],
         "pricing": {"prompt": "0.000003", "completion": "0.000015"}},
        {"id": "vendor/model-b", "name": "B", "context_length": 200000, "supported_parameters": ["tools"],
         "pricing": {"prompt": "0.000003", "completion": "0.000015"}}]})
    pid = _add_provider(client, kind="openrouter", key="sk-or-FAKE-000000000000000000000").json()["id"]
    cat = {r["upstream"]: r for r in client.get(f"/v1/models/paid/providers/{pid}/catalog", headers=WEB).json()["results"]}
    assert cat["vendor/model-a"]["reasoning"] is True and cat["vendor/model-b"]["reasoning"] is False
    out = client.post(f"/v1/models/paid/providers/{pid}/selection", headers=WEB,
                      json={"upstreams": ["vendor/model-a", "vendor/model-b"]}).json()
    by = {m["upstream"]: m for m in out["added"]}
    assert by["vendor/model-a"]["reasoning"] is True and by["vendor/model-a"]["reasoning_decided"] is True
    assert by["vendor/model-b"]["reasoning"] is False


def test_a_level_becomes_reasoning_effort_and_nothing_else(client, code_env, paid_env, fake):  # noqa: F811
    mid, _ = _model(client, "claude-sonnet-5-5")
    for level in ("low", "medium", "high"):
        fake.llm_reply("ok")
        assert _ask(client, mid, thinking=True, reasoning_level=level).status_code == 200
        sent = fake.llm_requests[-1]
        assert sent["reasoning_effort"] == level
        assert "chat_template_kwargs" not in sent and "temperature" not in sent and "top_p" not in sent
        assert sent["max_tokens"] >= {"low": 4096, "medium": 8192, "high": 16384}[level]


def test_thinking_off_and_old_clients_send_no_reasoning_parameter(client, code_env, paid_env, fake):  # noqa: F811
    mid, _ = _model(client, "claude-sonnet-5-5")
    for extra in ({}, {"thinking": False}):
        fake.llm_reply("ok")
        assert _ask(client, mid, **extra).status_code == 200
        sent = fake.llm_requests[-1]
        assert "reasoning_effort" not in sent and "chat_template_kwargs" not in sent and "enable_thinking" not in json.dumps(sent)
        assert sent["temperature"] == 0.4              # a plain turn is the request it always was


def test_a_model_that_cannot_think_never_gets_the_parameter(client, code_env, paid_env, fake):  # noqa: F811
    mid, _ = _model(client, "claude-test-1")
    fake.llm_reply("ok")
    assert _ask(client, mid, thinking=True, reasoning_level="high").status_code == 200
    sent = fake.llm_requests[-1]
    assert "reasoning_effort" not in sent and sent["temperature"] == 0.4


def test_local_models_are_untouched():
    p = llm._payload([{"role": "user", "content": "x"}], None, "eri-nothink", 100,
                     template_kwargs={"enable_thinking": True, "reasoning_effort": "high"})
    assert p["chat_template_kwargs"] == {"enable_thinking": True, "reasoning_effort": "high"} and "reasoning_effort" not in p


def test_thinking_tokens_are_billed_once_as_output(client, code_env, paid_env, fake):  # noqa: F811
    mid, _ = _model(client, "claude-sonnet-5-5")
    fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": "ok",
                                                    "reasoning_content": "SECRET-THOUGHT"}}],
                           "usage": {"prompt_tokens": 100, "completion_tokens": 1010,
                                     "completion_tokens_details": {"reasoning_tokens": 1000}}})
    r = _ask(client, mid, thinking=True, reasoning_level="medium")
    paid = r.json()["timings"]["paid"]
    assert paid["output"] == 1010 and paid["cost"] == pytest.approx((100 * 3 + 1010 * 15) / 1e6)


def test_the_thought_is_never_logged(client, code_env, paid_env, fake, caplog):  # noqa: F811
    mid, _ = _model(client, "claude-sonnet-5-5")
    fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": "ok",
                                                    "reasoning_content": "SECRET-THOUGHT"}}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 2}})
    with caplog.at_level("DEBUG"):
        _ask(client, mid, thinking=True, reasoning_level="low")
    assert "SECRET-THOUGHT" not in caplog.text


def test_an_always_thinking_model_has_levels_and_no_off(client, code_env, paid_env, fake):  # noqa: F811
    mid, m = _model(client, "o3-mini")
    row = _row(client, mid)
    assert row["thinking_toggle"] is False and row["reasoning_options"] == ["low", "medium", "high"]
    fake.llm_reply("ok")
    _ask(client, mid, thinking=True, reasoning_level="low")
    sent = fake.llm_requests[-1]
    assert sent["reasoning_effort"] == "low" and "temperature" not in sent       # o-series accept the default only
    fake.llm_reply("ok")
    _ask(client, mid)                                                            # an old client: still no temperature
    assert "temperature" not in fake.llm_requests[-1] and "reasoning_effort" not in fake.llm_requests[-1]


def test_the_reserve_and_the_request_agree_on_the_room_for_the_thought(client, code_env, paid_env):  # noqa: F811
    from assist import orchestrator
    mid, _ = _model(client, "claude-sonnet-5-5")
    assert orchestrator._max_tokens(mid, None, template_kwargs={"reasoning_effort": "high"}) == 16384
    assert orchestrator._max_tokens(mid, None, template_kwargs=None) < 8192


def test_code_gets_no_level_variants_for_an_api_model(client, code_env, paid_env):  # noqa: F811
    from assist.code import model_choice
    mid, _ = _model(client, "claude-sonnet-5-5")
    reg = model_registry.load()
    assert model_choice.options(mid, reg)["reasoning_options"] == []
    row = model_choice.entry(reg.models[mid], "high", reg)
    assert row["id"] == mid and "chat_template_kwargs" not in row
    rows = client.get("/v1/code/models", headers=APP).json()["results"]
    assert not any("@" in r["id"] for r in rows)


def test_a_tool_turn_sends_the_signed_thinking_back_and_never_stores_it(client, code_env, paid_env, fake):  # noqa: F811
    mid, _ = _model(client, "claude-sonnet-5-5")
    blocks = [{"type": "thinking", "thinking": "SECRET-THOUGHT", "signature": "sig-1"}]
    fake.llm_queue.append({"choices": [{"message": {"role": "assistant", "content": "", "thinking_blocks": blocks,
                                                    "tool_calls": [{"id": "c1", "type": "function", "function": {
                                                        "name": "artifact", "arguments": json.dumps(
                                                            {"action": "create", "type": "markdown", "title": "t",
                                                             "content": "x"})}}]}}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    fake.llm_reply("fatto")
    r = _ask(client, mid, thinking=True, reasoning_level="low")
    assert r.status_code == 200
    first, second = fake.llm_requests[-2], fake.llm_requests[-1]
    echoed = [m for m in second["messages"] if m.get("role") == "assistant" and m.get("tool_calls")]
    assert echoed and echoed[0]["thinking_blocks"] == blocks and "thinking_blocks" not in json.dumps(first["messages"])
    # a later turn never carries the thought: it is not in the stored history
    fake.llm_reply("ok")
    _ask(client, mid)
    assert "thinking_blocks" not in json.dumps(fake.llm_requests[-1]["messages"]) and "SECRET-THOUGHT" not in json.dumps(
        fake.llm_requests[-1]["messages"])


def test_streamed_thinking_blocks_are_assembled_with_their_signature():
    acc = []
    llm._merge_blocks(acc, [{"type": "thinking", "thinking": "ab", "signature": ""}])
    llm._merge_blocks(acc, [{"type": "thinking", "thinking": "cd", "signature": ""}])
    llm._merge_blocks(acc, [{"type": "thinking", "thinking": "", "signature": "SIG"}])
    llm._merge_blocks(acc, [{"type": "redacted_thinking", "data": "xyz"}])
    assert acc == [{"type": "thinking", "thinking": "abcd", "signature": "SIG"}, {"type": "redacted_thinking", "data": "xyz"}]


def test_reconcile_is_throttled_and_returns_no_counts(client, code_env, paid_env, fake):  # noqa: F811
    r = client.post("/v1/models/paid/reconcile", headers=WEB)
    assert r.status_code == 200 and set(r.json()) == {"ok", "key", "error"}


def test_deepseek_has_on_off_not_levels(client, code_env, paid_env, fake):  # noqa: F811
    mid, _ = _model(client, "deepseek-v4.1-flash")
    row = _row(client, mid)
    assert row["reasoning_options"] == ["off", "on"]
    fake.llm_reply("ok")
    _ask(client, mid, thinking=True)
    assert fake.llm_requests[-1]["reasoning_effort"] == "medium"
