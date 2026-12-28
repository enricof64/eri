#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Simulated bandwidth of the voice profiles (spec 1004): `python3 scripts/voice_profile_bench.py [seconds]`.

A synthetic 'conversation' (a harmonic voice with a moving pitch and noise, 55 % speech / 45 % pauses) goes through the
real encoders of `assist.voice.lowdata`. It measures PAYLOAD bytes, then adds the per-message overhead of a TLS
WebSocket (assumed: 2 B WS header server->client, 6 B client->server (mask), 22 B TLS record header+tag, 40 B IPv4+TCP;
ACKs and retransmissions not counted). Real speech is not a synthetic signal: VBR makes real numbers a little lower in
pauses and a little higher in fast speech; the 16 kbit/s cap keeps both near the target. This is a model, not a field
measurement on a weak 4G link."""
import math
import os
import random
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from assist.voice import lowdata  # noqa: E402

TLS, IPTCP = 22, 40
WS_DOWN, WS_UP = 2, 6


def signal(seconds: float, rate: int) -> list:
    rnd = random.Random(7)
    out, flags = [], []
    for i in range(int(seconds * rate)):
        t = i / rate
        speaking = (t % 5.0) < 2.75          # 2.75 s of speech, 2.25 s of pause, repeating
        f0 = 140 + 30 * math.sin(2 * math.pi * 0.7 * t)
        v = sum(math.sin(2 * math.pi * f0 * k * t) / k for k in range(1, 9)) * 3500
        v *= 0.6 + 0.4 * math.sin(2 * math.pi * 3.3 * t)
        s = (v if speaking else 0.0) + rnd.gauss(0, 600 if speaking else 25)
        out.append(max(-32768, min(32767, int(s))))
        flags.append(speaking)
    return out, flags


def run(seconds: float):
    rows = []
    # standard: arithmetic on what the protocol sends today
    rows.append(("standard up   PCM16 16 kHz", 16000 * 16 / 1000, 16000 * 2 * seconds, 32 * 16, WS_UP))
    rows.append(("standard down PCM16 24 kHz", 24000 * 16 / 1000, 24000 * 2 * seconds, None, WS_DOWN))
    for name, rate, br, ms, ws_hdr, dtx in (("low up   Opus 16 kHz 16k/60ms", 16000, 16000, 60, WS_UP, False),
                                            ("low up   + client DTX (voiced+200ms)", 16000, 16000, 60, WS_UP, True),
                                            ("low down Opus 24 kHz 16k/40ms", 24000, 16000, 40, WS_DOWN, False)):
        pcm, flags = signal(seconds, rate)
        enc = lowdata.OpusEncoder(rate, br, ms)
        n = int(rate * ms / 1000)
        pkts = []
        for i in range(0, len(pcm) - n + 1, n):
            frame = pcm[i:i + n]
            out = enc.feed(struct.pack("<%dh" % n, *frame))
            keep = (not dtx) or any(flags[max(0, i - int(0.2 * rate)): i + n])
            pkts += [(p, keep) for p in out]
        pkts += [(p, True) for p in enc.flush()]
        sent = [p for p, k in pkts if k]
        payload = sum(len(p) for p in sent)
        rows.append((name, payload * 8 / seconds / 1000, payload, len(sent), ws_hdr))
    return rows


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    if not lowdata.available():
        sys.exit("libopus not available in this PyAV build")
    print(f"{'profile':42} {'payload kbit/s':>14} {'MB/min':>7} {'with WS+TLS+TCP kbit/s':>24}")
    for name, kbps, payload, msgs, ws_hdr in run(seconds):
        if msgs is None:                       # standard down: chunks of the TTS (about 100 ms each is typical)
            msgs = int(seconds * 10)
        elif isinstance(msgs, int) and msgs == 32 * 16:
            msgs = int(seconds * 31.25)        # 32 ms frames of 512 samples
        total = payload + msgs * (ws_hdr + TLS + IPTCP)
        print(f"{name:42} {kbps:14.1f} {payload / seconds * 60 / 1e6:7.2f} {total * 8 / seconds / 1000:24.1f}")


if __name__ == "__main__":
    main()
