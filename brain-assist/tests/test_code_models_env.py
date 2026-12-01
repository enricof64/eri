# SPDX-License-Identifier: AGPL-3.0-only
"""ASSIST_CODE_MODELS (SPEC §709): a code-only local model without thinking."""
import json

import pytest

from assist import config, model_registry
from assist.code import model_choice

ROW = {"id": "x-nothink-tuned", "label": "Tuned (local)"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("MODEL_REGISTRY_FILE", raising=False)
    config.reset()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    model_registry.reset()


def _set(mp, raw):
    mp.setenv("ASSIST_CODE_MODELS", raw if isinstance(raw, str) else json.dumps(raw))
    model_registry.reset()


def test_code_only_without_reasoning(_env):
    _set(_env, [ROW])
    code = {r["id"]: r for r in model_registry.visible("someone", "code")}
    assert code["x-nothink-tuned"]["code_roles"] == ["executor"]
    assert "x-nothink-tuned" not in {r["id"] for r in model_registry.visible("someone", "chat")}
    row = next(r for r in model_choice.code_rows(list(code.values()), "") if r["id"] == "x-nothink-tuned")
    assert row["supports_thinking"] is False and row["reasoning_options"] == []
    assert row["start_reasoning"] is None


def test_resolves_as_code_executor_not_planner(_env):
    _set(_env, [ROW])
    ex, _ = model_registry.resolve_code("someone", "x-nothink-tuned", None)
    assert ex.id == "x-nothink-tuned"
    with pytest.raises(model_registry.RegistryError):
        model_registry.resolve_code("someone", None, "x-nothink-tuned")


def test_merged_with_a_registry_file(_env, tmp_path):
    f = tmp_path / "reg.json"
    f.write_text(json.dumps({"providers": [{"id": "litellm", "kind": "litellm"}],
                             "models": [{"id": "other", "provider": "litellm", "uses": ["chat", "code"]}],
                             "defaults": {"code_executor": "other"}}))
    _env.setenv("MODEL_REGISTRY_FILE", str(f))
    _set(_env, [ROW])
    assert {"other", "x-nothink-tuned"} <= set(model_registry.load().models)


def test_invalid_json_is_ignored(_env):
    _set(_env, "not json")
    assert "x-nothink-tuned" not in model_registry.load().models
