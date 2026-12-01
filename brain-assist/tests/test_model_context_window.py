# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §141: a local model's context window, when the registry does not say,
is the backend's real n_ctx (MODEL_CONTEXT_WINDOW); the clients subtract their
safety margin."""
from assist import model_registry

DOC = {"providers": [{"id": "litellm", "kind": "litellm"}],
       "models": [{"id": "eri-high", "provider": "litellm", "uses": ["chat", "code"]},
                  {"id": "small", "provider": "litellm", "uses": ["chat"], "context_window": 32768}]}


def test_default_window_is_the_backend_ctx(monkeypatch):
    monkeypatch.delenv("MODEL_CONTEXT_WINDOW", raising=False)
    reg, _ = model_registry.parse(DOC)
    assert reg.models["eri-high"].context_window == model_registry.DEFAULT_CONTEXT_WINDOW
    monkeypatch.setenv("MODEL_CONTEXT_WINDOW", "131072")
    reg, _ = model_registry.parse(DOC)
    assert reg.models["eri-high"].context_window == 131072
    # an explicit registry value wins
    assert reg.models["small"].context_window == 32768


def test_bad_values_fall_back(monkeypatch):
    for bad in ("x", "12", "-5"):
        monkeypatch.setenv("MODEL_CONTEXT_WINDOW", bad)
        assert model_registry.default_context_window() == model_registry.DEFAULT_CONTEXT_WINDOW
