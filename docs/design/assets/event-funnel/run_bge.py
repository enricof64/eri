"""kNN on the stack's own bge-m3 (the persistent CPU copy `bge-m3-cpu` on llama-swap), synthetic items only.
python3 run_bge.py http://127.0.0.1:9292/v1/embeddings OUT.json   (leave-one-out, k=5, similarity-weighted)"""
import sys, json, time, os, math, statistics, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dataset import MAILS, INFRA
T = [(l, f"From: {f}\nSubject: {s}\n\n{b}") for l, _, f, s, b, _, _ in MAILS] + [(l, f"Server alert ({s}): {t}\n{b}") for l, _, s, t, b, _ in INFRA]
def emb(t):
    b = json.dumps({"model": "bge-m3-cpu", "input": t[:1200]}).encode()
    d = json.load(urllib.request.urlopen(urllib.request.Request(sys.argv[1], b, {"Content-Type": "application/json"}), timeout=100))
    v = d["data"][0]["embedding"]; n = math.sqrt(sum(x * x for x in v)); return [x / n for x in v]
emb(T[0][1]); E, lat = [], []
for _, t in T:
    t0 = time.perf_counter(); E.append(emb(t)); lat.append((time.perf_counter() - t0) * 1000)
labs = [l for l, _ in T]; scores = []
for i in range(len(T)):
    sims = sorted(((sum(a * b for a, b in zip(E[i], E[j])), j) for j in range(len(T)) if j != i), reverse=True)[:5]
    w = {"U": 0., "B": 0., "D": 0.}
    for s, j in sims: w[labs[j]] += max(s, 0) ** 4
    z = sum(w.values()) or 1; scores.append({k: v / z for k, v in w.items()})
lat.sort()
R = lambda o: round(o, 3) if isinstance(o, float) else ([R(x) for x in o] if isinstance(o, list) else ({k: R(v) for k, v in o.items()} if isinstance(o, dict) else o))
json.dump(R({"name": "bge-m3-cpu kNN(LOO) via llama-swap", "scores": scores, "labels": labs, "lat_ms_p50": lat[len(lat) // 2], "lat_ms_p95": lat[int(.95 * (len(lat) - 1))],
           "lat_ms_mean": statistics.mean(lat), "maxrss_mb": 0, "threads": 8}), open(sys.argv[2], "w"), indent=0)
