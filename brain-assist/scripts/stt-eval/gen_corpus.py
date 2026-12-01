# SPDX-License-Identifier: AGPL-3.0-only
"""Corpus for measuring invented transcriptions in voice turns (pill).

Each clip has the shape of a real phone turn: ~480 ms of pre-roll, the
"event" that opened the turn (voice or noise), ~640 ms of tail (the VAD waits
for silence). PCM16 mono 16 kHz, like the WebSocket frames.

- rumore/*: no words. The right output is "" (any text is invented).
- voce/*: synthesized Italian sentences (the server's Pocket TTS and Italian Kokoro),
  clean and with noise at 15 and 5 dB SNR. Among them also a really spoken
  "Grazie.": it must stay.

Standard library only (no numpy): runs inside the brain-assist container.
Usage: python -I gen_corpus.py <folder> [seed]   (writes <folder>/*.wav and manifest.json)
The seed changes the noises and the windows: with a seed different from the one used to
tune the thresholds (20261013) you get a verification set.
"""
from __future__ import annotations

import json
import math
import os
import random
import struct
import sys
import wave

import httpx

SR = 16_000
POCKET = os.environ.get("EVAL_POCKET", "http://pocket-tts-proxy:8000/v1")
KOKORO = os.environ.get("EVAL_KOKORO", "http://whisper-gpu:8000/v1")

PHRASES = [
    "Grazie.", "Grazie mille.", "Sì.", "No.", "Ok.", "Ciao Eri.", "Spegni la luce.",
    "Grazie, spegni la luce della cucina.", "Che tempo fa domani a Bologna?",
    "Ricordami di comprare il latte.",
]
VOICES = [(POCKET, "tts-1", "giovanni"), (KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "if_sara"),
          (KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "im_nicola")]


# ── signal synthesis (lists of floats, -1..1) ────────────────────────────────
def db(x: float) -> float:
    return 10 ** (x / 20)


def rms(x):
    return math.sqrt(sum(v * v for v in x) / max(1, len(x))) or 1e-9


def scale_to(x, dbfs):
    k = db(dbfs) / rms(x)
    return [v * k for v in x]


def zeros(ms):
    return [0.0] * int(SR * ms / 1000)


def white(ms, rng):
    return [rng.gauss(0, 1) for _ in range(int(SR * ms / 1000))]


def pink(ms, rng):
    # Paul Kellet filter (cheap) on white noise
    b = [0.0] * 7
    out = []
    for _ in range(int(SR * ms / 1000)):
        w = rng.gauss(0, 1)
        b[0] = 0.99886 * b[0] + w * 0.0555179
        b[1] = 0.99332 * b[1] + w * 0.0750759
        b[2] = 0.96900 * b[2] + w * 0.1538520
        b[3] = 0.86650 * b[3] + w * 0.3104856
        b[4] = 0.55000 * b[4] + w * 0.5329522
        b[5] = -0.7616 * b[5] - w * 0.0168980
        out.append(sum(b[:6]) + b[6] + w * 0.5362)
        b[6] = w * 0.115926
    return out


def brown(ms, rng):
    out, y = [], 0.0
    for _ in range(int(SR * ms / 1000)):
        y = 0.995 * y + rng.gauss(0, 1) * 0.1
        out.append(y)
    return out


def bandpass(x, lo, hi):
    # due poli semplici: passa-alto poi passa-basso
    a_hp = math.exp(-2 * math.pi * lo / SR)
    a_lp = math.exp(-2 * math.pi * hi / SR)
    out, px, hp, lp = [], 0.0, 0.0, 0.0
    for v in x:
        hp = a_hp * (hp + v - px); px = v
        lp = (1 - a_lp) * hp + a_lp * lp
        out.append(lp)
    return out


def envelope(x, attack_ms, release_ms):
    n, a, r = len(x), int(SR * attack_ms / 1000), int(SR * release_ms / 1000)
    return [v * min(1.0, i / max(1, a)) * min(1.0, (n - i) / max(1, r)) for i, v in enumerate(x)]


def mix_at(base, ev, at_ms):
    o = int(SR * at_ms / 1000)
    out = list(base)
    for i, v in enumerate(ev):
        if o + i < len(out):
            out[o + i] += v
    return out


def hum(ms, f0=50.0):
    n = int(SR * ms / 1000)
    return [sum(math.sin(2 * math.pi * f0 * k * i / SR) / k for k in (1, 2, 3, 5)) for i in range(n)]


def knock(rng):
    n = int(SR * 0.12)
    f = rng.uniform(90, 160)
    return [math.sin(2 * math.pi * f * i / SR) * math.exp(-i / (SR * 0.02)) for i in range(n)]


def click(rng):
    n = int(SR * rng.uniform(0.004, 0.01))
    return [rng.gauss(0, 1) * math.exp(-i / (SR * 0.002)) for i in range(n)]


# ── noise-only clips ─────────────────────────────────────────────────────────
def noise_clips(rng):
    out = {}
    for k in range(3):
        L = rng.choice([1300, 1500, 1800, 2400])
        out[f"silenzio_digitale_{k}"] = zeros(L)
        out[f"bianco_basso_{k}"] = scale_to(white(L, rng), -58)
        out[f"rosa_ventola_{k}"] = scale_to(pink(L, rng), -42 + 4 * k)
        out[f"strada_rombo_{k}"] = scale_to([a + 0.5 * b for a, b in zip(brown(L, rng), pink(L, rng))], -34 + 3 * k)
        bg = scale_to(pink(L, rng), -60)
        for _ in range(rng.randint(5, 12)):
            bg = mix_at(bg, scale_to(click(rng), -22), rng.uniform(0, L - 30))
        out[f"tastiera_{k}"] = bg
        bg = scale_to(pink(L, rng), -58)
        cough = envelope(bandpass(white(rng.uniform(150, 280), rng), 300, 3000), 15, 120)
        out[f"tosse_{k}"] = mix_at(bg, scale_to(cough, -20), 480)
        bg = scale_to(pink(L, rng), -60)
        breath = envelope(bandpass(white(450, rng), 500, 5000), 180, 250)
        out[f"respiro_{k}"] = mix_at(bg, scale_to(breath, -36), 400)
        bg = scale_to(pink(L, rng), -58)
        for j in range(rng.randint(2, 3)):
            bg = mix_at(bg, scale_to(knock(rng), -18), 480 + 180 * j)
        out[f"bussare_{k}"] = bg
        out[f"ronzio_{k}"] = [a + b for a, b in zip(scale_to(hum(L), -40), scale_to(pink(L, rng), -55))]
        bg = scale_to(pink(L, rng), -55)
        clap = envelope(bandpass(white(40, rng), 800, 6000), 1, 35)
        out[f"applauso_singolo_{k}"] = mix_at(bg, scale_to(clap, -14), 520)
    return out


# Noises that SOUND like voice (Silero says "voce"): they are the ones that really open
# a turn on the phone and on which Whisper invents. Distant voices (bar, TV),
# the residual echo of ERI's voice after AEC, wordless sounds, a clipped
# syllable.
BABBLE = [(KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "am_adam", "I told him the meeting was moved to Thursday but he never listens."),
          (KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "ff_siwis", "Je pense qu'on devrait partir plus tot pour eviter les bouchons."),
          (KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "if_sara", "No guarda, il treno era in ritardo di mezz'ora e nessuno diceva niente."),
          (KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "bf_emma", "Two cappuccinos and a croissant please.")]
ECHO = [(POCKET, "tts-1", "giovanni", "Fatto, ho spento la luce della cucina. Vuoi che accenda quella del salotto?"),
        (POCKET, "tts-1", "giovanni", "Domani a Bologna diciotto gradi e qualche nuvola.")]
GRUNTS = [(KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "im_nicola", "Mmh."),
          (KOKORO, "speaches-ai/Kokoro-82M-v1.0-ONNX", "if_sara", "Ehm..."),
          (POCKET, "tts-1", "giovanni", "Ah.")]


def speechlike_clips(rng):
    out = {}
    bab = [tts(*v) for v in BABBLE]
    echo = [tts(*v) for v in ECHO]
    grunts = [tts(*v) for v in GRUNTS]
    for k in range(3):
        L = rng.choice([1300, 1600, 2000])
        n = int(SR * L / 1000)
        # bar babble: 2-3 overlapping distant voices, 18-28 dB below a close voice
        b = scale_to(pink(L, rng), -50)
        for src in rng.sample(bab, 3):
            o = rng.randint(0, max(0, len(src) - n))
            b = mix_at(b, scale_to(src[o:o + n], -44 + 3 * k), 0)
        out[f"bar_voci_lontane_{k}"] = b
        # TV in un'altra stanza: una voce sola, lontana e filtrata
        src = bab[k % len(bab)]
        o = rng.randint(0, max(0, len(src) - n))
        out[f"tv_lontana_{k}"] = [a + c for a, c in zip(scale_to(pink(L, rng), -55),
                                                        scale_to(bandpass(src[o:o + n] + [0.0] * n, 300, 3000)[:n], -40 + 2 * k))]
        # residual echo of ERI (imperfect AEC): 300-700 ms of its voice, faint
        src = echo[k % len(echo)]
        m = int(SR * rng.uniform(0.3, 0.7))
        o = rng.randint(0, len(src) - m)
        frag = envelope(bandpass(src[o:o + m], 200, 3500), 20, 60)
        out[f"eco_eri_{k}"] = mix_at(scale_to(pink(L, rng), -58), scale_to(frag, -36 + 3 * k), 300)
        # verso senza parole, a voce normale
        g = grunts[k % len(grunts)]
        out[f"verso_{k}"] = mix_at(scale_to(pink(L, rng), -58), scale_to(g, -26), 480)
        # a clipped syllable (150-250 ms of real voice): the turn opens and that is all
        src = rng.choice(echo + bab)
        m = int(SR * rng.uniform(0.15, 0.25))
        o = rng.randint(0, len(src) - m)
        out[f"sillaba_{k}"] = mix_at(scale_to(pink(L, rng), -58), scale_to(envelope(src[o:o + m], 10, 30), -26), 480)
    return out


# ── voce (TTS) ──────────────────────────────────────────────────────────────
def read_wav_any(b: bytes):
    """WAV PCM16 → float mono at 16 kHz. Pocket TTS writes dummy nframes
    (streaming header): the data block is read to the end of the file."""
    p, ch, rate, data = 12, 1, 24000, None
    while p + 8 <= len(b):
        cid, ln = b[p:p + 4], struct.unpack("<I", b[p + 4:p + 8])[0]
        if cid == b"fmt ":
            ch, rate = struct.unpack("<HI", b[p + 10:p + 16])
        if cid == b"data":
            data = b[p + 8:]
            break
        p += 8 + ln + (ln & 1)
    n = len(data) // 2
    s = struct.unpack("<%dh" % n, data[:2 * n])
    mono = [v / 32768 for v in s[::ch]]
    m = int(len(mono) * SR / rate)
    st = rate / SR
    out = []
    for i in range(m):
        x = i * st; j = int(x); f = x - j
        a = mono[j]; c = mono[j + 1] if j + 1 < len(mono) else a
        out.append(a + (c - a) * f)
    return out


def tts(base, model, voice, text):
    r = httpx.post(f"{base}/audio/speech", json={"model": model, "voice": voice, "input": text,
                                                 "response_format": "wav"}, timeout=120)
    r.raise_for_status()
    x = read_wav_any(r.content)
    # strips the TTS silence at the edges (the real turn has our own pre-roll and tail)
    thr = 0.01
    i = next((k for k, v in enumerate(x) if abs(v) > thr), 0)
    j = len(x) - next((k for k, v in enumerate(reversed(x)) if abs(v) > thr), 0)
    return x[max(0, i - 800):j + 800]


def speech_clips(rng):
    out = {}
    for vi, (base, model, voice) in enumerate(VOICES):
        for pi, text in enumerate(PHRASES):
            sp = scale_to(tts(base, model, voice, text), -22)
            L = 480 + len(sp) * 1000 // SR + 640
            for cond, snr in (("pulito", None), ("snr15", 15), ("snr5", 5)):
                bgk = rng.choice(["rosa", "strada"])
                if snr is None:
                    bg = scale_to(pink(L, rng), -65)
                else:
                    raw = pink(L, rng) if bgk == "rosa" else [a + 0.5 * b for a, b in zip(brown(L, rng), pink(L, rng))]
                    bg = scale_to(raw, -22 - snr)
                out[f"v{vi}_{pi:02d}_{cond}"] = (mix_at(bg, sp, 480), text)
    return out


def save(path, x):
    peak = max(1e-9, max(abs(v) for v in x))
    k = 1.0 if peak <= 0.99 else 0.99 / peak
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(struct.pack("<%dh" % len(x), *(int(max(-1, min(1, v * k)) * 32767) for v in x)))


def main(outdir, seed=20261013):
    os.makedirs(outdir, exist_ok=True)
    rng = random.Random(seed)
    man = []
    for name, x in noise_clips(rng).items():
        save(f"{outdir}/rumore_{name}.wav", x)
        man.append({"file": f"rumore_{name}.wav", "kind": "noise", "ref": "", "cat": name.rsplit("_", 1)[0]})
    for name, x in speechlike_clips(rng).items():
        save(f"{outdir}/rumore_{name}.wav", x)
        man.append({"file": f"rumore_{name}.wav", "kind": "noise", "ref": "", "cat": name.rsplit("_", 1)[0]})
    for name, (x, text) in speech_clips(rng).items():
        save(f"{outdir}/voce_{name}.wav", x)
        man.append({"file": f"voce_{name}.wav", "kind": "speech", "ref": text, "cat": name.split("_")[-1]})
    json.dump(man, open(f"{outdir}/manifest.json", "w"), ensure_ascii=False, indent=1)
    print(len(man), "clip in", outdir)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/stt-eval",
         int(sys.argv[2]) if len(sys.argv) > 2 else 20261013)
