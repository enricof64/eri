# SPDX-License-Identifier: AGPL-3.0-only
"""completion_text: the answer is `content`, the thought is never a fallback."""
from types import SimpleNamespace

import pytest

from brain_core.llm_text import completion_text


@pytest.mark.parametrize("msg,expected", [
    ({"content": "answer"}, "answer"),
    ({"content": " keep spaces "}, " keep spaces "),
    ({"content": None, "reasoning_content": "the thought"}, ""),
    ({"content": "", "reasoning_content": "the thought", "reasoning": "x"}, ""),
    ({"reasoning_content": "the thought"}, ""),
    ({"content": ["a", "b"]}, ""),
    ({}, ""),
    (None, ""),
])
def test_dict_messages(msg, expected):
    assert completion_text(msg) == expected


def test_object_message():
    assert completion_text(SimpleNamespace(content="hi", reasoning_content="t")) == "hi"
    assert completion_text(SimpleNamespace(content=None, reasoning_content="t")) == ""
    assert completion_text(SimpleNamespace(reasoning_content="t")) == ""
