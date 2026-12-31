# SPDX-License-Identifier: MPL-2.0
"""The recorder participant (design: docs/dev/video-call-recording.md, SPEC §1019).

Two layers, so everything that does not need a running media server is built and tested here:

* `Capture` is the ONLY part that talks to LiveKit: it joins the room as a hidden participant (token minted here, `tokens.recorder_jwt`)
  with the room's E2EE key and writes audio files. Its implementation (server SDK, or a headless browser if the SDK cannot derive the
  browser's key) is the spike, shipped in the recorder image, not in this file. Until one is installed `BACKEND` stays None and the host's
  button answers 503 `video.recorder_unavailable`: nothing is ever shown as recording that is not.
* `LiveKitRecorder` is the `Backend` the service calls (`start`, `stop`): it mints the hidden token, owns the capture of each recording,
  hands over the key in memory only, and returns the audio files when stopped.

A capture cuts each remote participant's audio into short files at pauses (at most `CHUNK_MAX_S` long, each with its start offset in the
call): that is what lets the later merge interleave the speakers by time without any speaker recognition.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Protocol

from . import settings, tokens

log = logging.getLogger("brain-assist.video_calls")
CHUNK_MAX_S = 120.0


@dataclass
class TrackFile:
    """One audio file of one participant. `offset_s` is when it starts, in seconds from the start of the recording."""
    identity: str
    name: str
    path: str
    offset_s: float
    duration_s: float = 0.0


class Capture(Protocol):
    async def join(self, url: str, token: str, e2ee_key: Optional[str], out_dir: str,
                   on_died: Callable[[], None]) -> None:
        """Join `url` with the hidden `token`, decrypt with `e2ee_key` (None: the call is not encrypted) and write files under
        `out_dir`. `on_died` is called if the capture ends by itself (crash, kicked, room closed). The key is not kept."""

    async def finish(self) -> List[TrackFile]:
        """Leave the room, flush, and return every file written."""

    async def abort(self) -> None:
        """Leave the room and stop writing, best effort."""


class Backend(Protocol):
    async def start(self, call: Dict[str, Any], recording_id: str, e2ee_key: Optional[str]) -> None: ...
    async def stop(self, recording_id: str) -> Optional[List[TrackFile]]: ...


class LiveKitRecorder:
    """The `Backend`: one `Capture` per recording, created by `factory`. A capture that ends by itself is noticed by the sweeper
    (`reap_dead`), which marks the row failed and clears the indicator."""

    def __init__(self, factory: Callable[[], Capture]):
        self._factory = factory
        self._live: Dict[str, Capture] = {}
        self._dead: set = set()

    def alive(self, recording_id: str) -> bool:
        return recording_id in self._live and recording_id not in self._dead

    async def start(self, call: Dict[str, Any], recording_id: str, e2ee_key: Optional[str]) -> None:
        cap = self._factory()
        token = tokens.recorder_jwt(call["id"], recording_id)
        out_dir = f"{settings.recording_dir()}/{recording_id}"
        self._live[recording_id] = cap
        try:
            await cap.join(settings.livekit_url(), token, e2ee_key if call.get("e2ee") else None, out_dir,
                           lambda: self._died(recording_id))
        except BaseException:
            self._live.pop(recording_id, None)
            try:
                await cap.abort()
            except Exception:  # noqa: BLE001
                pass
            raise

    def _died(self, recording_id: str) -> None:
        if recording_id in self._live:
            self._dead.add(recording_id)
            log.warning("video recorder: capture of %s ended by itself", recording_id)

    async def stop(self, recording_id: str) -> Optional[List[TrackFile]]:
        cap = self._live.pop(recording_id, None)
        was_dead = recording_id in self._dead
        self._dead.discard(recording_id)
        if cap is None:
            return None
        try:
            return await cap.finish()
        except Exception:  # noqa: BLE001 - whatever was written is still collected by the caller's failure path
            log.warning("video recorder: finishing %s failed", recording_id)
            if was_dead:
                return None
            raise

    async def reap_dead(self) -> List[str]:
        """Recording ids whose capture ended by itself; the service marks them failed. Called by the sweeper."""
        out = list(self._dead)
        for rid in out:
            cap = self._live.pop(rid, None)
            self._dead.discard(rid)
            if cap is not None:
                try:
                    await cap.abort()
                except Exception:  # noqa: BLE001
                    pass
        return out


BACKEND: Optional[Backend] = None


def install(factory: Callable[[], Capture]) -> LiveKitRecorder:
    """Called by the recorder image's entry point (or a test) with the capture implementation."""
    global BACKEND
    BACKEND = LiveKitRecorder(factory)
    return BACKEND
