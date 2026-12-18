# SPDX-License-Identifier: MPL-2.0
"""The alias check names what LiteLLM does not serve (regression, 2026-11-14: `qwen3.8-27b`). Read-only."""
import asyncio
import json
import logging

import httpx
import pytest

from assist import alias_check, model_registry
from assist import config
from test_code import code_env  # noqa: F401 (fixture)

PARAMS = {"model": "qwen3.8-27b", "off": {"enable_thinking": False},
          "levels": {"low": {"reasoning_effort": "low"}, "high": {"reasoning_effort": "xhigh"}},
          "default_level": "high"}


@pytest.fixture
def env(code_env, fake, monkeypatch):  # noqa: F811
    for k, v in {"ASSIST_MODEL": "eri-nothink", "ASSIST_MODEL_DEEP": "eri-high", "CODE_MODEL": "locale-1-high",
                 "ASSIST_REASONING_PARAMS": json.dumps(PARAMS), "LITELLM_ADMIN_KEY": "admin-fake"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ASSIST_REASONING_LEVELS", raising=False)
    config.reset()
    model_registry.reset()
    yield fake
    alias_check._state["absent_defaults"] = set()
    config.reset()
    model_registry.reset()


def _serve(fake, ids):
    fake.routes["GET llm/v1/models"] = lambda req: httpx.Response(200, json={"data": [{"id": i} for i in ids]})


def test_a_renamed_alias_is_named_in_the_log(env, caplog):
    _serve(env, ["role-batch-fixture", "eri-tastiera", "eri-nothink", "eri-high", "locale-1-high", "locale-1", "locale-1-low", "locale-1-tastiera"])        # qwen3.8-27b is gone
    with caplog.at_level(logging.ERROR, logger="brain-assist.aliases"):
        missing = asyncio.run(alias_check.check())
    assert missing == ["qwen3.8-27b"]
    assert "qwen3.8-27b" in caplog.text and "ASSIST_REASONING_PARAMS" in caplog.text
    assert alias_check.status()["missing"] == ["qwen3.8-27b"]


def test_everything_served_says_nothing(env, caplog):
    _serve(env, ["role-batch-fixture", "eri-tastiera", "eri-nothink", "eri-high", "locale-1-high", "qwen3.8-27b", "locale-1-low", "locale-1-tastiera"])
    with caplog.at_level(logging.ERROR, logger="brain-assist.aliases"):
        assert asyncio.run(alias_check.check()) == []
    assert caplog.text == ""


def test_an_unreachable_litellm_is_never_a_false_alarm(env, caplog):
    env.routes["GET llm/v1/models"] = lambda req: httpx.Response(502)
    with caplog.at_level(logging.ERROR, logger="brain-assist.aliases"):
        assert asyncio.run(alias_check.check()) == []
    assert caplog.text == ""


def test_the_batch_alias_is_checked_too(env, caplog):
    """BATCH_MODEL (default `role-batch-fixture`) is every batch job's model: a gateway that does not serve it is named."""
    _serve(env, ["eri-tastiera", "eri-nothink", "eri-high", "locale-1-high", "qwen3.8-27b", "locale-1-low", "locale-1-tastiera"])
    with caplog.at_level(logging.ERROR, logger="brain-assist.aliases"):
        missing = asyncio.run(alias_check.check())
    assert missing == ["role-batch-fixture"]
    assert "BATCH_MODEL" in caplog.text


def test_a_plain_endpoint_without_the_text_aliases_logs_no_error(env, caplog):
    """A plain OpenAI-compatible endpoint has no `locale-1-tastiera` / `locale-1-low`: the built-in defaults of the text tools
    are optional, so there is no ERROR, one INFO per alias, and the tools use the fast model."""
    from assist import text_transform
    _serve(env, ["role-batch-fixture", "eri-tastiera", "eri-nothink", "eri-high", "locale-1-high", "qwen3.8-27b"])
    with caplog.at_level(logging.INFO, logger="brain-assist.aliases"):
        missing = asyncio.run(alias_check.check())
        asyncio.run(alias_check.check())          # a second pass says nothing more
    assert missing == []
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    infos = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert len(infos) == 2 and all("locale-1" in m for m in infos)
    assert text_transform.model_for("correct") == "role-batch-fixture"
    assert text_transform.model_for("rewrite") == "role-batch-fixture"


def test_an_explicit_text_alias_that_is_missing_is_still_an_error(env, caplog, monkeypatch):
    monkeypatch.setenv("TEXT_FIX_MODEL", "my-fixer")
    _serve(env, ["role-batch-fixture", "eri-tastiera", "eri-nothink", "eri-high", "locale-1-high", "qwen3.8-27b"])
    with caplog.at_level(logging.ERROR, logger="brain-assist.aliases"):
        missing = asyncio.run(alias_check.check())
    assert missing == ["my-fixer"] and "TEXT_FIX_MODEL" in caplog.text
