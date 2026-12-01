# SPDX-License-Identifier: AGPL-3.0-only
"""Compare extractor outputs against pymupdf. Usage: python compare.py outdir pdfdir"""
import sys, os, json, re, unicodedata, collections, statistics
from rapidfuzz import fuzz
outdir, pdfdir = sys.argv[1:3]
LIBS = sys.argv[3].split(",") if len(sys.argv) > 3 else ["pymupdf", "pypdfium2", "ship", "pypdf", "pdfminer"]
VOTERS = os.getenv("VOTERS", "pymupdf,pypdfium2,pypdf,pdfminer").split(",")
R = {l: json.load(open(f"{outdir}/{l}.json")) for l in set(LIBS) | set(os.getenv("VOTERS", "pymupdf,pypdfium2,pypdf,pdfminer").split(","))}
ACC = re.compile(r"[àèéìíòóùúÀÈÉÌÒÙ]")
COMB = re.compile(r"[̀-ͯ]")
LIG = re.compile(r"[ﬀ-ﬆ]")
HYPH = re.compile(r"\w-\n\w")
CTRL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f�]")
WORD = re.compile(r"\w+", re.U)

def norm(t):
    t = unicodedata.normalize("NFKC", t)
    return re.sub(r"\s+", " ", t).strip()

def words(t): return [w.lower() for w in WORD.findall(norm(t))]

def f1(a, b):
    ca, cb = collections.Counter(a), collections.Counter(b)
    inter = sum((ca & cb).values())
    if not a and not b: return 1.0
    if not inter: return 0.0
    p, r = inter / sum(cb.values()), inter / sum(ca.values())
    return 2 * p * r / (p + r)

def order_score(ref_words, cand_words, n=4):
    """Fraction of consecutive shared unique n-gram shingles (in candidate order)
    that also appear in increasing order in the reference. 1.0 = same reading order."""
    def sh(ws):
        d = collections.Counter(tuple(ws[i:i+n]) for i in range(len(ws)-n+1))
        pos = {}
        for i in range(len(ws)-n+1):
            s = tuple(ws[i:i+n])
            if d[s] == 1: pos[s] = i
        return pos
    pr, pc = sh(ref_words), sh(cand_words)
    common = sorted((pc[s], pr[s]) for s in pc if s in pr)
    if len(common) < 2: return None
    seq = [r for _, r in common]
    # longest increasing subsequence / len  (robust to block moves)
    import bisect
    tails = []
    for x in seq:
        i = bisect.bisect_left(tails, x)
        if i == len(tails): tails.append(x)
        else: tails[i] = x
    return len(tails) / len(seq)

# multi-column detection from pymupdf blocks
import fitz
multicol = collections.defaultdict(set)
for k in R["pymupdf"]["docs"]:
    d = fitz.open(os.path.join(pdfdir, k + ".pdf"))
    for i, p in enumerate(d):
        W = p.rect.width
        bl = [b for b in p.get_text("blocks") if b[6] == 0 and len(b[4].strip()) > 80]
        left = [b for b in bl if b[2] < W * 0.55]
        right = [b for b in bl if b[0] > W * 0.45]
        if len(left) >= 2 and len(right) >= 2:
            # overlapping vertical span = columns side by side
            if min(max(b[3] for b in left), max(b[3] for b in right)) - max(min(b[1] for b in left), min(b[1] for b in right)) > 100:
                multicol[k].add(i)

def consensus(k, l):
    """Majority vote among the four independent engines (pymupdf, pdfium, pypdf, pdfminer):
    noise = share of this output's word occurrences whose word appears in no other engine;
    missing = share of words found by >=3 other engines that this output lacks;
    glued = output words absent elsewhere that split into two words present elsewhere."""
    mine = collections.Counter(words("\n".join(R[l]["docs"][k]["pages"])))
    fam = lambda x: "mupdf" if "mupdf" in x else "pdfium" if ("pdfium" in x or x == "ship") else "pdfminer" if "pdfminer" in x else x.split("_")[0]
    others = [collections.Counter(words("\n".join(R[o]["docs"][k]["pages"]))) for o in VOTERS if fam(o) != fam(l)]
    vocab = set().union(*others) if others else set()
    tot = sum(mine.values()) or 1
    noise = sum(c for w, c in mine.items() if w not in vocab)
    glued = 0
    for w, c in mine.items():
        if w not in vocab and len(w) > 3 and any(w[:i] in vocab and w[i:] in vocab for i in range(1, len(w))):
            glued += c
    strong = collections.Counter()
    for o in others: strong.update(set(o))
    need = [w for w, n in strong.items() if n >= 3]
    miss = sum(1 for w in need if w not in mine)
    return noise / tot, miss / max(len(need), 1), glued

rows = []
REF = os.getenv("REF", "pymupdf")
for k, ref in sorted(R[REF]["docs"].items()):
    rtext = "\n".join(ref["pages"])
    rw = words(rtext)
    for l in LIBS:
        c = R[l]["docs"][k]
        t = "\n".join(c["pages"])
        cw = words(t)
        mc = [(i) for i in multicol.get(k, ())]
        mc_order = None
        if mc:
            sc = [order_score(words(ref["pages"][i]), words(c["pages"][i])) for i in mc if i < len(c["pages"])]
            sc = [s for s in sc if s is not None]
            mc_order = statistics.mean(sc) if sc else None
        rows.append(dict(doc=k, lib=l, pages=len(c["pages"]), ref_pages=len(ref["pages"]),
            chars=len(norm(t)), secs=c["secs"], err=c["err"],
            sim=fuzz.ratio(norm(rtext), norm(t)) / 100 ,
            wf1=f1(rw, cw), order=order_score(rw, cw) ,
            mc_pages=len(mc), mc_order=mc_order,
            acc=len(ACC.findall(unicodedata.normalize("NFC", t))), comb=len(COMB.findall(t)),
            lig=len(LIG.findall(t)), hyph=len(HYPH.findall(t)), ctrl=len(CTRL.findall(t)),
            noise=consensus(k, l)[0], missing=consensus(k, l)[1], glued=consensus(k, l)[2],
            sparse=(len(t.strip()) / max(len(c["pages"]), 1)) < 100))
json.dump({"rows": rows, "rss": {l: R[l]["maxrss_mb"] for l in LIBS}, "multicol": {k: sorted(v) for k, v in multicol.items()}}, open(f"{outdir}/compare.json", "w"))

def agg(l):
    rs = [r for r in rows if r["lib"] == l]
    textual = [r for r in rs if not next(x for x in rows if x["doc"] == r["doc"] and x["lib"] == REF)["sparse"]]
    mco = [r["mc_order"] for r in rs if r["mc_order"] is not None]
    return dict(lib=l, docs=len(rs), errors=sum(1 for r in rs if r["err"]),
        page_match=sum(r["pages"] == r["ref_pages"] for r in rs),
        sim_mean=statistics.mean(r["sim"] for r in textual), sim_min=min(r["sim"] for r in textual),
        wf1_mean=statistics.mean(r["wf1"] for r in textual), wf1_min=min(r["wf1"] for r in textual),
        order_mean=statistics.mean(r["order"] for r in textual if r["order"] is not None),
        mc_order=statistics.mean(mco) if mco else None,
        acc=sum(r["acc"] for r in rs), comb=sum(r["comb"] for r in rs), lig=sum(r["lig"] for r in rs),
        hyph=sum(r["hyph"] for r in rs), ctrl=sum(r["ctrl"] for r in rs),
        sparse=sum(r["sparse"] for r in rs), noise=statistics.mean(r["noise"] for r in textual), missing=statistics.mean(r["missing"] for r in textual), glued=sum(r["glued"] for r in rs), chars=sum(r["chars"] for r in rs),
        secs=sum(r["secs"] for r in rs), rss=R[l]["maxrss_mb"])
print("multicol docs:", {k: len(v) for k, v in multicol.items()})
for l in LIBS:
    a = agg(l)
    print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in a.items()}))
print("\nper-doc worst wf1:")
for r in sorted([r for r in rows if r["lib"] != REF], key=lambda r: r["wf1"])[:25]:
    print(r["doc"], r["lib"], "pages", r["pages"], "chars", r["chars"], "wf1 %.3f sim %.3f order %s noise %.3f miss %.3f glued %d" % (r["wf1"], r["sim"], r["order"], r["noise"], r["missing"], r["glued"]), "sparse", r["sparse"], r["err"])
