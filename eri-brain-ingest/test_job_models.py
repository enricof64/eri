# SPDX-License-Identifier: MPL-2.0
"""SPEC 840: the owner's model and thinking for distill/autotag reach eri-brain-ingest's LLM calls."""
import asyncio
import types

import pytest

from test_support import ING  # noqa: F401  (puts packages/ and the ingest modules on the path)
from brain_core import job_models as jm  # noqa: E402
from ingest_core import autotag, distill  # noqa: E402


class _Client:
    sent = []

    def __init__(self, *a, **k):
        self.timeout = k.get("timeout")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, json=None):
        _Client.sent.append({"body": json, "timeout": self.timeout})
        msg = {"content": '{"category": "other", "tags": []}', "reasoning_content": "the thought"}
        return type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: {"choices": [{"message": msg}]}})()


@pytest.fixture(autouse=True)
def _client(monkeypatch):
    _Client.sent = []
    fake = types.SimpleNamespace(AsyncClient=_Client)       # the suite's offline guard replaces the module's httpx
    monkeypatch.setattr(distill, "httpx", fake)
    monkeypatch.setattr(autotag, "httpx", fake)
    monkeypatch.setattr(distill, "assert_private_model", lambda m: None)
    monkeypatch.setattr(autotag, "assert_private_model", lambda m: None)
    monkeypatch.setattr(autotag, "AUTOTAG_ENABLED", True)


def _choice(monkeypatch, choice):
    asked = []
    monkeypatch.setattr(jm, "fetch", lambda job: asked.append(job) or choice)
    return asked


def test_no_choice_keeps_the_jobs_own_request(monkeypatch):
    _choice(monkeypatch, jm.Choice())
    asyncio.run(distill._extraction_llm("text"))
    b = _Client.sent[0]["body"]
    assert b["model"] == distill.DISTILL_MODEL and b["chat_template_kwargs"] == {"enable_thinking": False} and b["max_tokens"] == 4000


def test_a_choice_changes_model_thinking_and_room(monkeypatch):
    asked = _choice(monkeypatch, jm.Choice("chosen", {"reasoning_effort": "low"}, 4096, False, "stored"))
    out = asyncio.run(distill._extraction_llm("text"))
    b = _Client.sent[0]["body"]
    assert asked == ["distill"] and b["model"] == "chosen" and b["reasoning_effort"] == "low" and "chat_template_kwargs" not in b
    assert out == '{"category": "other", "tags": []}'                     # content, never the thought
    asyncio.run(autotag.auto_tag("a long enough excerpt of a document about electricity", "bill"))
    # on the enqueue path the wait is capped (AUTOTAG_TIMEOUT_S) even for a thinking model: a slow answer goes to
    # the pending queue instead of holding the cycle
    assert asked[-1] == "autotag" and _Client.sent[1]["body"]["model"] == "chosen" and _Client.sent[1]["timeout"] == 10
    # the later pass (off the enqueue path) gives the owner's thinking model its room
    asyncio.run(autotag.tag_document("a long enough excerpt of a document about electricity", "bill"))
    assert _Client.sent[2]["body"]["model"] == "chosen" and _Client.sent[2]["timeout"] == 300


def test_ingest_has_no_built_in_endpoint_or_model(monkeypatch):
    from ingest_core import config
    monkeypatch.setattr(config, "LLM_BASE_URL", "")
    monkeypatch.setattr(config, "LLM_MODEL", "")
    with pytest.raises(RuntimeError, match="LLM_BASE_URL and LLM_MODEL"):
        config.require_llm_config()
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://x/v1")
    monkeypatch.setattr(config, "LLM_MODEL", "m")
    config.require_llm_config()
