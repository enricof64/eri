# SPDX-License-Identifier: AGPL-3.0-only
"""LLM-quality audit 2026-12-04, Q4-1: a thinking model that spends max_tokens on the thought leaves `content` empty,
and its `reasoning_content` holds a parsable draft. No ingest caller may read the draft as the answer: nothing is
extracted, tagged or written, and each request says «no thinking» itself."""
from __future__ import annotations

import asyncio
import tempfile
import types

import pytest

from test_support import ING  # noqa: F401
from ingest_core import autotag, distill, media

DRAFT = '["The owner earns 5000 euros a month", "The owner lives in Atlantis"]'


class Resp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"finish_reason": "length",
                             "message": {"content": "", "reasoning_content": DRAFT + ' {"tags": ["x"], "category": "finance"}'}}]}


class Client:
    sent: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, json=None, **k):
        Client.sent.append(json)
        return Resp()


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    Client.sent = []
    fake = types.SimpleNamespace(AsyncClient=Client)         # the suite's offline guard replaces the module's httpx
    for m in (distill, autotag, media):
        monkeypatch.setattr(m, "httpx", fake)
    monkeypatch.setattr(distill, "assert_private_model", lambda m: None)
    monkeypatch.setattr(autotag, "assert_private_model", lambda m: None)
    monkeypatch.setattr(autotag, "AUTOTAG_ENABLED", True)


NO_THINK = {"enable_thinking": False}


def test_extraction_returns_nothing_and_turns_thinking_off():
    assert asyncio.run(distill._extraction_llm("extract")) == ""
    assert Client.sent[-1]["chat_template_kwargs"] == NO_THINK


def test_classifier_returns_nothing():
    assert asyncio.run(distill._classifier_llm("classify")) == ""


def test_weekly_distill_writes_no_memory():
    asyncio.run(distill.distill_to_memory("a long enough document text " * 5, "Doc", "nextcloud", "alice"))
    assert len(Client.sent) == 1                          # the model call only: no memory POST followed the draft
    assert Client.sent[-1]["chat_template_kwargs"] == NO_THINK


def test_autotag_tags_nothing():
    assert asyncio.run(autotag.auto_tag("an electricity bill for the flat, december " * 3, "Bill")) == ([], "")


def test_video_frames_description_is_empty():
    with tempfile.NamedTemporaryFile(suffix=".jpg") as f:
        f.write(b"x" * 10)
        f.flush()
        assert asyncio.run(media._describe_video_frames([f.name], "clip.mp4")) == ""
    assert Client.sent[-1]["chat_template_kwargs"] == NO_THINK
