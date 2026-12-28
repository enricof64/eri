# SPDX-License-Identifier: MPL-2.0
"""LOW-DATA voice profile of the assistant WebSocket (docs/brain-assist/spec/1004).

Two audio profiles share one protocol:

* `standard` (the default, what every client speaks today): PCM16 mono, 16 kHz up (256 kbit/s), 24 kHz down (384 kbit/s).
* `low`: Opus (RFC 6716) mono, **raw packets, one packet per binary WebSocket message** (a message boundary is a
  packet boundary: no container, no length prefix). Up: 16 kHz, 16 kbit/s, 60 ms frames. Down: 24 kHz, 16 kbit/s,
  40 ms frames. Both VBR, `voip` application. About 14-15 kbit/s of payload each way instead of 256 / 384.

The client asks with `hello.profile = "low"` and keeps `hello.audio_format = "pcm16_16k"` (a server that does not know
the field ignores it, a server that knows it answers in `ready.audio`). The client switches the codec ONLY after
`ready.audio.profile == "low"`; absent or `"standard"` means nothing changed. The server advertises the choice in
`ready.features` (`low_data`) only when libopus is available in this process, and falls back to `standard` otherwise
(never an error: a weak 4G link must still get a voice).

This module is pure codec plumbing (no I/O, no sockets): `OpusEncoder` / `OpusDecoder` wrap PyAV's libopus, which is
already a dependency (`av`, call recordings). The WebSocket layer calls them at the `Conn` boundary so the rest of the
voice path (partials, early STT, silence detection, the 60 s cap) keeps seeing PCM.
"""
from __future__ import annotations

import fractions
import logging
import os
from typing import Dict, List, Optional

log = logging.getLogger("brain-assist.voice.lowdata")

STANDARD = "standard"
LOW = "low"

# what `ready.audio` says for each profile (the client reads these, it does not hard-code them)
PROFILES: Dict[str, Dict[str, dict]] = {
    STANDARD: {
        "up": {"codec": "pcm16", "rate": 16000, "channels": 1},
        "down": {"codec": "pcm16", "rate": 24000, "channels": 1},
    },
    LOW: {
        "up": {"codec": "opus", "rate": 16000, "channels": 1, "bitrate": 16000, "frame_ms": 60, "dtx": True},
        "down": {"codec": "opus", "rate": 24000, "channels": 1, "bitrate": 16000, "frame_ms": 40, "dtx": False},
    },
}
# libopus accepts 8/12/16/24/48 kHz input and these frame durations (ms); we use two of them
_FRAME_MS_OK = (10, 20, 40, 60)
MAX_PACKET = 1275            # RFC 6716: the largest Opus packet
MAX_PACKET_MS = 120          # RFC 6716: the longest audio one packet can hold


def enabled() -> bool:
    """`VOICE_LOW_DATA` (default on): an operator can switch the profile off without a deploy."""
    return os.getenv("VOICE_LOW_DATA", "1").strip().lower() not in ("0", "false", "no", "off")


_AVAILABLE: Optional[bool] = None


def available() -> bool:
    """libopus present in this PyAV build (cached). False = the server never offers the `low` profile."""
    global _AVAILABLE
    if _AVAILABLE is None:
        try:
            OpusEncoder(16000, 16000, 60).close()
            _AVAILABLE = True
        except Exception:  # noqa: BLE001 — no av, no libopus, a broken build: all mean "not offered"
            log.info("low-data voice: libopus not available, profile `low` not offered")
            _AVAILABLE = False
    return _AVAILABLE


def offered() -> bool:
    return enabled() and available()


def choose(requested) -> str:
    """The profile a `hello.profile` gets: `low` only when asked AND offered, else `standard`. Unknown values are `standard`."""
    return LOW if requested == LOW and offered() else STANDARD


def ready_block(profile: str) -> dict:
    """The `ready.audio` object: the profile in force and its parameters."""
    return {"profile": profile, **PROFILES[profile], "available": [STANDARD] + ([LOW] if offered() else [])}


class OpusEncoder:
    """PCM16 mono -> Opus packets, fixed frame, streaming. `feed` keeps the remainder; `flush` pads the last frame with
    silence (the player ignores the few ms) and drains the codec."""

    def __init__(self, rate: int, bitrate: int, frame_ms: int):
        import av
        if frame_ms not in _FRAME_MS_OK:
            raise ValueError("frame_ms")
        self.rate = rate
        ctx = av.CodecContext.create("libopus", "w")
        ctx.sample_rate, ctx.layout, ctx.format, ctx.bit_rate = rate, "mono", "s16", bitrate
        ctx.options = {"application": "voip", "frame_duration": str(frame_ms), "vbr": "on"}
        ctx.time_base = fractions.Fraction(1, rate)
        ctx.open()
        self._ctx = ctx
        self._n = ctx.frame_size                 # samples per frame
        self._buf = bytearray()
        self._pts = 0

    def _encode(self, frame) -> List[bytes]:
        return [bytes(p) for p in self._ctx.encode(frame)]

    def feed(self, pcm: bytes) -> List[bytes]:
        import av
        self._buf += pcm
        out: List[bytes] = []
        step = self._n * 2
        while len(self._buf) >= step:
            chunk, self._buf = bytes(self._buf[:step]), self._buf[step:]
            f = av.AudioFrame(format="s16", layout="mono", samples=self._n)
            f.sample_rate, f.pts = self.rate, self._pts
            f.planes[0].update(chunk)
            self._pts += self._n
            out += self._encode(f)
        return out

    def flush(self) -> List[bytes]:
        out: List[bytes] = []
        if self._buf:
            out += self.feed(b"\x00" * (self._n * 2 - len(self._buf)))
        out += self._encode(None)
        return out

    def close(self) -> None:
        self._ctx = None  # type: ignore[assignment]


class OpusDecoder:
    """Opus packets -> PCM16 mono at `rate`. A packet is validated (size, TOC) before it reaches libopus; a bad packet
    raises `ValueError`, which the caller turns into an `audio.bad_packet` error for the turn."""

    def __init__(self, rate: int):
        import av
        from av.audio.resampler import AudioResampler
        ctx = av.CodecContext.create("libopus", "r")
        ctx.sample_rate, ctx.layout = rate, "mono"
        ctx.open()
        self._ctx = ctx
        self._rs = AudioResampler(format="s16", layout="mono", rate=rate)
        self.rate = rate

    def decode(self, packet: bytes) -> bytes:
        import av
        if not packet or len(packet) > MAX_PACKET:
            raise ValueError("opus packet size")
        out = bytearray()
        try:
            frames = self._ctx.decode(av.Packet(packet))
            for fr in frames:
                for r in self._rs.resample(fr):
                    out += bytes(r.planes[0])[: r.samples * 2]
        except av.error.FFmpegError as e:
            raise ValueError("opus packet invalid") from e
        return bytes(out)
