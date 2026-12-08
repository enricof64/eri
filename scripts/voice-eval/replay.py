#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Replays recorded microphone audio through a mirror of the phone's turn logic and counts what
went wrong in a noisy room: turns that never closed (the 20 s cap), turns made of other people's
voices, turns missed. Run it on the WAVs the phone writes with «Registra sessione di test».

    python3 scripts/voice-eval/replay.py session.wav [more.wav] --silero silero_vad.onnx \
        [--expect 10] [--speaker-model wespeaker_en_voxceleb_CAM++.onnx --enroll me1.wav me2.wav] [--log session.log.txt]

Needs `pip install sherpa-onnx numpy`. Silero VAD model: the sherpa-onnx release `asr-models`,
file `silero_vad.onnx`; the speaker model: release `speaker-recongition-models`.

MIRROR, NOT THE REAL THING: this is a Python port of the Kotlin logic in
apps/brain-android/core/assist/src/commonMain/kotlin/io/github/enricof64/eri/shared/assist/voice/
(Endpointer.kt, NearFieldGate.kt, SpeechEvidence.kt, speaker/SpeakerGate.kt, in AssistVoiceSession.kt:
the WAITING and STREAMING branches of onAudioFrame) as of the commit that added this file. It does
not simulate ERI speaking, so barge-in is NOT measured here: that comes from the phone's own log
(`--log`). `test_mirror.py` holds event-sequence fixtures that the Kotlin tests also assert; when the
Kotlin changes, change both. Silero here is sherpa-onnx's, the phone's is android-vad's: close, not identical.
Audio and embeddings are never written anywhere by this script.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import wave
from collections import deque
from dataclasses import dataclass, field

import numpy as np

FRAME = 512
FRAME_MS = 32


# ── Pcm ────────────────────────────────────────────────────────────────────────
def dbfs(frame: np.ndarray) -> float:
    rms = math.sqrt(float(np.mean(frame.astype(np.float64) ** 2))) / 32768.0
    return -96.0 if rms <= 1e-6 else 20 * math.log10(rms)


# ── Endpointer.kt ───────────────────────────────────────────────────────────────
class Endpointer:
    def __init__(self, start_ms=96, end_ms=640, max_ms=20_000):
        self.start_ms, self.end_ms, self.max_ms = start_ms, end_ms, max_ms
        self.arm(None)

    def arm(self, timeout_ms, start_ms=None):
        self.in_speech = False
        self.speech_run = self.silence_run = 0
        self.utter_ms = 0
        self.start = start_ms if start_ms is not None else self.start_ms

    def on_frame(self, speech: bool) -> str:
        if not self.in_speech:
            self.speech_run = self.speech_run + 1 if speech else 0
            if self.speech_run * FRAME_MS >= self.start:
                self.in_speech, self.silence_run, self.utter_ms = True, 0, self.speech_run * FRAME_MS
                return "SPEECH_START"
            return "NONE"
        self.utter_ms += FRAME_MS
        self.silence_run = 0 if speech else self.silence_run + 1
        if self.silence_run * FRAME_MS >= self.end_ms:
            self.in_speech, self.speech_run = False, 0
            return "SPEECH_END"
        if self.utter_ms >= self.max_ms:
            self.in_speech, self.speech_run = False, 0
            return "MAX_LENGTH"
        return "NONE"


# ── NearFieldGate.kt ────────────────────────────────────────────────────────────
class NearField:
    def __init__(self, drop_db=20.0, warmup=6, decay=0.05):
        self.drop_db, self.warmup, self.decay = drop_db, warmup, decay
        self.reset()

    def reset(self):
        self.user_db, self.user_frames, self.dropped = -96.0, 0, 0

    def is_near(self, db):
        return self.drop_db <= 0 or self.user_frames < self.warmup or db >= self.user_db - self.drop_db

    def on_frame(self, speech, db, strong=True):
        if not speech:
            return False
        if self.drop_db <= 0:
            return True
        if not strong and self.user_frames < self.warmup:
            return True
        if self.user_frames >= self.warmup and db < self.user_db - self.drop_db:
            self.dropped += 1
            self.user_db -= self.decay
            return False
        self.user_frames += 1
        w = 1.0 / min(self.user_frames, 16)
        self.user_db = db if self.user_frames == 1 else self.user_db + (db - self.user_db) * w
        return True


# ── SpeechEvidence.kt ───────────────────────────────────────────────────────────
class Evidence:
    def __init__(self, min_ms=192, margin=10.0, rise=0.3, speech_rise=0.03):
        self.min_ms, self.margin, self.rise, self.speech_rise = min_ms, margin, rise, speech_rise
        self.floor = None
        self.strong = 0

    @property
    def enough(self):
        return self.min_ms <= 0 or self.strong * FRAME_MS >= self.min_ms

    def observe(self, db, speech):
        if db <= -90:
            return
        f = self.floor
        if f is None:
            if speech:
                return
            self.floor = db
        elif db < f:
            self.floor = f + (db - f) * 0.3
        else:
            self.floor = f + min(db - f, self.speech_rise if speech else self.rise)

    def is_strong(self, user_speech, db):
        if not user_speech:
            return False
        return True if self.floor is None else db >= self.floor + self.margin


# ── speaker/SpeakerGate.kt ──────────────────────────────────────────────────────
class Gate:
    def __init__(self, extractor, centroids, sr=16000, accept=0.45, reject=0.25, smoothing=0.5,
                 window=32, min_voiced=12, step=6, max_age=20, min_other=10):
        self.ex, self.cen = extractor, centroids
        self.accept, self.reject, self.sm = accept, reject, smoothing
        self.window, self.min_voiced, self.step, self.max_age, self.min_other = window, min_voiced, step, max_age, min_other
        self.ring, self.voiced = deque(), deque()
        self.frames = 0
        self.last_submit = -10**9
        self.last = None  # (smoothed, end_frame)
        self.user_f = self.other_f = 0
        self.embed_ms: list[float] = []

    def on_frame(self, frame, speech):
        self.frames += 1
        self.ring.append(frame)
        self.voiced.append(speech)
        while len(self.ring) > self.window:
            self.ring.popleft()
            self.voiced.popleft()
        if not speech or self.frames - self.last_submit < self.step or sum(self.voiced) < self.min_voiced:
            return
        self.last_submit = self.frames
        # offline replay scores synchronously: the phone scores on a worker (newest wins), so its
        # score can be a few frames older than this one. Latency of that is measured on the phone.
        import time
        t = time.perf_counter()
        emb = embed(self.ex, np.concatenate(list(self.ring)))
        self.embed_ms.append((time.perf_counter() - t) * 1000)
        raw = float(max([emb @ c for c in self.cen] + [emb @ unit(np.mean(self.cen, axis=0))]))
        prev = self.last
        s = raw if prev is None or self.frames - prev[1] > self.max_age else self.sm * raw + (1 - self.sm) * prev[0]
        self.last = (s, self.frames)

    def verdict(self):
        if self.last is None or self.frames - self.last[1] > self.max_age:
            return "UNKNOWN"
        return "USER" if self.last[0] >= self.accept else "OTHER" if self.last[0] <= self.reject else "UNKNOWN"

    def begin_turn(self):
        self.user_f = self.other_f = 0

    def frame_is_user(self, speech, near):
        if not speech:
            return False
        v = self.verdict()
        if v == "USER":
            self.user_f += 1
            return True
        if v == "OTHER":
            self.other_f += 1
            return False
        return near

    def turn_accepted(self):
        return not (self.other_f >= self.min_other and self.user_f == 0)


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else v


def embed(ex, pcm16: np.ndarray):
    s = ex.create_stream()
    s.accept_waveform(16000, pcm16.astype(np.float32) / 32768.0)
    s.input_finished()
    return unit(np.array(ex.compute(s), dtype=np.float32))


# ── the replay ──────────────────────────────────────────────────────────────────
@dataclass
class Result:
    turns: int = 0
    closed: int = 0
    stuck: int = 0
    discarded: int = 0
    turn_ms: list = field(default_factory=list)
    embed_ms: list = field(default_factory=list)


def replay(frames, speech, gate: Gate | None, followup=True) -> Result:
    """The WAITING → STREAMING loop of AssistVoiceSession.onAudioFrame, ERI silent, mic always open."""
    r = Result()
    ep, nf, ev = Endpointer(), NearField(), Evidence()
    waiting, turn_start = True, 0
    ep.arm(None, 160 if followup else None)
    for i, (fr, sp) in enumerate(zip(frames, speech)):
        db = dbfs(fr)
        ev.observe(db, sp)
        if gate:
            gate.on_frame(fr, sp)
        if waiting:
            if ep.on_frame(sp) == "SPEECH_START":
                waiting, turn_start = False, i
                nf.reset()
                ev.strong = 1
                if gate:
                    gate.begin_turn()
                r.turns += 1
            continue
        near = nf.on_frame(sp, db, strong=ev.is_strong(sp, db))
        user = gate.frame_is_user(sp, near) if gate else near
        if ev.is_strong(user, db):
            ev.strong += 1
        e = ep.on_frame(user)
        if e in ("SPEECH_END", "MAX_LENGTH"):
            real = ev.enough and (gate.turn_accepted() if gate else True)
            r.turn_ms.append((i - turn_start) * FRAME_MS)
            if e == "MAX_LENGTH":
                r.stuck += 1
            if real:
                r.closed += 1
            else:
                r.discarded += 1
            waiting = True
            ep.arm(None, 160 if followup else None)
    if gate:
        r.embed_ms = gate.embed_ms
    return r


def read_wav(path):
    with wave.open(path) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2, f"{path}: need 16 kHz mono PCM16"
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def framed(pcm):
    n = len(pcm) // FRAME
    return [pcm[i * FRAME:(i + 1) * FRAME] for i in range(n)]


def vad_flags(frames, silero):
    import sherpa_onnx
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = silero
    cfg.silero_vad.threshold = 0.5
    cfg.silero_vad.min_silence_duration = 0.0
    cfg.silero_vad.min_speech_duration = 0.0
    cfg.silero_vad.window_size = FRAME
    cfg.sample_rate = 16000
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)
    out = []
    for fr in frames:
        vad.accept_waveform(fr.astype(np.float32) / 32768.0)
        out.append(bool(vad.is_speech_detected()))
        while not vad.empty():
            vad.pop()
    return out


def enroll(ex, wavs):
    cens = []
    for p in wavs:
        pcm = read_wav(p)
        embs = [embed(ex, pcm[s:s + 24000]) for s in range(0, max(1, len(pcm) - 24000 + 1), 12000)]
        cens.append(unit(np.mean(embs, axis=0)))
    return cens


def summarize_log(path):
    txt = open(path, encoding="utf-8").read()
    c = lambda pat: len(re.findall(pat, txt))
    wall = [float(x) for x in re.findall(r"wall ([0-9.]+) ms", txt)]
    cpu = [float(x) for x in re.findall(r"cpu ([0-9.]+) ms", txt)]
    return {"barge_in": c(r"\bbarge-in\b"), "discarded": c(r"scartato"), "gate_turns_other_only": c(r"solo voci di altri"),
            "verifier_wall_ms_per_window": wall[-1] if wall else None, "verifier_cpu_ms_per_window": cpu[-1] if cpu else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wavs", nargs="+")
    ap.add_argument("--silero", required=True)
    ap.add_argument("--expect", type=int, help="how many utterances you really said in total (to estimate missed / false turns)")
    ap.add_argument("--speaker-model")
    ap.add_argument("--enroll", nargs="+", help="WAVs of your own voice (a few seconds each) to build a profile for the gate")
    ap.add_argument("--log", help="the phone's .log.txt (barge-ins, discards, verifier cost)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    ex = None
    if a.speaker_model and a.enroll:
        import sherpa_onnx
        ex = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=a.speaker_model, num_threads=1))
        cens = enroll(ex, a.enroll)
    rows = {}
    for label in ("today", "gate"):
        if label == "gate" and ex is None:
            continue
        tot = Result()
        for p in a.wavs:
            frames = framed(read_wav(p))
            sp = vad_flags(frames, a.silero)
            r = replay(frames, sp, Gate(ex, cens) if label == "gate" else None)
            tot.turns += r.turns; tot.closed += r.closed; tot.stuck += r.stuck; tot.discarded += r.discarded
            tot.turn_ms += r.turn_ms; tot.embed_ms += r.embed_ms
        rows[label] = {
            "turns_opened": tot.turns, "answered": tot.closed, "discarded_as_not_you": tot.discarded,
            "stuck_at_20s": tot.stuck,
            "mean_turn_s": round(sum(tot.turn_ms) / len(tot.turn_ms) / 1000, 2) if tot.turn_ms else None,
            "missed_estimate": max(0, a.expect - tot.closed) if a.expect else None,
            "false_turns_estimate": max(0, tot.closed - a.expect) if a.expect else None,
            "embed_ms_per_window_on_this_cpu": round(sum(tot.embed_ms) / len(tot.embed_ms), 1) if tot.embed_ms else None,
        }
    out = {"replay": rows}
    if a.log:
        out["phone_log"] = summarize_log(a.log)
    if a.json:
        print(json.dumps(out, indent=2))
        return
    keys = list(next(iter(rows.values())).keys())
    print(f"{'':32}" + "".join(f"{k:>12}" for k in rows))
    for k in keys:
        print(f"{k:32}" + "".join(f"{str(rows[r][k]):>12}" for r in rows))
    if a.log:
        print("\nphone log:", json.dumps(out["phone_log"]))


if __name__ == "__main__":
    sys.exit(main())
