# SPDX-License-Identifier: MPL-2.0
"""Guards for the services that call the model gateway directly (eri-brain-api, eri-brain-ingest, brain-assist jobs).

Two rules, learnt with thinking-first models (Qwen4 MoE): (1) the request says explicitly whether the model thinks;
(2) the ANSWER is `message.content` only. `reasoning_content` is the thought: with `max_tokens` spent on it the
`content` comes back empty, and a caller that falls back to the thought parses a half-formed draft (it says SAME and
DIFFERENT while it deliberates) and writes it as a decision.

`answer_text` wraps `llm_text.completion_text` (content only, unstripped) and adds the strip and the removal of an
inline thought.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Mapping, Optional

from .llm_text import completion_text

#: chat_template_kwargs of a structured/background call: no thinking, no reasoning_effort next to it (the pair is a 500
#: on Qwen4 and contradictory anywhere)
NO_THINKING: Dict[str, Any] = {"enable_thinking": False}

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.S)


def _strip_inline_thought(text: str) -> str:
    """Remove an inline thought from `content`. Closed `<think>..</think>` blocks go; an UNCLOSED `<think>` (the budget
    ran out mid-thought) means there is no answer at all (""); a bare `</think>` (templates that open the tag
    themselves) means everything before the last one was the thought."""
    text = _THINK_BLOCK.sub("", text)
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    if "<think>" in text:
        return ""
    return text


#: The model a service asks for when it wants the RAW model with no agent around it. Raw-model aliases are `local-*`;
#: `eri-*` names are reserved for the ERI Brain endpoint (the agent with all the tools and memories). A fresh default
#: for a direct caller comes from here, never a literal.
RAW_MODEL = "local-nothink"  # model-name:allow (the central default name of a raw-model call)


def raw_model(env: Optional[Mapping[str, str]] = None) -> str:
    """The raw model of a direct caller that was not told one: `LLM_MODEL_FAST`, else `LLM_MODEL` (the install's own
    names, .env.example), and only then the reference alias `RAW_MODEL`."""
    e = os.environ if env is None else env
    return (str(e.get("LLM_MODEL_FAST") or "").strip() or str(e.get("LLM_MODEL") or "").strip() or RAW_MODEL)


def service_tag(service: str) -> Dict[str, Any]:
    """LiteLLM request `metadata` that tags a call with the service that made it (`service:distill`), so cost and logs
    are attributed per service without a new alias per consumer. LiteLLM keeps it for spend logs and does not forward it."""
    return {"tags": [f"service:{service}"]}


def no_thinking() -> Dict[str, Any]:
    """A fresh copy of the explicit «thinking off» kwargs, to put in a request body as `chat_template_kwargs`."""
    return dict(NO_THINKING)


def answer_text(message: Optional[Mapping[str, Any]]) -> str:
    """The answer of a chat completion `message`: `content` only, stripped, inline thoughts removed. NEVER
    `reasoning_content` / `reasoning`: an empty answer is returned as "" and the caller treats it as «no answer»."""
    if isinstance(message, Mapping) and isinstance(message.get("content"), list):    # content parts
        message = {"content": "".join(str(p.get("text") or "") for p in message["content"] if isinstance(p, Mapping))}
    return _strip_inline_thought(completion_text(message)).strip()


def was_truncated(choice: Optional[Mapping[str, Any]]) -> bool:
    """True when the model stopped on `max_tokens` (`finish_reason=length`): the answer, if any, is cut."""
    return bool(choice) and str((choice or {}).get("finish_reason") or "") == "length"
