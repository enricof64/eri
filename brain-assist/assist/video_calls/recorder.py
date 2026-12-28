# SPDX-License-Identifier: MPL-2.0
"""The recorder participant (slice 2: design in docs/dev/video-call-recording.md).

A recorder backend is a headless participant that joins the room with a HIDDEN token and the room's E2EE key, and writes one
audio file per remote track. It is NOT shipped in this change: `BACKEND` stays None, so the host's record button answers
503 `video.recorder_unavailable` and nothing is ever started or shown as recording that is not. A backend implements
`start(call, recording_id, e2ee_key)` and `stop(recording_id)`; the key is handed over in memory, never stored.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Protocol


class Backend(Protocol):
    async def start(self, call: Dict[str, Any], recording_id: str, e2ee_key: Optional[str]) -> None: ...
    async def stop(self, recording_id: str) -> None: ...


BACKEND: Optional[Backend] = None
