# SPDX-License-Identifier: AGPL-3.0-only
"""Sampling profiles of the LOCAL model (SPEC §199).

Two settings per person, edited with the other chat preferences (web, then the apps):
`sampling_chat` (ERI Chat) and `sampling_code` (ERI Code). Each names a profile; empty = the
context's default (chat: `bilanciato`, code: `preciso`).

A profile has two parameter sets, because Qwen asks for different ones with and without thinking:

* `think`: thinking mode      (vendor: temperature 1.0, top_p 0.95, top_k 20, presence 0)
* `plain`: no thinking        (vendor: temperature 0.7, top_p 0.8,  top_k 20, presence 1.5)

`bilanciato` is the vendor set, except the plain presence penalty: 1.5 distorts numbers, names and
code (they legitimately repeat tokens), so it is 0.5. `preciso` is lower and keeps tool calls and
code steady (Qwen's own «precise coding» value for thinking is 0.6). `creativo` is for discussion
and writing. Local models only: an API model keeps the provider's defaults.

Nothing here touches the structured calls (extraction, condensation, routing): they keep their
fixed temperature, because the profile is set only around the chat turn itself.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

PROFILES: Dict[str, Dict[str, Dict[str, Any]]] = {
    "preciso": {
        "think": {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0},
        "plain": {"temperature": 0.3, "top_p": 0.8, "top_k": 20, "presence_penalty": 0.0},
    },
    "bilanciato": {
        "think": {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0},
        "plain": {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 0.5},
    },
    "creativo": {
        "think": {"temperature": 1.0, "top_p": 0.98, "top_k": 40, "presence_penalty": 0.5},
        "plain": {"temperature": 0.9, "top_p": 0.9, "top_k": 40, "presence_penalty": 0.8},
    },
}
LABELS = {"preciso": "Preciso", "bilanciato": "Bilanciato", "creativo": "Creativo"}
DEFAULTS = {"chat": "bilanciato", "code": "preciso"}
CONTEXTS = tuple(DEFAULTS)


def valid(name: Optional[str]) -> bool:
    return bool(name) and name in PROFILES


def choices() -> Dict[str, Any]:
    """What the settings page lists: the profiles with their values, and the defaults."""
    return {"profiles": [{"id": k, "label": LABELS[k], **v} for k, v in PROFILES.items()],
            "defaults": dict(DEFAULTS)}


def profile_for(prefs: Optional[Dict[str, Any]], context: str) -> str:
    """The profile id a person's preferences select for `context` (`chat` | `code`)."""
    name = (prefs or {}).get(f"sampling_{context}")
    return name if valid(name) else DEFAULTS.get(context, "bilanciato")


def params(profile: Optional[str], thinking: bool) -> Dict[str, Any]:
    """The request parameters of a profile ({} for an unknown one: the caller keeps its own)."""
    p = PROFILES.get(profile or "")
    return dict(p["think" if thinking else "plain"]) if p else {}


def explicit(prefs: Optional[Dict[str, Any]], context: str) -> str:
    """The profile a person CHOSE for `context` ('' = none: the owner's per-surface setting applies,
    `local_models.sampling_for`). A person's own style is an explicit request and wins over it."""
    name = (prefs or {}).get(f"sampling_{context}")
    return name if valid(name) else ""
