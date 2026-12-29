#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""A/B of the wake-word speech gate on the REAL keyword model (sherpa-onnx), with synthetic audio.

Python port of `EnergyVad` + `GatedWakeWord` (core/assist .../GatedWakeWord.kt): keep the two in step.
Audio is invented: sentences read by a synthetic voice, scaled to a chosen speech level and mixed with
white noise. Measures, ungated vs gated: keyword recall, false accepts on non-keyword sentences, and the
share of 32 ms frames that reach the model (the CPU the gate saves). NOT measured: a real microphone,
real rooms, real battery.

  python3 kws_gate_ab.py --kws DIR --clips DIR [--reps 3]
"""
import argparse, math, random, sys
from collections import deque
import numpy as np
import sherpa_onnx

KEYWORDS = ("▁HE Y ▁E RI :3.0 #0.05 @ERI\n▁HE Y ▁ Y E RI :3.0 #0.05 @ERI\n▁HE Y ▁A RI :3.0 #0.05 @ERI\n"
            "▁HE Y ▁A IR Y :3.0 #0.05 @ERI\n▁HE Y ▁ ED DI E :3.0 #0.05 @ERI\n")
FRAME = 512

class EnergyVad:
    def __init__(self, min_rms=25.0, ratio=1.5):
        self.min_rms, self.ratio, self.floor, self.primed = min_rms, ratio, 0.0, False
    def is_speech(self, f):
        rms = math.sqrt(float(np.mean(f.astype(np.float64) ** 2)))
        if not self.primed: self.floor, self.primed = rms, True
        sp = rms > max(self.min_rms, self.floor * self.ratio)
        self.floor = 0.8 * self.floor + 0.2 * rms if rms < self.floor else self.floor + (0.001 if sp else 0.01) * (rms - self.floor)
        return sp
    def reset(self): self.primed, self.floor = False, 0.0

class Spotter:
    def __init__(self, kdir):
        self.dir = kdir
        open(f"/tmp/kw.txt", "w").write(KEYWORDS)
        t = "epoch-12-avg-2-chunk-16-left-64"
        self.k = sherpa_onnx.KeywordSpotter(tokens=f"{kdir}/tokens.txt", encoder=f"{kdir}/encoder-{t}.int8.onnx",
            decoder=f"{kdir}/decoder-{t}.onnx", joiner=f"{kdir}/joiner-{t}.int8.onnx", num_threads=1,
            keywords_file="/tmp/kw.txt", provider="cpu")
        self.s = self.k.create_stream()
    def reset(self): self.k.reset_stream(self.s)  # same call as SherpaWakeWord.reset on the phone
    def accept(self, frame):
        self.s.accept_waveform(16000, frame.astype(np.float32) / 32768.0)
        while self.k.is_ready(self.s):
            self.k.decode_stream(self.s)
            if self.k.get_result(self.s):
                self.reset(); return True
        return False

class Gated:
    def __init__(self, inner, pre_ms=800, hang_ms=1200, min_rms=25.0, ratio=1.5):
        self.inner, self.vad, self.pre, self.hang = inner, EnergyVad(min_rms, ratio), pre_ms, hang_ms
        self.ring, self.ring_ms, self.active, self.left, self.fed, self.n = deque(), 0, False, 0, 0, 0
    def accept(self, f):
        self.n += 1; ms = len(f) // 16; sp = self.vad.is_speech(f)
        if self.active:
            self.left = self.hang if sp else self.left - ms
            self.fed += 1; hit = self.inner.accept(f)
            if hit or self.left <= 0: self.active, self.left = False, 0
            return hit
        if not sp:
            self.ring.append(f.copy()); self.ring_ms += ms
            while self.ring_ms > self.pre and len(self.ring) > 1: self.ring_ms -= len(self.ring.popleft()) // 16
            return False
        self.active, self.left = True, self.hang; self.inner.reset(); hit = False
        for o in self.ring:
            self.fed += 1; hit |= self.inner.accept(o)
        self.ring.clear(); self.ring_ms = 0
        self.fed += 1; hit |= self.inner.accept(f)
        if hit: self.active, self.left = False, 0
        return hit

class Ungated:
    def __init__(self, inner): self.inner, self.fed, self.n = inner, 0, 0
    def accept(self, f): self.n += 1; self.fed += 1; return self.inner.accept(f)

def load_wav(path):
    import wave
    w = wave.open(path); sr = w.getframerate()
    x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64)
    if sr != 16000:  # plain linear resampling is enough for a speech-level A/B
        n = int(len(x) * 16000 / sr); x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return x

def run(det, pcm):
    hit = False
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        if det.accept(pcm[i:i + FRAME]): hit = True
    return hit

def scene(speech, rms_speech, noise_rms, rnd, lead_s=3.0, tail_s=1.5):
    sp = speech / (np.sqrt(np.mean(speech ** 2)) + 1e-9) * rms_speech
    n = int((lead_s + tail_s) * 16000) + len(sp)
    x = rnd.normal(0, noise_rms, n)
    off = int(lead_s * 16000); x[off:off + len(sp)] += sp
    return np.clip(x, -32768, 32767).astype(np.int16)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--kws", required=True); ap.add_argument("--clips", required=True, help="dir with pos_*.wav (contain the phrase) and neg_*.wav (do not), any rate")
    ap.add_argument("--reps", type=int, default=2); ap.add_argument("--min-rms", type=float, default=25.0); ap.add_argument("--ratio", type=float, default=1.5); ap.add_argument("--pre-ms", type=int, default=800); ap.add_argument("--hang-ms", type=int, default=1200); a = ap.parse_args()
    import glob
    P = [(p, load_wav(p)) for p in sorted(glob.glob(f"{a.clips}/pos_*.wav"))]
    N = [(p, load_wav(p)) for p in sorted(glob.glob(f"{a.clips}/neg_*.wav"))]
    noise = 25.0
    base = Spotter(a.kws)
    print(f"kws {a.kws}; positives {len(P)} clips x{a.reps}, negatives {len(N)} clips x{a.reps}; room noise RMS {noise:.0f}")
    print(f"{'speech RMS':>10} {'recall ungated':>15} {'recall gated':>13} {'FA ungated':>11} {'FA gated':>9} {'frames fed (neg+silence)':>25}")
    worst = 0.0; worst_lost = 0
    for lvl in (1500, 600, 300, 150, 80):
        lost = 0; won = 0; r = {"u": 0, "g": 0}; fa = {"u": 0, "g": 0}; n_pos = 0; n_neg = 0; fed = 0; tot = 0
        rnd = np.random.default_rng(lvl)
        for rep in range(a.reps):
            for _, c in P:
                x = scene(c, lvl, noise, rnd); n_pos += 1
                u = Ungated(base); base.reset(); hu = run(u, x); r["u"] += hu
                g = Gated(base, a.pre_ms, a.hang_ms, a.min_rms, a.ratio); base.reset(); hg = run(g, x); r["g"] += hg
                lost += int(hu and not hg); won += int(hg and not hu)
            for _, c in N:
                x = scene(c, lvl, noise, rnd); n_neg += 1
                u = Ungated(base); base.reset(); fa["u"] += run(u, x)
                g = Gated(base, a.pre_ms, a.hang_ms, a.min_rms, a.ratio); base.reset(); fa["g"] += run(g, x); fed += g.fed; tot += g.n
        print(f"{lvl:>10} {r['u']:>8}/{n_pos:<6} {r['g']:>7}/{n_pos:<5} {fa['u']:>6}/{n_neg:<4} {fa['g']:>4}/{n_neg:<4} {100*fed/tot:>20.1f}%  paired lost {lost} won {won}")
        worst_lost = max(worst_lost, lost)
        worst = max(worst, (r["u"] - r["g"]) / n_pos)
    # quiet room: only noise
    g = Gated(base, a.pre_ms, a.hang_ms, a.min_rms, a.ratio); base.reset(); run(g, np.random.default_rng(1).normal(0, noise, 16000 * 600).astype(np.int16)); 
    print(f"10 min of room noise only: {100*g.fed/g.n:.2f}% of frames reach the model")
    print(f"WORST aggregate recall loss: {100*worst:.1f} points; max paired loss (ungated hit, gated miss): {worst_lost} clips")
    return 0

if __name__ == "__main__": sys.exit(main())
