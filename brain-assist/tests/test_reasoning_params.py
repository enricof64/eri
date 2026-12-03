# SPDX-License-Identifier: AGPL-3.0-only
"""Reasoning as request parameters (SPEC §37.3.2): params form, API fields, outgoing kwargs."""
import json
import pytest

from assist import model_registry
from conftest import bearer
from test_code import APP, code_env  # noqa: F401  (fixture)


@pytest.fixture
def params_env(monkeypatch, tmp_path):
    """Env with ASSIST_REASONING_PARAMS configured."""
    monkeypatch.setenv("ASSIST_MODEL", "base-nothink")
    monkeypatch.setenv("ASSIST_MODEL_DEEP", "base-high")
    monkeypatch.setenv("MODEL_REGISTRY_FILE", "")
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    from assist import config
    config.reset()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    model_registry.reset()


class TestParseThinkingParams:
    """Test parse_thinking: params form normalised output."""

    def test_parse_thinking_params_basic(self):
        """Params form with model, off, levels."""
        result = model_registry.parse_thinking({
            "model": "qwen38-27b",
            "off": {"enable_thinking": False},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "high": {"reasoning_effort": "high"}
            }
        }, "test")
        assert result["off"] == "qwen38-27b"
        assert result["on"] == "qwen38-27b"
        assert result["levels"] == {"low": "qwen38-27b", "high": "qwen38-27b"}
        assert "kwargs" in result
        assert result["kwargs"]["off"] == {"enable_thinking": False}
        assert result["kwargs"]["levels"]["low"] == {"reasoning_effort": "low"}

    def test_parse_thinking_params_with_on(self):
        """Params form with on kwargs."""
        result = model_registry.parse_thinking({
            "model": "qwen38-27b",
            "off": {"enable_thinking": False},
            "on": {"reasoning_effort": "medium"},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "high": {"reasoning_effort": "high"}
            }
        }, "test")
        assert result["kwargs"]["on"] == {"reasoning_effort": "medium"}

    def test_parse_thinking_params_bad_model_id(self):
        """Params form with invalid model ID."""
        with pytest.raises(model_registry.RegistryError, match="model must match ID pattern"):
            model_registry.parse_thinking({
                "model": "INVALID!",
                "off": {"enable_thinking": False}
            }, "test")

    def test_parse_thinking_params_missing_off(self):
        """Params form missing required 'off'."""
        with pytest.raises(model_registry.RegistryError, match="off is required"):
            model_registry.parse_thinking({
                "model": "qwen38-27b",
                "on": {"reasoning_effort": "high"}
            }, "test")

    def test_parse_thinking_params_bad_off_kwargs(self):
        """Params form with non-object off."""
        with pytest.raises(model_registry.RegistryError, match="off.*must be an object"):
            model_registry.parse_thinking({
                "model": "qwen38-27b",
                "off": "not-an-object"
            }, "test")

    def test_parse_thinking_params_bad_kwargs_key(self):
        """Params form with invalid kwargs key."""
        with pytest.raises(model_registry.RegistryError, match="key.*must match pattern"):
            model_registry.parse_thinking({
                "model": "qwen38-27b",
                "off": {"INVALID_KEY": False}
            }, "test")

    def test_parse_thinking_params_bad_kwargs_value(self):
        """Params form with None value in kwargs."""
        with pytest.raises(model_registry.RegistryError, match="must be a string, number or boolean"):
            model_registry.parse_thinking({
                "model": "qwen38-27b",
                "off": {"enable_thinking": None}
            }, "test")

    def test_parse_thinking_params_nested_not_allowed(self):
        """Params form with nested dict value."""
        with pytest.raises(model_registry.RegistryError, match="must be a string, number or boolean"):
            model_registry.parse_thinking({
                "model": "qwen38-27b",
                "off": {"nested": {"key": "value"}}
            }, "test")

    def test_parse_thinking_params_default_level_derivation(self):
        """Params form derives default_level from on kwargs."""
        result = model_registry.parse_thinking({
            "model": "qwen38-27b",
            "off": {"enable_thinking": False},
            "on": {"reasoning_effort": "medium"},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "medium": {"reasoning_effort": "medium"},
                "high": {"reasoning_effort": "high"}
            }
        }, "test")
        assert result["default_level"] == "medium"

    def test_parse_thinking_params_explicit_default_level(self):
        """Params form with explicit default_level."""
        result = model_registry.parse_thinking({
            "model": "qwen38-27b",
            "off": {"enable_thinking": False},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "high": {"reasoning_effort": "high"}
            },
            "default_level": "low"
        }, "test")
        assert result["default_level"] == "low"

    def test_parse_thinking_params_bad_default_level(self):
        """Params form with default_level not in levels."""
        with pytest.raises(model_registry.RegistryError, match="not in levels"):
            model_registry.parse_thinking({
                "model": "qwen38-27b",
                "off": {"enable_thinking": False},
                "levels": {"low": {"reasoning_effort": "low"}},
                "default_level": "high"
            }, "test")

    def test_parse_thinking_alias_form_unchanged(self):
        """Alias form still works and has no kwargs key."""
        result = model_registry.parse_thinking({
            "off": "base-nothink",
            "on": "base-high",
            "levels": {"low": "base-low", "high": "base-high"}
        }, "test")
        assert result["off"] == "base-nothink"
        assert result["on"] == "base-high"
        assert "kwargs" not in result


class TestResolveThinkingKwargs:
    """Test resolve_thinking_kwargs: map thinking flag + level to kwargs."""

    def test_resolve_thinking_kwargs_off(self):
        """thinking=False -> off kwargs."""
        th = {
            "off": "model",
            "on": "model",
            "kwargs": {"off": {"enable_thinking": False}}
        }
        kw = model_registry.resolve_thinking_kwargs(th, thinking=False, level=None)
        assert kw == {"enable_thinking": False}

    def test_resolve_thinking_kwargs_on_with_level(self):
        """thinking=True + level -> levels[level] kwargs."""
        th = {
            "off": "model",
            "on": "model",
            "kwargs": {
                "levels": {
                    "low": {"reasoning_effort": "low"},
                    "high": {"reasoning_effort": "high"}
                }
            }
        }
        kw = model_registry.resolve_thinking_kwargs(th, thinking=True, level="high")
        assert kw == {"reasoning_effort": "high"}

    def test_resolve_thinking_kwargs_on_no_level(self):
        """thinking=True, no level -> on kwargs."""
        th = {
            "off": "model",
            "on": "model",
            "kwargs": {
                "on": {"reasoning_effort": "medium"}
            }
        }
        kw = model_registry.resolve_thinking_kwargs(th, thinking=True, level=None)
        assert kw == {"reasoning_effort": "medium"}

    def test_resolve_thinking_kwargs_unknown_level(self):
        """thinking=True, unknown level -> on kwargs."""
        th = {
            "off": "model",
            "on": "model",
            "kwargs": {
                "on": {"reasoning_effort": "medium"},
                "levels": {"low": {"reasoning_effort": "low"}}
            }
        }
        kw = model_registry.resolve_thinking_kwargs(th, thinking=True, level="unknown")
        assert kw == {"reasoning_effort": "medium"}

    def test_resolve_thinking_kwargs_none_thinking(self):
        """thinking=None -> None."""
        th = {"off": "model", "on": "model", "kwargs": {"off": {"enable_thinking": False}}}
        kw = model_registry.resolve_thinking_kwargs(th, thinking=None, level=None)
        assert kw is None

    def test_resolve_thinking_kwargs_no_kwargs_in_th(self):
        """No kwargs key in th -> None."""
        th = {"off": "model", "on": "model"}
        kw = model_registry.resolve_thinking_kwargs(th, thinking=True, level=None)
        assert kw is None

    def test_resolve_thinking_kwargs_empty_th(self):
        """Empty th -> None."""
        kw = model_registry.resolve_thinking_kwargs({}, thinking=True, level=None)
        assert kw is None

    def test_resolve_thinking_kwargs_returns_copy(self):
        """Returns a copy, not a reference."""
        original = {"enable_thinking": False}
        th = {"off": "model", "on": "model", "kwargs": {"off": original}}
        kw = model_registry.resolve_thinking_kwargs(th, thinking=False, level=None)
        kw["enable_thinking"] = True
        assert original["enable_thinking"] is False


@pytest.mark.parametrize("thinking,level,expected_model,expected_kw", [
    (False, None, "model-off", {"enable_thinking": False}),
    (True, None, "model-on", {"reasoning_effort": "medium"}),
    (True, "low", "model-low", {"reasoning_effort": "low"}),
    (True, "high", "model-high", {"reasoning_effort": "high"}),
    (True, "bogus", "model-on", {"reasoning_effort": "medium"}),
    (None, None, None, None),
])
def test_resolve_thinking_mapping(thinking, level, expected_model, expected_kw):
    """Mapping table: (thinking, level) -> (model, kwargs)."""
    th = {
        "off": "model-off",
        "on": "model-on",
        "levels": {"low": "model-low", "high": "model-high"},
        "kwargs": {
            "off": {"enable_thinking": False},
            "on": {"reasoning_effort": "medium"},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "high": {"reasoning_effort": "high"}
            }
        }
    }
    m = model_registry.resolve_thinking(th, thinking, level)
    kw = model_registry.resolve_thinking_kwargs(th, thinking, level)
    assert m == expected_model
    assert kw == expected_kw


class TestAutoThinkingParams:
    """Test auto_thinking with ASSIST_REASONING_PARAMS."""

    def test_auto_thinking_from_params_env(self, params_env):
        """ASSIST_REASONING_PARAMS takes precedence."""
        params_obj = {
            "model": "qwen38-27b",
            "off": {"enable_thinking": False},
            "on": {"reasoning_effort": "medium"},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "high": {"reasoning_effort": "high"}
            },
            "default_level": "high"
        }
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(params_obj))
        th = model_registry.auto_thinking()
        assert th["off"] == "qwen38-27b"
        assert th["kwargs"]["off"] == {"enable_thinking": False}
        assert th["default_level"] == "high"

    def test_auto_thinking_params_bad_json_fallback(self, params_env):
        """Bad JSON in ASSIST_REASONING_PARAMS falls back to alias env."""
        params_env.setenv("ASSIST_REASONING_PARAMS", "not valid json")
        params_env.setenv("ASSIST_REASONING_LEVELS", "low=base-low,high=base-high")
        th = model_registry.auto_thinking()
        # Should fall back to alias form
        assert th["off"] == "base-nothink"
        assert "kwargs" not in th

    def test_auto_thinking_params_missing_model_fallback(self, params_env):
        """ASSIST_REASONING_PARAMS without model falls back."""
        params_obj = {"off": {"enable_thinking": False}}
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(params_obj))
        params_env.setenv("ASSIST_REASONING_LEVELS", "low=base-low")
        th = model_registry.auto_thinking()
        assert th["off"] == "base-nothink"


class TestOpenAICompatReasoningEffort:
    """Test POST /v1/chat/completions with reasoning_effort and thinking fields."""

    def test_reasoning_effort_low(self, client, code_env, params_env, fake):  # noqa: F811
        """reasoning_effort 'low' sends correct thinking and level."""
        params_obj = {
            "model": "qwen3.8-27b",
            "off": {"enable_thinking": False},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "high": {"reasoning_effort": "high"}
            }
        }
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(params_obj))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        fake.llm_reply("ok")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}],
            "reasoning_effort": "low"})
        assert r.status_code == 200
        req = fake.llm_requests[0]
        assert "chat_template_kwargs" in req
        assert req["chat_template_kwargs"] == {"reasoning_effort": "low"}

    def test_reasoning_effort_high(self, client, code_env, params_env, fake):  # noqa: F811
        """reasoning_effort 'high' sends high level kwargs."""
        params_obj = {
            "model": "qwen3.8-27b",
            "off": {"enable_thinking": False},
            "levels": {
                "low": {"reasoning_effort": "low"},
                "high": {"reasoning_effort": "xhigh"}
            }
        }
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(params_obj))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        fake.llm_reply("ok")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}],
            "reasoning_effort": "high"})
        assert r.status_code == 200
        req = fake.llm_requests[0]
        assert req["chat_template_kwargs"] == {"reasoning_effort": "xhigh"}

    def test_reasoning_effort_none(self, client, code_env, params_env, fake):  # noqa: F811
        """reasoning_effort 'none' disables thinking."""
        params_obj = {
            "model": "qwen3.8-27b",
            "off": {"enable_thinking": False},
            "levels": {"low": {"reasoning_effort": "low"}}
        }
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(params_obj))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        fake.llm_reply("ok")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}],
            "reasoning_effort": "none"})
        assert r.status_code == 200
        req = fake.llm_requests[0]
        assert req["chat_template_kwargs"] == {"enable_thinking": False}

    def test_thinking_false_beats_effort(self, client, code_env, params_env, fake):  # noqa: F811
        """thinking=False beats reasoning_effort 'high'."""
        params_obj = {
            "model": "qwen3.8-27b",
            "off": {"enable_thinking": False},
            "levels": {"high": {"reasoning_effort": "high"}}
        }
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(params_obj))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        fake.llm_reply("ok")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}],
            "thinking": False, "reasoning_effort": "high"})
        assert r.status_code == 200
        req = fake.llm_requests[0]
        assert req["chat_template_kwargs"] == {"enable_thinking": False}

    def test_thinking_true_alone(self, client, code_env, params_env, fake):  # noqa: F811
        """thinking=True with no effort uses default level."""
        params_obj = {
            "model": "qwen3.8-27b",
            "off": {"enable_thinking": False},
            "on": {"reasoning_effort": "medium"},
            "levels": {"low": {"reasoning_effort": "low"}}
        }
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(params_obj))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        fake.llm_reply("ok")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}],
            "thinking": True})
        assert r.status_code == 200
        req = fake.llm_requests[0]
        assert req["chat_template_kwargs"] == {"reasoning_effort": "medium"}

    def test_reasoning_effort_invalid(self, client, code_env, fake):  # noqa: F811
        """Invalid reasoning_effort returns 422."""
        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}],
            "reasoning_effort": "ultra"})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "request.invalid"

    def test_thinking_invalid_type(self, client, code_env, fake):  # noqa: F811
        """thinking with non-bool value returns 422."""
        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}],
            "thinking": "yes"})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "request.invalid"

    def test_no_thinking_fields_legacy(self, client, code_env, fake):  # noqa: F811
        """No reasoning_effort or thinking -> no chat_template_kwargs in request."""
        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        fake.llm_reply("ok")
        r = client.post("/v1/chat/completions", headers=headers, json={
            "model": "eri", "messages": [{"role": "user", "content": "ciao"}]})
        assert r.status_code == 200
        req = fake.llm_requests[0]
        assert "chat_template_kwargs" not in req


PARAMS = {"model": "one-model", "off": {"enable_thinking": False},
          "levels": {"low": {"reasoning_effort": "low"}, "medium": {"reasoning_effort": "medium"},
                     "high": {"reasoning_effort": "xhigh"}}, "default_level": "high"}


def _post(client, fake, **fields):
    fake.add_token("sbmcp_rp", "erin", ["erin"])
    fake.llm_reply("ok")
    body = {"model": "eri", "messages": [{"role": "user", "content": "ciao"}], **fields}
    return client.post("/v1/chat/completions", headers=bearer("sbmcp_rp"), json=body)


@pytest.mark.parametrize("fields,model,kwargs", [
    ({"reasoning_effort": "none"}, "one-model", {"enable_thinking": False}),
    ({"reasoning_effort": "minimal"}, "one-model", {"enable_thinking": False}),
    ({"reasoning_effort": "low"}, "one-model", {"reasoning_effort": "low"}),
    ({"reasoning_effort": "medium"}, "one-model", {"reasoning_effort": "medium"}),
    ({"reasoning_effort": "high"}, "one-model", {"reasoning_effort": "xhigh"}),
    ({"thinking": True}, "one-model", {"reasoning_effort": "xhigh"}),
    ({"thinking": False, "reasoning_effort": "high"}, "one-model", {"enable_thinking": False}),
    ({"model": "eri-high", "reasoning_effort": "low"}, "one-model", {"reasoning_effort": "low"}),
    ({}, "base-nothink", None),
    ({"model": "eri-high"}, "base-high", None),
])
def test_api_fields_reach_the_llm_request(client, code_env, params_env, fake, fields, model, kwargs):  # noqa: F811
    params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(PARAMS))
    model_registry.reset()
    assert _post(client, fake, **fields).status_code == 200
    req = fake.llm_requests[0]
    assert req["model"] == model
    assert req.get("chat_template_kwargs") == kwargs


def test_alias_env_only_picks_alias_without_kwargs(client, code_env, params_env, fake):  # noqa: F811
    params_env.setenv("ASSIST_REASONING_LEVELS", "low=base-low,medium=base-medium,high=base-high")
    model_registry.reset()
    assert _post(client, fake, reasoning_effort="low").status_code == 200
    req = fake.llm_requests[0]
    assert req["model"] == "base-low" and "chat_template_kwargs" not in req


@pytest.mark.parametrize("fields", [{"reasoning_effort": "ultra"}, {"reasoning_effort": 3},
                                    {"thinking": "yes"}, {"thinking": 1}])
def test_api_invalid_fields_422(client, code_env, fake, fields):  # noqa: F811
    r = _post(client, fake, **fields)
    assert r.status_code == 422 and r.json()["error"]["code"] == "request.invalid"


def test_payload_template_kwargs():
    from assist import llm
    assert "chat_template_kwargs" not in llm._payload([], None, "m", 10)
    p = llm._payload([], None, "m", 10, stream=True, template_kwargs={"enable_thinking": False})
    assert p["chat_template_kwargs"] == {"enable_thinking": False}


def test_params_env_default_level_from_env(params_env):
    params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(dict(PARAMS, default_level=None)))
    params_env.setenv("ASSIST_REASONING_DEFAULT_LEVEL", "low")
    model_registry.reset()
    th = model_registry.auto_thinking()
    assert th["default_level"] == "low" and th["kwargs"]["on"] == {"reasoning_effort": "low"}


def test_params_form_without_on_or_levels_is_no_toggle():
    assert model_registry.parse_thinking({"model": "m", "off": {"enable_thinking": False}}, "t") == {}


def test_reasoning_by_params_gets_the_deep_room():
    """2026-10-28: thinking switched on by chat_template_kwargs on the plain
    model must get the same max_tokens as the deep model (1024 cut answers)."""
    from assist import orchestrator as o
    s = o.settings()
    plain = o._max_tokens("qwen3.8-27b", [{"type": "function", "function": {"name": "web_search"}}])
    on = o._max_tokens("qwen3.8-27b", [{"type": "function", "function": {"name": "web_search"}}],
                       template_kwargs={"reasoning_effort": "low"})
    off = o._max_tokens("qwen3.8-27b", None, template_kwargs={"enable_thinking": False})
    assert on >= 4000 and on > plain
    assert off == s.llm_max_tokens
    assert o._max_tokens("qwen3.8-27b", None, template_kwargs={"enable_thinking": True}) >= 4000


def test_api_xhigh_is_mapped_to_the_nearest_level_not_an_error(client, code_env, params_env, fake):  # noqa: F811
    """SPEC §831: Qwen takes low/medium/high; `xhigh` (an OpenAI client's top value) is `high`, never a 422."""
    params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(PARAMS))
    model_registry.reset()
    r = _post(client, fake, reasoning_effort="xhigh")
    assert r.status_code == 200
    assert fake.llm_requests[0]["chat_template_kwargs"] == {"reasoning_effort": "xhigh"}   # the template's value for `high`
