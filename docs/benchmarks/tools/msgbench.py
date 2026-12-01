# SPDX-License-Identifier: AGPL-3.0-only
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "mem0-ingest"))
import sys, glob, os, re, json, collections, time
from extractors import msg as msg_text
def W(t): return collections.Counter(w.lower() for w in re.findall(r"\w+", t))
def f1(a, b):
    i = sum((a & b).values()); return 2 * i / (sum(a.values()) + sum(b.values()) or 1)
for f in sorted(glob.glob("msgs/*.msg")):
    data = open(f, "rb").read()
    try:
        t = time.perf_counter(); a = msg_text._extract_msg_text(data); ta = time.perf_counter() - t
    except Exception as e:
        a = f"ERR {type(e).__name__}: {e}"[:200]; ta = 0
    try:
        t = time.perf_counter(); b = msg_text._olefile_text(data); tb = time.perf_counter() - t
    except Exception as e:
        b = f"ERR {type(e).__name__}: {e}"[:200]; tb = 0
    ha, hb = a.split("\n")[:3], b.split("\n")[:5]
    print("==", os.path.basename(f), "chars", len(a), len(b), "wordF1 %.3f" % f1(W(a), W(b)), "ms %.0f/%.0f" % (ta * 1000, tb * 1000))
    print("  extract-msg:", [h[:70] for h in ha]); print("  olefile    :", [h[:70] for h in hb])
    wa, wb = W(a), W(b)
    print("  only extract-msg:", [w for w, _ in (wa - wb).most_common(8)], " only olefile:", [w for w, _ in (wb - wa).most_common(8)])
