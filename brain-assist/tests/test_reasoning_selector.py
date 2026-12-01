# SPDX-License-Identifier: AGPL-3.0-only
"""One reasoning selector (SPEC §123): `reasoning_options` / `default_reasoning` in the
model list, and what a turn with the selector on «No ragionamento» really sends."""
import json
from types import SimpleNamespace

import pytest

from assist import model_registry, orchestrator
from conftest import bearer
from test_code import APP, code_env  # noqa: F401 (fixture)

# The shape of a real configuration: the base model switched by request parameters,
# `high` mapped to the template's top value.
PARAMS = {"model": "base-27b", "off": {"enable_thinking": False},
          "levels": {"low": {"reasoning_effort": "low"}, "medium": {"reasoning_effort": "medium"},
                     "high": {"reasoning_effort": "xhigh"}},
          "default_level": "high"}


@pytest.fixture
def params_env(monkeypatch, tmp_path):
    monkeypatch.setenv("ASSIST_MODEL", "base-nothink")
    monkeypatch.setenv("ASSIST_MODEL_DEEP", "base-high")
    monkeypatch.setenv("MODEL_REGISTRY_FILE", "")
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    monkeypatch.setenv("ASSIST_REASONING_PARAMS", json.dumps(PARAMS))
    from assist import config
    config.reset()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    model_registry.reset()


class TestCaps:
    def test_levels_in_order_after_off(self):
        th = model_registry.parse_thinking(PARAMS, "t")
        c = model_registry.caps(th)
        assert c["reasoning_options"] == ["off", "low", "medium", "high"]
        assert c["default_reasoning"] == "off"
        assert c["default_reasoning_level"] == "high"

    def test_toggle_without_levels(self):
        c = model_registry.caps(model_registry.parse_thinking({"preset": "qwen3"}, "t", "m"))
        assert c["reasoning_options"] == ["off", "on"]
        assert c["default_reasoning"] == "off"

    def test_always_on_has_no_off(self):
        c = model_registry.caps(model_registry.parse_thinking({"preset": "gpt-oss"}, "t", "m"))
        assert c["reasoning_options"] == ["low", "medium", "high"]
        assert c["default_reasoning"] == "medium"
        assert c["thinking_toggle"] is False

    def test_no_reasoning(self):
        c = model_registry.caps({})
        assert c["reasoning_options"] == []
        assert c["default_reasoning"] is None

    def test_old_fields_unchanged(self):
        c = model_registry.caps(model_registry.parse_thinking(PARAMS, "t"))
        assert c["supports_thinking"] is True
        assert c["reasoning_levels"] == ["low", "medium", "high"]
        assert c["thinking_toggle"] is True


class TestWhatTheTurnSends:
    """The diagnosis of the report: the selector OFF sends `thinking:false`, and the
    server switches reasoning off; no field at all does not reason either."""

    def test_off_sends_enable_thinking_false(self, params_env):
        kw = orchestrator._pick_template_kwargs(None, None, thinking=False)
        assert kw == {"enable_thinking": False}
        assert orchestrator._thinks(kw) is False

    def test_level_sends_effort(self, params_env):
        kw = orchestrator._pick_template_kwargs(None, None, thinking=True, level="high")
        assert kw == {"reasoning_effort": "xhigh"}
        assert orchestrator._thinks(kw) is True

    def test_absent_field_is_the_plain_default_model(self, params_env):
        assert orchestrator._pick_template_kwargs(None, None, thinking=None) is None
        r = SimpleNamespace(deep=False)
        assert orchestrator._pick_model(None, r, None, thinking=None) == "base-nothink"


class TestHttp:
    def test_registry_exposes_options(self, client, code_env, params_env, fake):  # noqa: F811
        fake.add_token("sbmcp_test", "erin", ["erin"])
        r = client.get("/v1/models/registry?use=chat", headers=bearer("sbmcp_test"))
        assert r.status_code == 200
        d = r.json()
        for caps in (d["auto"], d["default_model"]):
            assert caps["reasoning_options"] == ["off", "low", "medium", "high"]
            assert caps["default_reasoning"] == "off"
