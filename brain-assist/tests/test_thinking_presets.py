# SPDX-License-Identifier: AGPL-3.0-only
"""Comprehensive tests for thinking presets: reader, presets, system line, and HTTP registry."""
import json
import pytest

from assist import model_registry, thinking, thinking_presets, llm
from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)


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


# ── A. Reader (streaming-safe) ──────────────────────────────────────────────


class TestThinkSplitterReader:
    """ThinkSplitter fed in chunks of various sizes."""

    def run(self, text, chunk_size):
        """Helper: feed text in chunks of n chars, return (answer, thought)."""
        splitter = thinking.ThinkSplitter()
        answers = []
        thoughts = []
        for i in range(0, len(text), chunk_size):
            a, t = splitter.feed(text[i : i + chunk_size])
            answers.append(a)
            thoughts.append(t)
        a, t = splitter.flush()
        answers.append(a)
        thoughts.append(t)
        return "".join(answers), "".join(thoughts)

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 7, 1000])
    def test_qwen_think_tags(self, chunk_size):
        """<think>plan</think>\\n\\nAnswer stays identical across chunk sizes."""
        text = "<think>plan</think>\n\nAnswer"
        expected = ("Answer", "plan")
        assert self.run(text, chunk_size) == expected

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 7, 1000])
    def test_magistral_think_tags(self, chunk_size):
        """[THINK]a b[/THINK]Ciao stays identical across chunk sizes."""
        text = "[THINK]a b[/THINK]Ciao"
        expected = ("Ciao", "a b")
        assert self.run(text, chunk_size) == expected

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 7, 1000])
    def test_gpt_oss_harmony_channels(self, chunk_size):
        """gpt-oss harmony channels stay identical across chunk sizes."""
        text = "<|channel|>analysis<|message|>reason<|end|><|start|>assistant<|channel|>final<|message|>Hi there"
        expected = ("Hi there", "reason")
        assert self.run(text, chunk_size) == expected

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 7, 1000])
    def test_gemma4_channels(self, chunk_size):
        """Gemma 4 channels stay identical across chunk sizes."""
        text = "<|channel>thought\nplan<channel|>Done"
        answer, thought = self.run(text, chunk_size)
        assert answer == "Done"
        assert thought.strip() == "plan"

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 7, 1000])
    def test_plain_answer_no_tags(self, chunk_size):
        """Plain answer with no tags stays identical across chunk sizes."""
        text = "plain answer, no tags"
        expected = (text, "")
        assert self.run(text, chunk_size) == expected

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 7, 1000])
    def test_unclosed_think_tag(self, chunk_size):
        """Unclosed <think>still thinking stays identical across chunk sizes."""
        text = "<think>still thinking"
        expected = ("", "still thinking")
        assert self.run(text, chunk_size) == expected

    def test_missing_opening_think_tag(self):
        """Missing opening tag: close tag in answer is dropped."""
        text = "plan</think>Answer"
        answer, thought = thinking.split_think(text)
        assert answer == "Answer"
        assert thought == "plan"

    def test_has_marker_true(self):
        """has_marker detects inline reasoning markers."""
        assert thinking.has_marker("<think>x</think>")
        assert thinking.has_marker("[THINK]x[/THINK]")
        assert thinking.has_marker("<|channel|>analysis<|message|>x<|end|>")

    def test_has_marker_false(self):
        """has_marker returns false for plain text."""
        assert not thinking.has_marker("plain text")
        assert not thinking.has_marker("")

    def test_strip_think_removes_all_markers(self):
        """strip_think returns answer without any thought."""
        text = "<think>thought</think>\n\nHi there"
        assert thinking.strip_think(text) == "Hi there"


# ── B. Presets ──────────────────────────────────────────────────────────────


class TestPresetsExpand:
    """thinking_presets.expand: convert {preset, ...overrides} -> params form."""

    def test_expand_qwen38_basic(self):
        """Qwen3.8 preset expands to levels with reasoning_effort."""
        result = thinking_presets.expand({"preset": "qwen3.8"}, "local-a", "test")
        assert "levels" in result
        assert result["levels"]["low"]["reasoning_effort"] == "low"
        assert result["levels"]["high"]["reasoning_effort"] == "xhigh"
        assert result["default_level"] == "high"
        assert result["model"] == "local-a"

    def test_expand_qwen38_override_level(self):
        """Qwen3.8 preset with default_level override."""
        result = thinking_presets.expand(
            {"preset": "qwen3.8", "default_level": "low"},
            "local-a", "test"
        )
        assert result["default_level"] == "low"

    def test_expand_qwen38_override_model(self):
        """Qwen3.8 preset with model override."""
        result = thinking_presets.expand(
            {"preset": "qwen3.8", "model": "local-x"},
            "local-a", "test"
        )
        assert result["model"] == "local-x"

    def test_expand_gemma4_no_levels(self):
        """Gemma4 preset has no levels (thinking toggle only)."""
        result = thinking_presets.expand({"preset": "gemma4"}, "local-a", "test")
        assert "levels" not in result
        assert "default_level" not in result
        assert result["model"] == "local-a"

    def test_expand_gpt_oss_levels(self):
        """gpt-oss preset has levels and always_on."""
        result = thinking_presets.expand({"preset": "gpt-oss"}, "local-a", "test")
        assert result["always_on"] is True
        assert "low" in result["levels"]
        assert result["levels"]["low"]["reasoning_effort"] == "low"

    def test_expand_deepseek_r1_always_on(self):
        """DeepSeek-R1 is always_on, no levels."""
        result = thinking_presets.expand({"preset": "deepseek-r1"}, "local-a", "test")
        assert result["always_on"] is True
        assert "levels" not in result

    def test_expand_glm4_5_same_as_glm4_6(self):
        """GLM4.5 and GLM4.6 presets are identical."""
        r45 = thinking_presets.expand({"preset": "glm4.5"}, "local-a", "test")
        r46 = thinking_presets.expand({"preset": "glm4.6"}, "local-a", "test")
        assert r45.get("off") == r46.get("off")
        assert r45.get("on") == r46.get("on")

    def test_expand_magistral_system_key(self):
        """Magistral preset uses SYSTEM_KEY for thinking."""
        result = thinking_presets.expand({"preset": "magistral"}, "local-a", "test")
        assert thinking_presets.SYSTEM_KEY in result["on"]
        # off is an empty dict for magistral
        assert result["off"] == {}

    def test_expand_nemotron_system_key(self):
        """Nemotron preset uses SYSTEM_KEY with specific text."""
        result = thinking_presets.expand({"preset": "nemotron"}, "local-a", "test")
        assert result["on"][thinking_presets.SYSTEM_KEY] == "detailed thinking on"
        assert result["off"][thinking_presets.SYSTEM_KEY] == "detailed thinking off"

    def test_expand_unknown_preset_raises(self):
        """Unknown preset raises ValueError."""
        with pytest.raises(ValueError, match="unknown thinking preset"):
            thinking_presets.expand({"preset": "unknown"}, "local-a", "test")

    def test_expand_all_presets_verified_bool(self):
        """Every preset in PRESETS has a 'verified' bool."""
        for name, preset in thinking_presets.PRESETS.items():
            assert isinstance(preset.get("verified"), bool), f"{name} missing verified"
            assert "format" in preset, f"{name} missing format"


# ── C. System Line ──────────────────────────────────────────────────────────


class TestSystemLine:
    """llm._payload and _with_system_line: system prompt modifications."""

    def test_with_system_line_insert_new(self):
        """_with_system_line inserts a system message when none exists."""
        messages = [{"role": "user", "content": "hello"}]
        result = llm._with_system_line(messages, "thinking on")
        assert result[0]["role"] == "system"
        assert result[0]["content"] == "thinking on"
        assert result[1]["role"] == "user"
        assert len(messages) == 1  # original unchanged

    def test_with_system_line_prepend_to_existing(self):
        """_with_system_line prepends to existing system message."""
        messages = [{"role": "system", "content": "You are helpful."}, {"role": "user", "content": "hi"}]
        result = llm._with_system_line(messages, "thinking on")
        assert result[0]["role"] == "system"
        assert result[0]["content"] == "thinking on\n\nYou are helpful."
        assert result[1]["role"] == "user"
        assert messages[0]["content"] == "You are helpful."  # original unchanged

    def test_with_system_line_skip_non_string_content(self):
        """_with_system_line inserts new message if system content is not a string."""
        messages = [{"role": "system", "content": None}, {"role": "user", "content": "hi"}]
        result = llm._with_system_line(messages, "thinking on")
        assert result[0]["role"] == "system"
        assert result[0]["content"] == "thinking on"

    def test_payload_system_key_moves_to_messages(self):
        """_payload with SYSTEM_KEY moves it into the messages."""
        messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "u"}]
        payload = llm._payload(
            messages, None, "m", 100,
            template_kwargs={thinking_presets.SYSTEM_KEY: "detailed thinking on"}
        )
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][0]["content"] == "detailed thinking on\n\nS"
        assert "chat_template_kwargs" not in payload

    def test_payload_system_key_with_other_kwargs(self):
        """_payload with SYSTEM_KEY and other kwargs splits them correctly."""
        messages = [{"role": "user", "content": "u"}]
        payload = llm._payload(
            messages, None, "m", 100,
            template_kwargs={
                thinking_presets.SYSTEM_KEY: "detailed thinking on",
                "enable_thinking": True
            }
        )
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][0]["content"] == "detailed thinking on"
        assert payload["chat_template_kwargs"] == {"enable_thinking": True}

    def test_payload_no_template_kwargs(self):
        """_payload without template_kwargs has no chat_template_kwargs."""
        messages = [{"role": "user", "content": "u"}]
        payload = llm._payload(messages, None, "m", 100)
        assert "chat_template_kwargs" not in payload

    def test_payload_only_chat_template_kwargs(self):
        """_payload with non-SYSTEM_KEY kwargs only."""
        messages = [{"role": "user", "content": "u"}]
        payload = llm._payload(
            messages, None, "m", 100,
            template_kwargs={"enable_thinking": False}
        )
        assert "messages" in payload
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}


# ── D. Env ASSIST_REASONING_PARAMS ──────────────────────────────────────────


class TestEnvReasoningParams:
    """auto_thinking with ASSIST_REASONING_PARAMS env."""

    def test_env_reasoning_params_preset(self, params_env):
        """ASSIST_REASONING_PARAMS with preset generates levels."""
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8"}))
        th = model_registry.auto_thinking()
        assert "levels" in th
        assert "low" in th["levels"]
        assert "high" in th["levels"]
        assert th["default_level"] == "high"
        assert th["on"] == "base-nothink"

    def test_env_reasoning_params_override_model(self, params_env):
        """ASSIST_REASONING_PARAMS preset with model override."""
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(
            {"preset": "qwen3.8", "model": "base-x"}
        ))
        th = model_registry.auto_thinking()
        assert th["on"] == "base-x"

    def test_env_reasoning_params_override_level(self, params_env):
        """ASSIST_REASONING_PARAMS preset with default_level override."""
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(
            {"preset": "qwen3.8", "default_level": "low"}
        ))
        th = model_registry.auto_thinking()
        assert th["default_level"] == "low"


# ── E. Listing and HTTP ─────────────────────────────────────────────────────


class TestModelRegistry:
    """Model registry: load, visible, default_row."""

    def test_default_row_label_from_env(self, params_env):
        """default_row uses ASSIST_MODEL_LABEL if set."""
        params_env.setenv("ASSIST_MODEL_LABEL", "Main 27B")
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8"}))
        model_registry.reset()
        reg = model_registry.load()
        row = model_registry.default_row(reg)
        assert row["id"] == "base-nothink"
        assert row["label"] == "Main 27B"
        assert row["default"] is True

    def test_default_row_label_fallback_to_id(self, params_env):
        """default_row without ASSIST_MODEL_LABEL uses the id."""
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8"}))
        model_registry.reset()
        reg = model_registry.load()
        row = model_registry.default_row(reg)
        assert row["label"] == "base-nothink"

    def test_default_row_vision_from_env(self, params_env):
        """default_row checks MODEL_VISION_IDS."""
        params_env.setenv("MODEL_VISION_IDS", "base-nothink,local-a")
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8"}))
        model_registry.reset()
        reg = model_registry.load()
        row = model_registry.default_row(reg)
        assert row["vision"] is True

    def test_default_row_thinking_caps(self, params_env):
        """default_row includes thinking capabilities."""
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8"}))
        model_registry.reset()
        reg = model_registry.load()
        row = model_registry.default_row(reg)
        assert row["supports_thinking"] is True
        assert "reasoning_levels" in row
        assert row["thinking_toggle"] is True

    def test_visible_hides_thinking_variants(self, params_env):
        """visible hides thinking variants (off/on/levels models)."""
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps(
            {"preset": "qwen3.8", "model": "base-x"}
        ))
        params_env.setenv("ASSIST_CHAT_MODELS", json.dumps([
            {"id": "local-b", "label": "Second", "vision": True, "thinking": {"preset": "gemma4"}}
        ]))
        model_registry.reset()
        rows = model_registry.visible("someone", "chat")
        ids = [r["id"] for r in rows]
        assert "base-nothink" not in ids  # default model not in visible
        assert "base-high" not in ids  # deep model not in visible
        assert "base-x" not in ids  # thinking variant not in visible
        assert "local-b" in ids  # extra model visible

    def test_visible_extra_chat_models_with_thinking(self, params_env):
        """visible includes extra ASSIST_CHAT_MODELS with thinking config."""
        params_env.setenv("ASSIST_CHAT_MODELS", json.dumps([
            {"id": "local-b", "label": "Second", "vision": True, "thinking": {"preset": "gemma4"}}
        ]))
        model_registry.reset()
        rows = model_registry.visible("someone", "chat")
        local_b = next((r for r in rows if r["id"] == "local-b"), None)
        assert local_b is not None
        assert local_b["vision"] is True
        assert local_b["supports_thinking"] is True

    def test_visible_invalid_chat_models_json(self, params_env):
        """visible ignores invalid ASSIST_CHAT_MODELS JSON."""
        params_env.setenv("ASSIST_CHAT_MODELS", "not valid json")
        model_registry.reset()
        rows = model_registry.visible("someone", "chat")
        # Should not raise, just skip the invalid models
        assert isinstance(rows, list)

    def test_caps_thinking_toggle_false_when_always_on(self):
        """caps returns thinking_toggle=False when always_on."""
        th = {
            "on": "model",
            "always_on": True,
            "kwargs": {"on": {"reasoning_effort": "high"}}
        }
        caps = model_registry.caps(th)
        assert caps["supports_thinking"] is True
        assert caps["thinking_toggle"] is False

    def test_caps_thinking_toggle_true_otherwise(self):
        """caps returns thinking_toggle=True when not always_on."""
        th = {
            "off": "model-off",
            "on": "model-on",
            "kwargs": {"off": {"enable_thinking": False}}
        }
        caps = model_registry.caps(th)
        assert caps["supports_thinking"] is True
        assert caps["thinking_toggle"] is True

    def test_caps_empty_thinking(self):
        """caps on empty thinking config."""
        caps = model_registry.caps({})
        assert caps["supports_thinking"] is False
        assert caps["thinking_toggle"] is False


# ── F. HTTP Registry Endpoint ───────────────────────────────────────────────


class TestHttpRegistry:
    """GET /v1/models/registry HTTP endpoint."""

    def test_registry_endpoint_returns_default_model(self, client, code_env, params_env, fake):  # noqa: F811
        """GET /v1/models/registry includes default_model for chat."""
        params_env.setenv("ASSIST_MODEL_LABEL", "Main 27B")
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8"}))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        r = client.get("/v1/models/registry?use=chat", headers=headers)
        assert r.status_code == 200
        data = r.json()
        assert "default_model" in data
        assert data["default_model"]["id"] == "base-nothink"
        assert data["default_model"]["label"] == "Main 27B"

    def test_registry_endpoint_auto_still_present(self, client, code_env, params_env, fake):  # noqa: F811
        """GET /v1/models/registry keeps 'auto' field (backward compat)."""
        params_env.setenv("ASSIST_REASONING_PARAMS", json.dumps({"preset": "qwen3.8"}))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        r = client.get("/v1/models/registry?use=chat", headers=headers)
        assert r.status_code == 200
        data = r.json()
        assert "auto" in data
        assert data["auto"]["supports_thinking"] is True

    def test_registry_endpoint_results_includes_thinking(self, client, code_env, params_env, fake):  # noqa: F811
        """GET /v1/models/registry results include thinking capabilities."""
        params_env.setenv("ASSIST_CHAT_MODELS", json.dumps([
            {"id": "local-b", "label": "Second", "thinking": {"preset": "gemma4"}}
        ]))
        model_registry.reset()

        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        r = client.get("/v1/models/registry?use=chat", headers=headers)
        assert r.status_code == 200
        data = r.json()
        local_b = next((m for m in data["results"] if m["id"] == "local-b"), None)
        assert local_b is not None
        assert "supports_thinking" in local_b
        assert "thinking_toggle" in local_b
