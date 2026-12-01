# SPDX-License-Identifier: AGPL-3.0-only
"""Downstream metric: index each extractor's text in a scratch copy of the real
eri-rag-api (same image, same chunker, same bge-m3 embeddings, same hybrid
FTS+vector+rerank search) and check that realistic queries find the passage.
Usage: retrieval.py ingest|queries|search"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "mem0-ingest"))
import json, os, random, re, sys, unicodedata, collections, time
import requests
from extractors import pdf as pdf_text
RAG = "http://deps-bench-rag:8771"
H = {"Authorization": "Bearer bench-token"}
VARIANTS = dict(v.split("=") for v in os.getenv("VARIANTS", "prod=pymupdf,ship=ship,pdfium=pypdfium2,pdfminer=pdfminer").split(","))
QFILE = os.getenv("QFILE", "out/queries.json")
THR = float(os.getenv("THR", "0.6"))
JS = re.compile(r"[\x00-\x08\x0e-\x1f\x7f\ud800-\udfff]")
def scrub(t): return JS.sub("", t.replace("\x0b", "\n").replace("\x0c", "\n"))
cmp = json.load(open("out/compare.json"))["rows"]
DOCS = sorted({r["doc"] for r in cmp if r["lib"] == "pymupdf_c" and not r["sparse"]})
def text(v, k): return scrub("\n".join(json.load(open(f"out/{VARIANTS[v]}.json"))["docs"][k]["pages"])).strip()
def cw(t):
    t = pdf_text.clean(unicodedata.normalize("NFKC", t.replace("\x02", "-\n")))
    return {w.lower() for w in re.findall(r"\w{4,}", t)}

mode = sys.argv[1]
if mode == "ingest":
    for v in os.getenv("INGEST_ONLY", ",".join(VARIANTS)).split(","):
        t0 = time.time(); n = 0
        for k in DOCS:
            r = requests.post(f"{RAG}/v1/ingest", headers=H, timeout=600, json={"text": text(v, k), "source": "bench",
                              "title": f"{k}.pdf", "doc_id": k, "file_type": "pdf", "user_id": v, "content_hash": v + k})
            r.raise_for_status(); n += r.json().get("stored", 0)
        print(v, "chunks", n, "secs", round(time.time() - t0, 1))
elif mode == "queries":
    random.seed(7)
    base, key, model = os.environ["LLM_BASE_URL"], os.environ["LLM_API_KEY"], os.environ["LLM_MODEL"]
    out = []
    per = int(os.getenv("PER_DOC", "3"))
    srcs = os.getenv("QSRC", "prod").split(",")
    for k in DOCS:
        cands = []
        for j in range(20):
            words = text(srcs[j % len(srcs)], k).split()
            if len(words) < 40: break
            i = random.randrange(0, len(words) - 35)
            p = " ".join(words[i:i + 35])
            if len(re.findall(r"[^\W\d_]{4,}", p)) >= 14: cands.append(p)
        for p in cands[:per]:
            msg = ("Here is a passage from one of my documents:\n\n" + p + "\n\nWrite ONE short search query (max 12 words) that I "
                   "would type into my document search to find this passage. Use the passage's language. Paraphrase: do not copy "
                   "more than two consecutive words. Output only the query.")
            r = requests.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=300,
                              json={"model": model, "messages": [{"role": "user", "content": msg}], "temperature": 0.2, "max_tokens": 400,
                                    "chat_template_kwargs": {"enable_thinking": False}})
            r.raise_for_status()
            q = (r.json()["choices"][0]["message"].get("content") or "").strip().strip('"').split("\n")[0][:200]
            if q: out.append({"doc": k, "passage": p, "query": q})
    json.dump(out, open(QFILE, "w"), ensure_ascii=False, indent=1)
    print(len(out), "queries")
elif mode == "search":
    Q = json.load(open(QFILE))
    res = {v: [] for v in VARIANTS}
    top1 = {v: [] for v in VARIANTS}
    for q in Q:
        gold = cw(q["passage"])
        for v in VARIANTS:
            r = requests.post(f"{RAG}/v1/search", headers=H, timeout=300, json={"query": q["query"], "user_id": v, "limit": 10}).json()["results"]
            rank_chunk = rank_doc = None
            for i, hit in enumerate(r):
                if hit["doc_id"] == q["doc"]:
                    rank_doc = rank_doc or i + 1
                    if gold and len(gold & cw(hit["text"])) / len(gold) >= THR:
                        rank_chunk = rank_chunk or i + 1
            res[v].append((rank_chunk, rank_doc))
            top1[v].append((r[0]["doc_id"], r[0]["text"][:120]) if r else None)
    def m(ranks, k): return sum(1 for x in ranks if x and x <= k) / len(ranks)
    summary = {}
    for v in VARIANTS:
        rc = [a for a, _ in res[v]]; rd = [b for _, b in res[v]]
        summary[v] = {"queries": len(rc), "chunk_hit@1": m(rc, 1), "chunk_hit@5": m(rc, 5), "chunk_hit@10": m(rc, 10),
                      "chunk_mrr@10": sum(1 / x for x in rc if x) / len(rc), "doc_hit@1": m(rd, 1), "doc_hit@5": m(rd, 5),
                      "same_top1_doc_as_prod": sum(1 for a, b in zip(top1[v], top1["prod"]) if a and b and a[0] == b[0]) / len(rc)}
        print(v, json.dumps({k: round(x, 3) if isinstance(x, float) else x for k, x in summary[v].items()}))
    # per-query disagreements prod vs ship
    S = os.getenv("SHIP", "ship")
    worse = [(q["doc"], a, b) for q, a, b in zip(Q, [x[0] for x in res["prod"]], [x[0] for x in res[S]]) if (b or 99) > (a or 99)]
    better = [(q["doc"], a, b) for q, a, b in zip(Q, [x[0] for x in res["prod"]], [x[0] for x in res[S]]) if (b or 99) < (a or 99)]
    print("ship worse than prod:", worse); print("ship better than prod:", better)
    json.dump({"summary": summary, "ranks": res}, open(os.getenv("ROUT", "out/retrieval.json"), "w"))
