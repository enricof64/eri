# SPDX-License-Identifier: MPL-2.0
"""The voice area of brain-assist: the assist WebSocket, live dictation, the live-brain event bus, STT clean-up,
spoken-style rules, earcons, the voice profile and test uploads, voice latency metrics.

This is the PUBLIC API of the area. The rest of `assist` imports `voice` and uses only the names below; reaching into
`assist.voice.<module>` from outside fails `tests/test_import_cycles.py::test_area_boundaries`.

- Live brain view (SPEC §221), called from the turn loop: `live_on_emit`, `live_turn_end`, `live_mem_hit`, `live_route`,
  `live_pack`, `live_cache`.
- Spoken style (SPEC §892): `style_is_live`, `style_note`, `ARTIFACT_BRIEF`.
- STT clean-up (SPEC §869): `stt_clean_text`, `stt_clean_segments`, `stt_is_short`, `stt_no_speech`.
- Text to speech: `speakable`, `OUT_RATE`, `WavStripper`; barge-in: `interrupted_text` (SPEC §161).
- Health and erase: `COUNTERS`, `erase_test_files`, `purge_test_files`.
- What `main.py` mounts: `assist_ws`, `dictation_ws`, and the routers `live_router`, `earcons_router`,
  `profile_router`, `me_voice_router`, `test_router`.

Every function resolves its module when it is CALLED, not when it is imported, so a test that patches
`assist.voice.<module>.<name>` still reaches the caller, and importing this package loads nothing: the modules
behind it import the rest of `assist` (llm, orchestrator, approvals...) and `llm` itself imports this package.

What the area imports besides the kernel (errors, auth, config, datadir, lang, spaces, brain, history.service...):
`approvals`, `research_live` and `mcp_client.crypto`, declared in `VOICE_MAY_IMPORT` of the boundary test; the list
may only shrink.
"""
from __future__ import annotations

import importlib
from typing import Any

__all__ = [
    "live_on_emit", "live_turn_end", "live_mem_hit", "live_route", "live_pack", "live_cache",
    "style_is_live", "style_note", "ARTIFACT_BRIEF",
    "stt_clean_text", "stt_clean_segments", "stt_is_short", "stt_no_speech",
    "speakable", "OUT_RATE", "WavStripper", "interrupted_text",
    "COUNTERS", "erase_test_files", "purge_test_files",
    "assist_ws", "dictation_ws", "live_router", "earcons_router", "profile_router", "test_router",
    "me_voice_router",
]

# public name -> (module of this package, attribute). Looked up at access time, never cached.
_EXPORTS = {
    "live_on_emit": ("livebus", "on_emit"), "live_turn_end": ("livebus", "turn_end"), "live_mem_hit": ("livebus", "mem_hit"),
    "live_route": ("livebus", "route"), "live_pack": ("livebus", "pack"), "live_cache": ("livebus", "cache"),
    "style_is_live": ("style", "is_live"), "style_note": ("style", "note"), "ARTIFACT_BRIEF": ("style", "ARTIFACT_BRIEF"),
    "stt_clean_text": ("stt_filter", "clean_text"), "stt_clean_segments": ("stt_filter", "clean_segments"),
    "stt_is_short": ("stt_filter", "is_short"), "stt_no_speech": ("stt_filter", "no_speech"),
    "speakable": ("speech_text", "speakable"), "OUT_RATE": ("ws", "OUT_RATE"), "WavStripper": ("ws", "WavStripper"),
    "interrupted_text": ("rt", "interrupted_text"),
    "COUNTERS": ("metrics", "COUNTERS"),
    "erase_test_files": ("testfiles", "erase_user_files"), "purge_test_files": ("testfiles", "purge"),
    "assist_ws": ("ws", "assist_ws"), "dictation_ws": ("dictation", "dictation_ws"),
    "live_router": ("live_routes", "router"), "earcons_router": ("earcons", "router"),
    "profile_router": ("profile", "router"), "test_router": ("testfiles", "router"),
    "me_voice_router": ("wake_profile", "router"),
}


def __getattr__(name: str) -> Any:
    try:
        mod, attr = _EXPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    return getattr(importlib.import_module(f"{__name__}.{mod}"), attr)


def __dir__() -> list:
    return sorted(set(globals()) | set(_EXPORTS))
