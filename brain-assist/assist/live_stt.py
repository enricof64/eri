# SPDX-License-Identifier: AGPL-3.0-only
"""Live partial transcripts while someone speaks (SPEC §91).

The phone streams PCM16 16 kHz while the person talks; every
`STT_PARTIALS_MS` this re-transcribes what is not yet "committed" and hands
the text to `emit` as a *tentative* partial. The final text is never made
here: when the person stops, the caller runs the usual `transcribe_speech`
on the whole utterance, which replaces the partials.

Whisper is not a streaming model: a partial is a fresh transcription of the
growing audio. To keep each call cheap on long dictations the audio is cut in
windows: once the open window passes `window_s`, its last partial text is
committed and the next partials only transcribe the audio after it.

One transcription at a time per stream; when the GPU is slower than the
interval the next one simply waits (partials are dropped, never queued).
Audio stays in memory, nothing is stored, nothing logged but sizes.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

log = logging.getLogger("brain-assist.live_stt")

RATE = 16000
BYTES_PER_S = RATE * 2


class LivePartials:
    """Partials for ONE utterance. `audio` is the caller's buffer, which it
    keeps extending; this only reads it."""

    def __init__(self, audio: bytearray, emit: Callable[[str], Awaitable[None]],
                 transcribe: Callable[[bytes], Awaitable[str]], interval_s: float = 1.0,
                 min_new_s: float = 0.5, first_s: float = 0.8, window_s: float = 20.0):
        self.audio = audio
        self._emit = emit
        self._transcribe = transcribe
        self.interval_s = interval_s
        self.min_new = int(min_new_s * BYTES_PER_S)
        self.first = int(first_s * BYTES_PER_S)
        self.window = int(window_s * BYTES_PER_S)
        self.committed = ""          # text of the closed windows
        self.offset = 0              # where the open window starts (bytes)
        self.done_upto = 0           # audio length the last partial covered
        self.last = ""               # last text sent
        self.task: Optional[asyncio.Task] = None
        self.failed = False

    def start(self) -> "LivePartials":
        if self.interval_s > 0:
            self.task = asyncio.create_task(self._loop())
        return self

    async def stop(self) -> None:
        """Stops the partials: after this returns none is emitted any more,
        so the final transcript can never be overtaken by a late partial."""
        t, self.task = self.task, None
        if t is not None:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval_s)
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 — e.g. the socket closed under `emit`
                log.info("partials stopped: %s", type(e).__name__)
                return
            if self.failed:
                return

    async def step(self) -> None:
        """One partial if there is enough new audio (public for the tests)."""
        n = len(self.audio)
        n -= n % 2
        if n < self.first or n - self.done_upto < self.min_new:
            return
        chunk = bytes(self.audio[self.offset:n])
        try:
            text = (await self._transcribe(chunk)).strip()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — partials are best effort
            # one failure ends the partials of this utterance: the final is
            # still made (or fails) on its own path
            log.info("partials off for this utterance: %s", type(e).__name__)
            self.failed = True
            return
        self.done_upto = n
        full = join(self.committed, text)
        if n - self.offset >= self.window and text:
            self.committed, self.offset = full, n
        if full and full != self.last:
            self.last = full
            await self._emit(full)


def join(a: str, b: str) -> str:
    a, b = a.strip(), b.strip()
    return f"{a} {b}" if a and b else (a or b)
