# SPDX-License-Identifier: AGPL-3.0-only
"""Prompt-cache markers for paid cloud models (SPEC §373).

Anthropic caches only what carries `cache_control: {"type": "ephemeral"}`; through LiteLLM the marker is read from
the request itself (content blocks, and a tool's top-level `cache_control`: LiteLLM 1.104
`prompt_templates/factory.py`, `anthropic/chat/transformation.py`). We send it per request, from here, instead of
LiteLLM's per-deployment `cache_control_injection_points`: that one lives in each deployment (changing it means
re-registering them, which resets LiteLLM's budget window), cannot be switched per key, and would also touch
whatever else shares the deployment.

Breakpoints (at most 4, the provider's limit), in render order tools -> system -> messages:
  1. the last tool schema            (Anthropic direct only: OpenRouter's tool schema has no documented marker)
  2. the end of the system prompt
  3. the condensed-conversation summary message, when there is one (it only changes at a condensation)
  4. the last user / tool message    (rolling: the next turn reads up to it and writes the new tail)
An assistant message is never marked (it may carry signed thinking blocks that must go back byte for byte).

Only providers that need a marker get one (`paid_models.cache_markers_for`): Anthropic direct and OpenRouter's
`anthropic/` models. Gemini direct and OpenAI cache by themselves; DeepSeek / Google / xAI through OpenRouter too.
NEVER sent to Gemini direct: LiteLLM turns `cache_control` there into a paid `cachedContents` resource. Local
models are never touched. Nothing is mutated: the caller's messages and tool dicts are copied where marked.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MARK: Dict[str, str] = {"type": "ephemeral"}
MAX_BREAKPOINTS = 4
SUMMARY_PREFIX = "[Summary of the earlier part of this conversation"   # context.SUMMARY_OPEN


def _marked_content(content: Any) -> Optional[List[Dict[str, Any]]]:
    """`content` as a block list whose last block is a text block carrying the marker; None when it cannot be
    (empty, an image last, not text)."""
    if isinstance(content, str):
        return [{"type": "text", "text": content, "cache_control": dict(MARK)}] if content.strip() else None
    if isinstance(content, list) and content and isinstance(content[-1], dict) and content[-1].get("type") == "text" \
            and str(content[-1].get("text") or "").strip():
        return [*content[:-1], {**content[-1], "cache_control": dict(MARK)}]
    return None


def _has_mark(content: Any) -> bool:
    return isinstance(content, list) and any(isinstance(b, dict) and "cache_control" in b for b in content)


def mark(payload: Dict[str, Any], tools_too: bool) -> int:
    """Put the markers on a chat-completions payload, in place on the payload (its lists are replaced by copies).
    Returns how many breakpoints were set."""
    msgs = [dict(m) if isinstance(m, dict) else m for m in (payload.get("messages") or [])]
    used = 0
    taken: set = set()
    plan: List[int] = []
    sys_idx = max((i for i, m in enumerate(msgs) if isinstance(m, dict) and m.get("role") == "system"), default=None)
    if sys_idx is not None:
        plan.append(sys_idx)
    for i, m in enumerate(msgs):
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str) \
                and m["content"].startswith(SUMMARY_PREFIX):
            if m.get("role") == "user":
                plan.append(i)
            break
    for i in range(len(msgs) - 1, -1, -1):
        m = msgs[i]
        if isinstance(m, dict) and m.get("role") in ("user", "tool") and _marked_content(m.get("content")) is not None:
            plan.append(i)
            break
    budget = MAX_BREAKPOINTS - (1 if tools_too and payload.get("tools") else 0)
    for i in plan:
        if used >= budget or i in taken or _has_mark(msgs[i].get("content")):
            continue
        blocks = _marked_content(msgs[i].get("content"))
        if blocks is None:
            continue
        msgs[i]["content"] = blocks
        taken.add(i)
        used += 1
    payload["messages"] = msgs
    tools = payload.get("tools")
    if tools_too and isinstance(tools, list) and tools and isinstance(tools[-1], dict):
        payload["tools"] = [*tools[:-1], {**tools[-1], "cache_control": dict(MARK)}]
        used += 1
    return used


def apply(payload: Dict[str, Any], model: Optional[str]) -> Dict[str, Any]:
    """The request as it should be sent: marked when `model` is a paid model of a provider that caches on a
    marker and its key has caching on, otherwise the very same payload."""
    from . import paid_models
    try:
        if not paid_models.cache_markers_for(model):
            return payload
        m = paid_models.model(model or "")
        p = paid_models.provider(m["provider_id"]) if m else None
        mark(payload, tools_too=bool(p and p["kind"] == "anthropic"))
    except Exception:  # noqa: BLE001 - caching is an optimisation: a failure sends the plain request
        import logging
        logging.getLogger("brain-assist.prompt_cache").exception("cache markers not applied")
    return payload
