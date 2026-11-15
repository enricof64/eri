"""Metrics for the funnel experiment. Reads out/*.json (scores per item) and stage0_result.json.
python3 analyze.py OUT_DIR"""
import json, sys, glob, os
sys.path.insert(0, os.path.dirname(__file__))
here = os.path.dirname(os.path.abspath(__file__))
s0 = json.load(open(os.path.join(here, "stage0_result.json")))["with_keywords"]
verdict = [x["verdict"] for x in s0]
tags = [x["tag"] for x in s0]

def auroc(pos, neg):
    if not pos or not neg: return float("nan")
    w = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return w / (len(pos) * len(neg))

def evaluate(res, subset):
    lab = res["labels"]; sc = [s["U"] for s in res["scores"]]
    idx = [i for i in subset]
    pos = [sc[i] for i in idx if lab[i] == "U"]; neg = [sc[i] for i in idx if lab[i] != "U"]
    out = {"n": len(idx), "nU": len(pos), "auroc": auroc(pos, neg)}
    # oracle operating point: lowest threshold that keeps every URGENT; share of B and D that would wake
    if pos:
        t = min(pos)
        out["oracle_pass_B"] = sum(1 for i in idx if lab[i] == "B" and sc[i] >= t) / max(1, sum(1 for i in idx if lab[i] == "B"))
        out["oracle_pass_D"] = sum(1 for i in idx if lab[i] == "D" and sc[i] >= t) / max(1, sum(1 for i in idx if lab[i] == "D"))
    # 2-fold honest estimate: threshold = min URGENT score on the OTHER fold, applied here
    rec, tot, passed, nonu = 0, 0, 0, 0
    for f in (0, 1):
        tr = [i for i in idx if i % 2 != f]; te = [i for i in idx if i % 2 == f]
        tp = [sc[i] for i in tr if lab[i] == "U"]
        if not tp: continue
        t = min(tp)
        for i in te:
            if lab[i] == "U": tot += 1; rec += sc[i] >= t
            else: nonu += 1; passed += sc[i] >= t
    out["cv_recall"] = rec / tot if tot else float("nan"); out["cv_noise_pass"] = passed / nonu if nonu else float("nan")
    return out

if __name__ == "__main__":
    d = sys.argv[1]
    allidx = list(range(len(s0)))
    resid = [i for i in allidx if verdict[i] in ("triage", "vip", "digest")]   # everything the rules did not drop/resolve
    print("residual after stage-0 drop/resolve:", len(resid), "of", len(allidx), " URGENT in it:", sum(1 for i in resid if s0[i]["label"] == "U"))
    for f in sorted(glob.glob(os.path.join(d, "*.json"))):
        r = json.load(open(f))
        a = evaluate(r, allidx); b = evaluate(r, resid)
        fm = lambda o: " ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in o.items())
        print(f"\n{r['name']}  lat p50={r['lat_ms_p50']:.0f}ms p95={r['lat_ms_p95']:.0f}ms rss={r['maxrss_mb']:.0f}MB threads={r['threads']}")
        print("  all     :", fm(a)); print("  residual:", fm(b))
        adv = [(i, tags[i]) for i in allidx if tags[i] == "adv"]
        print("  adversarial (label, U-score):", [(s0[i]["label"], round(r["scores"][i]["U"], 2)) for i, _ in adv])

        if r["name"].startswith("llm"):
            import collections
            c = collections.Counter((l, max(sc, key=sc.get)) for l, sc in zip(r["labels"], r["scores"]))
            nu = sum(v for (l, p), v in c.items() if l == "U"); nn = sum(v for (l, p), v in c.items() if l != "U")
            print("  argmax: URGENT recall %.2f, non-urgent called URGENT %.2f, confusion %s" % (
                c[("U", "U")] / nu, sum(v for (l, p), v in c.items() if l != "U" and p == "U") / nn, dict(sorted(c.items()))))
