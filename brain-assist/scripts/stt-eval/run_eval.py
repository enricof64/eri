# SPDX-License-Identifier: AGPL-3.0-only
"""Misura le trascrizioni inventate dei turni a voce sul servizio STT vero.

Per ogni clip del corpus (gen_corpus.py) chiama la pipeline dei turni a voce
di brain-assist, `assist.llm.transcribe_speech`, cioè esattamente quello che
fa ws.py dopo `audio_end`, e conta:
- rumore → testo: trascrizioni inventate (l'uscita giusta è "");
- voce → "": frasi vere perse (falsi scarti), e i "grazie" veri tenuti.

Prima/dopo: si lancia due volte con PYTHONPATH su due checkout di
brain-assist (es. origin/main e il ramo). `--raw` aggiunge la riga di base:
Whisper senza VAD né filtro (come la vecchia strada LiteLLM).

Gira dove si vedono speaches e le variabili di brain-assist (STT_BASE ecc.):
  docker exec brain-assist sh -c 'PYTHONPATH=/srv/projects/<checkout>/brain-assist \\
      python -I /srv/projects/<checkout>/brain-assist/scripts/stt-eval/run_eval.py /tmp/stt-eval --raw'
Stampa solo le uscite inventate (mai il testo delle frasi vere, che e' sintetico).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import unicodedata

import httpx


def words(s: str):
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]", " ", s).split()


def tts_failed(rows):
    # Pocket TTS sometimes returns only silence for a single word ("Sì."):
    # those clips are not voice, they are excluded (the VAD says so on the clean version)
    return {r["file"].rsplit("_", 1)[0] for r in rows if r["kind"] == "speech" and r.get("vad_ms", 10**6) < 100}


async def run(d: str, raw: bool):
    sys.path.insert(0, os.environ.get("PYTHONPATH", "."))
    from assist import llm  # noqa: E402  (the checkout chosen with PYTHONPATH)
    from assist.config import settings  # noqa: E402
    s = settings()
    man = json.load(open(os.path.join(d, "manifest.json")))
    rows = []
    for m in man:
        b = open(os.path.join(d, m["file"]), "rb").read()
        r = dict(m)
        t0 = time.perf_counter()
        r["out"] = await llm.transcribe_speech(b, "turn.wav", "it", "audio/wav")
        r["ms"] = (time.perf_counter() - t0) * 1000
        if m["file"].endswith("pulito.wav"):
            async with httpx.AsyncClient(timeout=30) as c:
                v = await c.post(f"{s.stt_base}/audio/speech/timestamps", files={"file": ("a.wav", b, "audio/wav")},
                                 data={"threshold": "0.5", "min_silence_duration_ms": "100", "speech_pad_ms": "0"})
                r["vad_ms"] = sum(t["end"] - t["start"] for t in v.json())
        if raw:
            async with httpx.AsyncClient(timeout=60) as c:
                j = (await c.post(f"{s.stt_base}/audio/transcriptions", files={"file": ("a.wav", b, "audio/wav")},
                                  data={"model": s.stt_direct_model, "language": "it"})).json()
                r["raw"] = (j.get("text") or "").strip()
        rows.append(r)
    bad = tts_failed(rows)
    rows = [r for r in rows if not (r["kind"] == "speech" and r["file"].rsplit("_", 1)[0] in bad)]
    noise = [r for r in rows if r["kind"] == "noise"]
    speech = [r for r in rows if r["kind"] == "speech"]
    grazie = [r for r in speech if words(r["ref"]) in (["grazie"], ["grazie", "mille"])]
    like = [r for r in noise if r["cat"] in ("bar_voci_lontane", "tv_lontana", "eco_eri", "verso", "sillaba")]

    def report(name, key):
        fa = [r for r in noise if r[key]]
        fr = [r for r in speech if not r[key]]
        gk = sum(1 for r in grazie if "grazie" in r[key].lower())
        print(f"== {name}")
        print(f"   rumore -> testo inventato : {len(fa):3d}/{len(noise)}  (simili a voce: {sum(1 for r in like if r[key])}/{len(like)}, "
              f"'grazie...': {sum(1 for r in fa if 'grazie' in r[key].lower())})")
        print(f"   voce vera scartata        : {len(fr):3d}/{len(speech)}   'grazie' veri tenuti: {gk}/{len(grazie)}")
        for r in fa:
            print(f"     inventato  {r['file']}: {r[key][:60]!r}")
        for r in fr:
            print(f"     perso      {r['file']}")

    print(f"corpus {d}: {len(noise)} clip di rumore, {len(speech)} di voce ({len(bad) * 3} escluse: TTS vuota)")
    if raw:
        report("Whisper senza VAD ne' filtro", "raw")
    report(f"transcribe_speech ({os.environ.get('PYTHONPATH', '.')}), "
           f"media {sum(r['ms'] for r in rows) / len(rows):.0f} ms/clip", "out")


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1], "--raw" in sys.argv))
