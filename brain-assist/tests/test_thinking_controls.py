# SPDX-License-Identifier: MPL-2.0
"""Thinking controls (SPEC §37.3.1): reasoning levels, per-model aliases, and ironic tone."""
import asyncio
import json
import re
import tempfile
from typing import Any, Dict

import httpx
import pytest

from assist import model_registry, orchestrator, chat_prefs
from assist.auth import Principal
from assist.config import settings

from conftest import bearer
from test_code import APP, code_env  # noqa: F401  (fixture)


@pytest.fixture
def think_env(monkeypatch, tmp_path):
    """Env with reasoning levels configured."""
    monkeypatch.setenv("ASSIST_MODEL", "base-nothink")
    monkeypatch.setenv("ASSIST_MODEL_DEEP", "base-high")
    monkeypatch.setenv("ASSIST_REASONING_LEVELS", "low=base-low,medium=base-medium,high=base-high")
    monkeypatch.setenv("ASSIST_REASONING_DEFAULT_LEVEL", "high")
    monkeypatch.setenv("MODEL_REGISTRY_FILE", "")
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    from assist import config
    config.reset()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    model_registry.reset()


class TestParseThinking:
    """Test parse_thinking: defaults, validation, env handling."""

    def test_parse_thinking_empty(self):
        """None -> {} (no thinking support)."""
        result = model_registry.parse_thinking(None, "test")
        assert result == {}

    def test_parse_thinking_invalid_type(self):
        """Non-dict raises RegistryError."""
        with pytest.raises(model_registry.RegistryError, match="must be an object"):
            model_registry.parse_thinking("not a dict", "test")

    def test_parse_thinking_off_and_on(self):
        """off and on both present -> full config."""
        result = model_registry.parse_thinking(
            {"off": "base-nothink", "on": "base-high"}, "test")
        assert result == {"off": "base-nothink", "on": "base-high", "levels": {}, "default_level": ""}

    def test_parse_thinking_with_levels(self):
        """off, on, and levels -> all present."""
        result = model_registry.parse_thinking(
            {"off": "base-nothink", "on": "base-high",
             "levels": {"low": "base-low", "medium": "base-medium", "high": "base-high"}},
            "test")
        assert result["off"] == "base-nothink"
        assert result["on"] == "base-high"
        assert result["levels"] == {"low": "base-low", "medium": "base-medium", "high": "base-high"}

    def test_parse_thinking_default_level_derives_from_on(self):
        """If no explicit default_level but levels exist: use level whose id == on."""
        result = model_registry.parse_thinking(
            {"off": "base-nothink", "on": "base-high",
             "levels": {"low": "base-low", "medium": "base-medium", "high": "base-high"}},
            "test")
        assert result["default_level"] == "high"

    def test_parse_thinking_default_level_medium(self):
        """If on not in levels, use 'medium' if present."""
        result = model_registry.parse_thinking(
            {"off": "base-nothink", "on": "other-model",
             "levels": {"low": "base-low", "medium": "base-medium"}},
            "test")
        assert result["default_level"] == "medium"

    def test_parse_thinking_default_level_first(self):
        """If no on or medium, use first level."""
        result = model_registry.parse_thinking(
            {"off": "base-nothink", "on": "other",
             "levels": {"custom": "base-custom"}},
            "test")
        assert result["default_level"] == "custom"

    def test_parse_thinking_explicit_default_level(self):
        """Explicit default_level must be in levels."""
        result = model_registry.parse_thinking(
            {"off": "base-nothink", "on": "base-high",
             "levels": {"low": "base-low", "high": "base-high"},
             "default_level": "low"},
            "test")
        assert result["default_level"] == "low"

    def test_parse_thinking_bad_default_level(self):
        """default_level not in levels -> RegistryError."""
        with pytest.raises(model_registry.RegistryError, match="not in levels"):
            model_registry.parse_thinking(
                {"off": "base-nothink", "on": "base-high",
                 "levels": {"low": "base-low", "high": "base-high"},
                 "default_level": "medium"},
                "test")

    def test_parse_thinking_invalid_level_name(self):
        """Level name not matching LEVEL_RX raises RegistryError."""
        with pytest.raises(model_registry.RegistryError, match="must match pattern"):
            model_registry.parse_thinking(
                {"off": "base-nothink", "on": "base-high",
                 "levels": {"1invalid": "base-high"}},
                "test")

    def test_parse_thinking_no_off_returns_empty(self):
        """If off is empty, return {}."""
        result = model_registry.parse_thinking(
            {"on": "base-high", "levels": {"low": "base-low"}},
            "test")
        assert result == {}


class TestAutoThinking:
    """Test auto_thinking: env-driven config for «Automatico»."""

    def test_auto_thinking_from_env(self, think_env):
        """Env levels -> auto_thinking config."""
        th = model_registry.auto_thinking()
        assert th["off"] == "base-nothink"
        assert th["on"] == "base-high"
        assert th["levels"] == {"low": "base-low", "medium": "base-medium", "high": "base-high"}
        assert th["default_level"] == "high"

    def test_auto_thinking_no_levels(self, think_env):
        """No env levels -> config with empty levels (not {})."""
        monkeypatch = think_env           # fixture resets the cached settings: the result no longer depends on test order
        monkeypatch.setenv("ASSIST_REASONING_LEVELS", "")
        monkeypatch.setenv("ASSIST_MODEL", "base-nothink")
        monkeypatch.setenv("ASSIST_MODEL_DEEP", "base-high")
        model_registry.reset()
        th = model_registry.auto_thinking()
        # Even with no explicit levels, we have off and on, so we return the config
        assert th["off"] == "base-nothink"
        assert th["on"] == "base-high"
        assert th["levels"] == {}

    def test_auto_thinking_bad_default_level_ignored(self, think_env):
        """Bad ASSIST_REASONING_DEFAULT_LEVEL is ignored, uses fallback."""
        monkeypatch = think_env           # the fixture sets ASSIST_MODEL(_DEEP) and resets the cached settings
        monkeypatch.setenv("ASSIST_REASONING_LEVELS", "low=base-low,high=base-high")
        monkeypatch.setenv("ASSIST_REASONING_DEFAULT_LEVEL", "nonexistent")
        model_registry.reset()
        th = model_registry.auto_thinking()
        # Should use fallback default_level derivation
        assert th["default_level"] == "high"  # because on=base-high doesn't match any level


class TestThinkingCaps:
    """Test caps(): convert thinking config to client capabilities."""

    def test_caps_supports_thinking(self):
        """thinking with levels -> supports_thinking true."""
        th = {"off": "base-nothink", "on": "base-high", "levels": {"low": "base-low", "high": "base-high"}, "default_level": "high"}
        c = model_registry.caps(th)
        assert c["supports_thinking"] is True
        assert c["reasoning_levels"] == ["low", "high"]
        assert c["default_reasoning_level"] == "high"

    def test_caps_no_thinking(self):
        """Empty thinking -> supports_thinking false."""
        c = model_registry.caps({})
        assert c["supports_thinking"] is False
        assert c["reasoning_levels"] == []
        assert c["default_reasoning_level"] is None


class TestThinkingOf:
    """Test thinking_of: lookup per-model or auto config."""

    def test_thinking_of_default_model(self, think_env):
        """Default model -> auto_thinking."""
        th = model_registry.thinking_of(None)
        assert th["off"] == "base-nothink"

    def test_thinking_of_unknown_model(self):
        """Unknown model -> {}."""
        th = model_registry.thinking_of("unknown")
        assert th == {}


class TestResolveThinking:
    """Test resolve_thinking: map thinking flag + level to model id."""

    def test_resolve_thinking_false(self):
        """thinking=False -> off model."""
        th = {"off": "base-nothink", "on": "base-high", "levels": {"low": "base-low"}}
        m = model_registry.resolve_thinking(th, thinking=False, level=None)
        assert m == "base-nothink"

    def test_resolve_thinking_true_with_level(self):
        """thinking=True + level -> levels[level]."""
        th = {"off": "base-nothink", "on": "base-high", "levels": {"low": "base-low", "high": "base-high"}}
        m = model_registry.resolve_thinking(th, thinking=True, level="high")
        assert m == "base-high"

    def test_resolve_thinking_true_no_level(self):
        """thinking=True, no level -> on model."""
        th = {"off": "base-nothink", "on": "base-high", "levels": {}}
        m = model_registry.resolve_thinking(th, thinking=True, level=None)
        assert m == "base-high"

    def test_resolve_thinking_unknown_level(self):
        """thinking=True, level not in levels -> on model."""
        th = {"off": "base-nothink", "on": "base-high", "levels": {"low": "base-low"}}
        m = model_registry.resolve_thinking(th, thinking=True, level="unknown")
        assert m == "base-high"

    def test_resolve_thinking_none(self):
        """thinking=None -> None."""
        th = {"off": "base-nothink", "on": "base-high"}
        m = model_registry.resolve_thinking(th, thinking=None, level=None)
        assert m is None


class TestVisibleChat:
    """Test visible(..., use='chat'): hide variants, add thinking caps."""

    def test_visible_chat_hides_variants(self, think_env):
        """Chat listing hides «Automatico» and every thinking variant."""
        rows = model_registry.visible("alice", "chat")
        ids = {r["id"] for r in rows}
        # base-nothink is the default model and should be hidden
        assert "base-nothink" not in ids
        # every variant is chosen by the Think toggle / level chip, never listed
        assert "base-low" not in ids
        assert "base-medium" not in ids
        assert "base-high" not in ids

    def test_visible_chat_adds_thinking_caps(self, think_env):
        """Chat rows have supports_thinking, reasoning_levels, default_reasoning_level."""
        rows = model_registry.visible("alice", "chat")
        # The auto thinking config row should have caps
        for r in rows:
            assert "supports_thinking" in r
            assert "reasoning_levels" in r
            assert "default_reasoning_level" in r

    def test_visible_code_has_the_same_thinking_caps(self, think_env):
        """One catalog (model_catalog.py): Code rows carry the same thinking keys as chat rows."""
        rows = model_registry.visible("alice", "code")
        assert rows
        for r in rows:
            assert "supports_thinking" in r
            assert "reasoning_levels" in r


class TestHiddenChatIds:
    """Test hidden_chat_ids: models to exclude from chat listing."""

    def test_hidden_includes_default_model(self, think_env):
        """Hidden set includes default model."""
        reg = model_registry.load()
        hidden = model_registry.hidden_chat_ids(reg)
        assert "base-nothink" in hidden

    def test_hidden_includes_auto_variants(self, think_env):
        """Hidden set includes auto thinking level variants (not first-class models)."""
        reg = model_registry.load()
        hidden = model_registry.hidden_chat_ids(reg)
        # Level variants are hidden
        assert "base-low" in hidden
        assert "base-medium" in hidden
        assert "base-high" in hidden


class TestPickModel:
    """Test _pick_model: resolve model with thinking flag."""

    def test_pick_model_thinking_false(self, think_env):
        """thinking=False -> off model."""
        from assist.router import Route
        route = Route(server_tools=[], device_tools=[])
        route.deep = True
        m = orchestrator._pick_model(None, route, "alice", thinking=False, level=None)
        assert m == "base-nothink"

    def test_pick_model_thinking_true_no_level(self, think_env):
        """thinking=True -> on model."""
        from assist.router import Route
        route = Route(server_tools=[], device_tools=[])
        route.deep = False
        m = orchestrator._pick_model(None, route, "alice", thinking=True, level=None)
        assert m == "base-high"

    def test_pick_model_thinking_true_with_level(self, think_env):
        """thinking=True + level -> levels[level]."""
        from assist.router import Route
        route = Route(server_tools=[], device_tools=[])
        m = orchestrator._pick_model(None, route, "alice", thinking=True, level="low")
        assert m == "base-low"

    def test_pick_model_thinking_none_legacy(self, think_env):
        """thinking=None (legacy) -> respect deep flag."""
        from assist.router import Route
        route = Route(server_tools=[], device_tools=[])
        route.deep = False
        m = orchestrator._pick_model(None, route, "alice", thinking=None, level=None)
        assert m == "base-nothink"

        route.deep = True
        m = orchestrator._pick_model(None, route, "alice", thinking=None, level=None)
        assert m == "base-high"


class TestChatPrefs:
    """Test chat_prefs: show_thinking and ironic_tone."""

    def test_chat_prefs_defaults(self, think_env):
        """Defaults: show_thinking=True, ironic_tone=False."""
        prefs = chat_prefs.get("alice")
        assert prefs["show_thinking"] is True
        assert prefs["ironic_tone"] is False

    def test_chat_prefs_put_ironic(self, tmp_path, monkeypatch):
        """PUT ironic_tone=True."""
        monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
        prefs = asyncio.run(chat_prefs.put("alice", ironic_tone=True))
        assert prefs["ironic_tone"] is True
        assert prefs["show_thinking"] is True  # unchanged

    def test_chat_prefs_put_show_thinking(self, tmp_path, monkeypatch):
        """PUT show_thinking=False."""
        monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
        prefs = asyncio.run(chat_prefs.put("alice", show_thinking=False))
        assert prefs["show_thinking"] is False
        assert prefs["ironic_tone"] is False  # unchanged

    def test_chat_prefs_put_both(self, tmp_path, monkeypatch):
        """PUT both fields."""
        monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
        prefs = asyncio.run(chat_prefs.put("alice", show_thinking=False, ironic_tone=True))
        assert prefs["show_thinking"] is False
        assert prefs["ironic_tone"] is True


class TestTurnThinking:
    """Test WS _turn_thinking: extract and validate thinking/level from message."""

    def test_turn_thinking_bool_valid(self):
        """Valid bool -> (thinking, None)."""
        from assist.voice import ws
        t, l = ws._turn_thinking({"thinking": True})
        assert t is True
        assert l is None

    def test_turn_thinking_level_valid(self):
        """Valid level name -> (None, level)."""
        from assist.voice import ws
        t, l = ws._turn_thinking({"reasoning_level": "high"})
        assert t is None
        assert l == "high"

    def test_turn_thinking_garbage_ignored(self):
        """Garbage values -> (None, None)."""
        from assist.voice import ws
        t, l = ws._turn_thinking({"thinking": "yes", "reasoning_level": "TOO_LONG_OR_INVALID"})
        assert t is None
        assert l is None


class TestRegistryEndpoint:
    """Test GET /v1/models/registry: adds 'auto' for chat."""

    def test_registry_chat_has_auto(self, client, code_env, think_env, fake):  # noqa: F811
        """GET /v1/models/registry?use=chat includes 'auto'."""
        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        r = client.get("/v1/models/registry?use=chat", headers=headers)
        assert r.status_code == 200, r.text
        data = r.json()
        assert "auto" in data
        assert "supports_thinking" in data["auto"]

    def test_registry_code_has_the_same_auto(self, client, code_env, think_env, fake):  # noqa: F811
        """GET /v1/models/registry?use=code answers with the same top-level keys as chat (one catalog)."""
        fake.add_token("sbmcp_test", "erin", ["erin"])
        headers = bearer("sbmcp_test")
        r = client.get("/v1/models/registry?use=code", headers=headers)
        assert r.status_code == 200, r.text
        data = r.json()
        assert "supports_thinking" in data["auto"]


# ── mapping table, registry-file models, ironic tone (review additions) ──────

def _route(deep=False):
    from assist.router import Route
    r = Route(server_tools=[], device_tools=[])
    r.deep = deep
    return r


@pytest.mark.parametrize("thinking,level,deep,expected", [
    (None, None, False, "base-nothink"),     # old client, nothing asked
    (None, None, True, "base-high"),         # old client, «ragiona» heuristic
    (False, None, True, "base-nothink"),     # explicit off beats the heuristic
    (False, "high", False, "base-nothink"),  # a level without thinking is ignored
    (True, "low", False, "base-low"),
    (True, "medium", False, "base-medium"),
    (True, "high", False, "base-high"),
    (True, "bogus", False, "base-high"),     # unknown level -> `on`
])
def test_pick_model_mapping(think_env, thinking, level, deep, expected):
    assert orchestrator._pick_model(None, _route(deep), "alice", thinking=thinking, level=level) == expected


def test_pick_model_unsupported_auto(monkeypatch):
    monkeypatch.setenv("ASSIST_MODEL", "base-nothink")
    monkeypatch.setenv("ASSIST_MODEL_DEEP", "base-nothink")
    monkeypatch.delenv("ASSIST_REASONING_LEVELS", raising=False)
    monkeypatch.setenv("MODEL_REGISTRY_FILE", "")
    from assist import config
    config.reset()
    model_registry.reset()
    assert model_registry.caps(model_registry.auto_thinking())["supports_thinking"] is False
    assert orchestrator._pick_model(None, _route(), "alice", thinking=True, level="high") == "base-nothink"


def test_parse_thinking_on_from_default_level():
    th = model_registry.parse_thinking({"off": "x-off", "levels": {"low": "x-low", "high": "x-high"},
                                        "default_level": "low"}, "t")
    assert th["on"] == "x-low" and th["default_level"] == "low"


@pytest.fixture
def reg_file(think_env, tmp_path):
    doc = {"providers": [{"id": "litellm", "kind": "litellm"}], "models": [
        {"id": "other-model", "provider": "litellm", "uses": ["chat"],
         "thinking": {"off": "other-model", "levels": {"low": "other-low", "high": "other-high"}}},
        {"id": "other-low", "provider": "litellm", "uses": ["chat"]},
        {"id": "other-high", "provider": "litellm", "uses": ["chat"]},
        {"id": "plain-model", "provider": "litellm", "uses": ["chat"]},
    ], "defaults": {}}
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(doc))
    think_env.setenv("MODEL_REGISTRY_FILE", str(path))
    model_registry.reset()
    return path


def test_registry_file_listing(reg_file):
    rows = {r["id"]: r for r in model_registry.visible("alice", "chat")}
    assert set(rows) == {"other-model", "plain-model"}
    assert rows["other-model"]["supports_thinking"] is True
    assert rows["other-model"]["reasoning_levels"] == ["low", "high"]
    assert rows["plain-model"]["supports_thinking"] is False
    # hidden variants are still accepted when sent explicitly (old clients)
    assert model_registry.chat_model_ok("alice", "other-high")


def test_registry_file_explicit_model_mapping(reg_file):
    pick = orchestrator._pick_model
    assert pick("other-model", _route(), "alice", thinking=True, level="low") == "other-low"
    assert pick("other-model", _route(), "alice", thinking=False) == "other-model"
    assert pick("plain-model", _route(), "alice", thinking=True, level="high") == "plain-model"


class _Sess:
    def __init__(self, client):
        self.id, self.client = "s1", client


@pytest.mark.parametrize("client,kind,channel,variant,on,expected", [
    ("chat", "text", None, "assistant", True, True),
    ("chat", "text", None, "assistant", False, False),
    ("chat", "voice", None, "assistant", True, False),
    ("chat", "text", {"channel": "whatsapp"}, "assistant", True, False),
    ("chat", "text", None, "briefing", True, False),
    ("assist", "text", None, "assistant", True, False),
])
def test_ironic_only_typed_chat(think_env, client, kind, channel, variant, on, expected):
    asyncio.run(chat_prefs.put("alice", ironic_tone=on))
    from types import SimpleNamespace
    p = SimpleNamespace(user_id="alice")
    assert orchestrator._ironic(p, _Sess(client), channel, kind, variant) is expected
