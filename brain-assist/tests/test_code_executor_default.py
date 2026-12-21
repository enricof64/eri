# SPDX-License-Identifier: MPL-2.0
"""The Code executor has no alias written in the code: CODE_MODEL, else the install's raw model
(LLM_MODEL_FAST, LLM_MODEL), else the one central default `llm_guard.RAW_MODEL`; never an `eri*` name
(those are reserved for the ERI Brain endpoint)."""
import pytest

from assist import config, model_registry
from brain_core import llm_guard


@pytest.fixture
def clean(monkeypatch):
    for k in ("CODE_MODEL", "LLM_MODEL_FAST", "LLM_MODEL", "ASSIST_CODE_MODELS", "ASSIST_CHAT_MODELS"):
        monkeypatch.delenv(k, raising=False)
    config.reset()
    model_registry.reset()
    yield monkeypatch
    config.reset()
    model_registry.reset()


def _executor():
    config.reset()
    model_registry.reset()
    return model_registry.default_document()["defaults"]["code_executor"]


def test_executor_falls_back_to_the_central_raw_model(clean):
    assert _executor() == llm_guard.RAW_MODEL == "local-nothink"
    assert not _executor().startswith("eri")


def test_executor_follows_the_install_names(clean):
    clean.setenv("LLM_MODEL", "my-base")
    assert _executor() == "my-base"
    clean.setenv("LLM_MODEL_FAST", "my-fast")
    assert _executor() == "my-fast"
    clean.setenv("CODE_MODEL", "my-code")
    assert _executor() == "my-code"
