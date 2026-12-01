# SPDX-License-Identifier: AGPL-3.0-only
"""Confronta configurazioni STT su speaches (:8885). Uso: evalstt.py <cfg,...> [url]"""
import json, os, re, sys, time, unicodedata
import httpx

OUT = "/tmp/stt-noise-test"
URL = sys.argv[2] if len(sys.argv) > 2 else "http://localhost:8885/v1/audio/transcriptions"
TURBO = os.environ.get("STT_MODEL_OVERRIDE", "deepdml/faster-whisper-large-v3-turbo-ct2")
NAMES = ("ERI, Home Assistant, Navidrome, Jellyfin, Immich, Nextcloud, "
         "Paperless, Radarr, Sonarr, Raspberry, Bob, Alice.")
SENTENCE = ("Conversazione in italiano con ERI, l'assistente di casa. Si parla di "
            "Nextcloud, Immich, Home Assistant, Navidrome, Vikunja, Bob ed Alice.")
HOT = "ERI Nextcloud Immich Navidrome Vikunja Bob Alice Bologna"

CFGS = {
    "frase_nomi": {"model": TURBO, "language": "it", "prompt": SENTENCE + " " + NAMES},
    "frase_nomi_vad": {"model": TURBO, "language": "it", "prompt": SENTENCE + " " + NAMES, "vad_filter": "true"},
    "vad_noprompt": {"model": TURBO, "language": "it", "vad_filter": "true"},
    "attuale": {"model": TURBO, "language": "it", "prompt": NAMES},
    "noprompt": {"model": TURBO, "language": "it"},
    "vad": {"model": TURBO, "language": "it", "prompt": NAMES, "vad_filter": "true"},
    "frase": {"model": TURBO, "language": "it", "prompt": SENTENCE},
    "frase_vad": {"model": TURBO, "language": "it", "prompt": SENTENCE, "vad_filter": "true"},
    "hot": {"model": TURBO, "language": "it", "hotwords": HOT},
    "frase_hot_vad": {"model": TURBO, "language": "it", "prompt": SENTENCE, "hotwords": HOT, "vad_filter": "true"},
}


def norm(s):
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("'", " ")
    return re.sub(r"[^a-z0-9 ]", " ", s).split()


def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        p, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (r[i - 1] != h[j - 1]))
    return d[len(h)], len(r)


refs = json.load(open(f"{OUT}/refs.json"))
files = sorted(os.listdir(f"{OUT}/mix")) + [f"clean:{k}" for k in sorted(refs)]
res = {}
with httpx.Client(timeout=120) as c:
    for cfg in sys.argv[1].split(","):
        rows = []
        for f in files:
            path = f"{OUT}/clean/{f[6:]}.wav" if f.startswith("clean:") else f"{OUT}/mix/{f}"
            data = dict(CFGS[cfg]); data["response_format"] = "verbose_json"
            t = time.time()
            r = c.post(URL, data=data, files={"file": ("a.wav", open(path, "rb"), "audio/wav")})
            ms = round((time.time() - t) * 1000)
            j = r.json()
            segs = [(round(s.get("no_speech_prob", 0), 2), round(s.get("avg_logprob", 0), 2), round(s.get("compression_ratio", 0), 2)) for s in j.get("segments", [])]
            rows.append({"f": f, "text": j.get("text", "").strip(), "ms": ms, "segs": segs})
        res[cfg] = rows
json.dump(res, open(f"{OUT}/res_{os.environ.get('TAG','')}{'_'.join(sys.argv[1].split(','))}.json", "w"), ensure_ascii=False, indent=0)


def key(f):
    if f.startswith("clean:"):
        return "pulito"
    m = re.match(r"s\d+_(\w+)_(\d+)\.wav", f)
    return f"{m.group(1)} {m.group(2)}dB" if m else "solo-rumore"


for cfg, rows in res.items():
    agg = {}
    for r in rows:
        k = key(r["f"])
        sid = r["f"][6:] if r["f"].startswith("clean:") else r["f"][:3]
        if k == "solo-rumore":
            agg.setdefault(k, []).append(r["text"])
            continue
        e, n = wer(refs[sid], r["text"])
        a = agg.setdefault(k, [0, 0, 0])
        a[0] += e; a[1] += n; a[2] += r["ms"]
    print(f"== {cfg}")
    for k in sorted(agg):
        v = agg[k]
        if k == "solo-rumore":
            print(f"   {k}: {v}")
        else:
            print(f"   {k:12s} WER {100 * v[0] / v[1]:5.1f}%   ({v[2] / 12:.0f} ms/clip)")
