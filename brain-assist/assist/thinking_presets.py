# SPDX-License-Identifier: AGPL-3.0-only
"""Thinking presets for popular local model families (SPEC §37.3.3).

A model's `thinking` config may say `{"preset": "<family>"}` (plus overrides)
instead of spelling out the params form (§37.3.2). A preset defines:

- how thinking is switched: `kwargs` (sent as `chat_template_kwargs`), a
  `system` line (prepended to the system prompt), or nothing (always on);
- the reasoning levels, if any, and the default level;
- the reasoning output format, when the backend does not split it into
  `reasoning_content` (read by `thinking.ThinkSplitter`, which knows them all).

`verified` says whether the mechanism was measured on this project's stack;
the others come from the model docs and are unverified.
"""
from __future__ import annotations

from typing import Any, Dict

# The key of a thinking kwargs dict that carries a system-prompt line instead
# of a template kwarg: `llm._payload` moves it into the system message.
SYSTEM_KEY = "_system_line"

_MAGISTRAL_SYSTEM = (
    "First draft your thinking process (inner monologue) until you arrive at a response. "
    "Format your response using Markdown, and use LaTeX for any mathematical equations. "
    "Write both your thoughts and the response in the same language as the input.\n\n"
    "Your thinking process must follow the template below:[THINK]Your thoughts or/and draft, "
    "like working through an exercise on scratch paper. Be as casual and as long as you want "
    "until you are confident to generate the response to the user.[/THINK]Here, provide a "
    "self-contained response.")

PRESETS: Dict[str, Dict[str, Any]] = {
    # Qwen3 / Qwen3.5 / Qwen3.6: the chat template reads `enable_thinking`.
    "qwen3": {"switch": "kwargs", "format": "<think>", "verified": False,
              "off": {"enable_thinking": False}, "on": {"enable_thinking": True}},
    # Qwen3.8: as qwen3, plus `reasoning_effort` (a sentence in the system
    # prompt; `xhigh` is the template's top value). Measured 2026-10-27.
    "qwen3.8": {"switch": "kwargs", "format": "<think>", "verified": True,
                "off": {"enable_thinking": False},
                "levels": {"low": {"enable_thinking": True, "reasoning_effort": "low"},
                           "medium": {"enable_thinking": True, "reasoning_effort": "medium"},
                           "high": {"enable_thinking": True, "reasoning_effort": "xhigh"}},
                "default_level": "high"},
    # Gemma 4: template kwarg `enable_thinking` (emits the `<|think|>` system
    # token); raw output `<|channel>thought ... <channel|>`.
    "gemma4": {"switch": "kwargs", "format": "<|channel>thought", "verified": False,
               "off": {"enable_thinking": False}, "on": {"enable_thinking": True}},
    # gpt-oss: always reasons; harmony channels; native effort low/medium/high.
    "gpt-oss": {"switch": "none", "format": "harmony", "verified": False, "always_on": True,
                "levels": {"low": {"reasoning_effort": "low"}, "medium": {"reasoning_effort": "medium"},
                           "high": {"reasoning_effort": "high"}},
                "default_level": "medium"},
    # DeepSeek-R1 (and distills): always reasons, no levels; the template
    # opens `<think>` itself, so only `</think>` shows up.
    "deepseek-r1": {"switch": "none", "format": "<think>", "verified": False, "always_on": True},
    # GLM-4.5 / 4.6: template kwarg `enable_thinking`.
    "glm4.5": {"switch": "kwargs", "format": "<think>", "verified": False,
               "off": {"enable_thinking": False}, "on": {"enable_thinking": True}},
    # Magistral: reasons when its system prompt asks for `[THINK]...[/THINK]`.
    "magistral": {"switch": "system", "format": "[THINK]", "verified": False,
                  "off": {}, "on": {SYSTEM_KEY: _MAGISTRAL_SYSTEM}},
    # Llama-Nemotron: the system line `detailed thinking on|off`.
    "nemotron": {"switch": "system", "format": "<think>", "verified": False,
                 "off": {SYSTEM_KEY: "detailed thinking off"}, "on": {SYSTEM_KEY: "detailed thinking on"}},
}
PRESETS["glm4.6"] = PRESETS["glm4.5"]

_SPEC_KEYS = ("off", "on", "levels", "default_level", "always_on")


def expand(raw: Dict[str, Any], model_id: str, where: str) -> Dict[str, Any]:
    """`{preset, ...overrides}` -> a params-form dict (`model` = the overrides'
    `model`, else `model_id`). Unknown preset: ValueError."""
    name = str(raw.get("preset") or "").strip().lower()
    preset = PRESETS.get(name)
    if preset is None:
        raise ValueError(f"{where}: unknown thinking preset {name!r} (known: {', '.join(sorted(PRESETS))})")
    out = {k: preset[k] for k in _SPEC_KEYS if k in preset}
    out.update({k: v for k, v in raw.items() if k != "preset"})
    out.setdefault("model", model_id)
    return out
