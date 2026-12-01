# SPDX-License-Identifier: AGPL-3.0-only
"""Score extractor outputs against fixture ground truth. Usage: gt.py outdir fixturesdir libs"""
import sys, json, re, unicodedata, collections, statistics
from rapidfuzz import fuzz
outdir, fx, libs = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
truth = {**json.load(open(f"{fx}/truth_docx.json")), **json.load(open(f"{fx}/truth_rl.json"))}
def norm(t): return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", t.replace("\x02", "-"))).strip()
def words(t): return [w.lower() for w in re.findall(r"\w+", norm(t))]
def f1(a, b):
    ca, cb = collections.Counter(a), collections.Counter(b); i = sum((ca & cb).values())
    return 0 if not i else 2 * i / (sum(ca.values()) + sum(cb.values()))
import bisect
def order(ref, cand, n=3):
    def sh(ws):
        c = collections.Counter(tuple(ws[i:i+n]) for i in range(len(ws)-n+1))
        return {tuple(ws[i:i+n]): i for i in range(len(ws)-n+1) if c[tuple(ws[i:i+n])] == 1}
    pr, pc = sh(ref), sh(cand)
    seq = [pr[s] for _, s in sorted((pc[s], s) for s in pc if s in pr)]
    if len(seq) < 2: return 0.0
    tails = []
    for x in seq:
        i = bisect.bisect_left(tails, x)
        tails[i:i+1] = [x]
    return len(tails) / max(len(seq), 1) * (len(seq) / max(len(pr), 1))
ACC = set("àèéìòùÈÀÉÌÒÙçâêîôûë")
res = {}
for l in libs:
    D = json.load(open(f"{outdir}/{l}.json"))["docs"]
    for k, t in truth.items():
        got = "\n".join(D[k]["pages"])
        acc_t = sum(1 for ch in unicodedata.normalize("NFC", t) if ch in ACC)
        acc_g = collections.Counter(ch for ch in unicodedata.normalize("NFC", got) if ch in ACC)
        acc_ok = sum(min(c, acc_g[ch]) for ch, c in collections.Counter(ch for ch in unicodedata.normalize("NFC", t) if ch in ACC).items())
        res[(l, k)] = dict(sim=fuzz.ratio(norm(t), norm(got)) / 100, wf1=f1(words(t), words(got)), order=order(words(t), words(got)),
                           acc=(acc_ok / acc_t) if acc_t else None)
print("fixture".ljust(10), *[l[:14].rjust(15) for l in libs])
for k in truth:
    print(k.ljust(10), *[("%.3f/%.3f/%.2f" % (res[(l, k)]["sim"], res[(l, k)]["wf1"], res[(l, k)]["order"])).rjust(15) for l in libs])
print("MEAN".ljust(10), *[("%.3f/%.3f/%.2f" % tuple(statistics.mean(res[(l, k)][m] for k in truth) for m in ("sim", "wf1", "order"))).rjust(15) for l in libs])
print("accents".ljust(10), *[("%.3f" % statistics.mean(res[(l, k)]["acc"] for k in truth if res[(l, k)]["acc"] is not None)).rjust(15) for l in libs])
json.dump({f"{l}|{k}": v for (l, k), v in res.items()}, open(f"{outdir}/gt.json", "w"), indent=1)
