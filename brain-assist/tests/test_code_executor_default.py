# SPDX-License-Identifier: MPL-2.0
"""The Code executor has no alias written in the code: CODE_MODEL, else the install's raw model
(an explicit «fast» model first; LLM_MODEL_FAST, LLM_MODEL), else the one central default `llm_guard.RAW_MODEL`; never an `eri*` name
(those are reserved for the ERI Brain endpoint)."""
import pytest

from assist import config, model_registry
from assist import instance as inst
from brain_core import llm_guard


@pytest.fixture
def clean(monkeypatch):
    for k in ("CODE_MODEL", "FAST_MODEL", "ERI_STACK_MODEL_FAST", "ASSIST_MODEL", "LLM_MODEL_FAST", "LLM_MODEL", "ASSIST_CODE_MODELS", "ASSIST_CHAT_MODELS"):
        monkeypatch.delenv(k, raising=False)
    inst.reset()
    config.reset()
    model_registry.reset()
    yield monkeypatch
    inst.reset()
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


def test_executor_follows_an_explicit_fast_model(clean):
    clean.setenv("FAST_MODEL", "my-fast-setting")
    assert _executor() == "my-fast-setting"
    clean.setenv("CODE_MODEL", "my-code")
    assert _executor() == "my-code"


def test_executor_ignores_the_chat_fallback_of_the_fast_role(clean):
    clean.setenv("ASSIST_MODEL", "eri-something")
    assert _executor() == llm_guard.RAW_MODEL


def test_a_saved_fast_model_reaches_the_cached_registry(clean):
    """The owner saves a fast model in Settings while the server runs: no reset in between, the cache key follows it."""
    assert model_registry.load().defaults["code_executor"] == llm_guard.RAW_MODEL
    inst._apply({"stored": {"model_fast": "my-saved-fast"}})
    assert model_registry.load().defaults["code_executor"] == "my-saved-fast"
