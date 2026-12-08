#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Retrieval-mode eval for eri-rag-api: FTS only / vector only / hybrid RRF / hybrid + rerank.

Retrieval ONLY (no answering model). Reads the real corpus, never writes to it.
The four modes run the same SQL, RRF (k=60) and rerank call as `POST /v1/search`
in eri-rag-api/server.py, so the numbers describe production, not a model of it.

  sample   (run inside the eri-rag-api container)  pick random chunks, one per document
  gen      (anywhere with an OpenAI-compatible LLM) two queries per chunk: exact-term + paraphrase
  run      (run inside the eri-rag-api container)  execute the 4 modes, store ranks + latencies
  report   (anywhere)                              recall@1/5/10, MRR, p50/p95, bootstrap CIs
  compare  (anywhere)                              paired comparison of two `run` outputs (variants), per style / source

`run --server /tmp/server.py --set RAG_FTS_RELAXED=1 --set RAG_CAND_LIMIT=40 --set RERANK_TOPN=30` imports the
(patched) eri-rag-api server module inside the container and calls ITS fts_candidates / rrf_merge /
rerank_merged, so a variant is the code that would ship, run read-only against the real corpus.

  docker exec -i eri-rag-api python3 - sample --out /tmp/s.jsonl < scripts/eval/rag_modes.py
  python3 scripts/eval/rag_modes.py gen --samples s.jsonl --out q.jsonl
  docker exec -i eri-rag-api python3 - run --samples /tmp/s.jsonl --queries /tmp/q.jsonl --out /tmp/r.jsonl < scripts/eval/rag_modes.py
  python3 scripts/eval/rag_modes.py report --samples s.jsonl --queries q.jsonl --results r.jsonl

The sample and query files contain document text: keep them off GitHub. `run` stores
only ranks and latencies, `report` prints only aggregates.
Target hit: same (user, source, doc_id) OR a chunk with the same text (duplicate files);
chunk-level hit: same chunk id OR same text.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import time
import urllib.request

USERS = [u.strip() for u in os.environ.get("EVAL_USERS", "alice,family").split(",") if u.strip()]  # the calling person's scopes (env EVAL_USERS); other people's data is never sampled
MODES = ["fts", "vec", "hybrid", "rerank"]
K_RRF = 60


def md5(t: str) -> str:
    return hashlib.md5(t.encode("utf-8", "replace")).hexdigest()


# ---------------------------------------------------------------- sample
STOP = {
    "it": "il lo la gli le di del della dei che per con una non sono come anche più questo nel alla delle degli è",
    "fr": "le la les des du de une est pour dans que qui par sur au aux avec ce cette sont pas plus nous vous",
    "en": "the and of to in is that for with this are was on as be by from or an not",
}


def lang_of(t: str) -> str:
    w = re.findall(r"[a-zàèéìòùçâêîôûœ]+", t.lower())
    sc = {k: sum(1 for x in w if x in set(v.split())) for k, v in STOP.items()}
    k = max(sc, key=sc.get)
    return k if sc[k] >= 3 else "other"


def stratum(p: dict) -> str | None:
    src, ft = p.get("source"), (p.get("file_type") or "").lower()
    if src == "nextcloud":
        if p.get("ocr") or ft in ("png", "jpg", "jpeg"):
            return "nc_ocr"
        if ft == "pdf":
            return "nc_pdf"
        if ft in ("docx", "doc", "pptx", "xlsx", "xls", "rtf", "pages", "csv", "md", "txt", "html", "epub", "eml"):
            return "nc_office"
        return None
    if src in ("wiki", "siyuan"):
        return "wiki"
    if src == "paperless":
        return "paperless"
    if src in ("affine", "digest", "monica", "wealth"):
        return "notes"
    return None


TARGETS = {"nc_pdf": 40, "nc_ocr": 30, "nc_office": 30, "wiki": 40, "paperless": 30, "notes": 20}


def cmd_sample(a):
    import psycopg2
    conn = psycopg2.connect(host=os.environ["POSTGRES_HOST"], port=os.environ.get("POSTGRES_PORT", "5432"),
                            user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
                            dbname=os.environ["POSTGRES_DB"])
    conn.set_session(readonly=True, autocommit=True)
    cur = conn.cursor()
    cur.execute("SET statement_timeout = '120s'")
    rows = []
    cur.execute("""SELECT id, payload FROM eri_rag TABLESAMPLE SYSTEM (%s) REPEATABLE (%s)
                   WHERE payload->>'user_id' = ANY(%s) AND payload->>'source'='nextcloud'""", [a.pct, a.seed, USERS])
    rows += cur.fetchall()
    cur.execute("""SELECT id, payload FROM eri_rag WHERE payload->>'user_id' = ANY(%s)
                   AND payload->>'source' = ANY(%s)""", [USERS, ["wiki", "siyuan", "paperless", "affine", "digest", "monica", "wealth"]])
    rows += cur.fetchall()
    rnd = random.Random(a.seed)
    rnd.shuffle(rows)
    seen_doc, seen_txt, per = set(), set(), {k: [] for k in TARGETS}
    for rid, p in rows:
        s = stratum(p)
        if s is None or len(per[s]) >= TARGETS[s]:
            continue
        tags = p.get("tags") or []
        if "nobrain" in json.dumps(tags).lower():
            continue
        t = p.get("text") or ""
        if not (300 <= len(t) <= 1200):
            continue
        if sum(c.isalpha() for c in t) / len(t) < 0.6:
            continue
        key = (p["user_id"], p["source"], p["doc_id"])
        h = md5(t)
        if key in seen_doc or h in seen_txt:
            continue
        seen_doc.add(key); seen_txt.add(h)
        oc = p.get("ocr") if isinstance(p.get("ocr"), dict) else {}
        per[s].append({"sid": f"s{sum(len(v) for v in per.values()):04d}", "chunk_id": rid, "user_id": p["user_id"],
                       "source": p["source"], "doc_id": p["doc_id"], "stratum": s,
                       "file_type": p.get("file_type"), "lang": lang_of(t), "ocr_conf": oc.get("ocr_confidence"),
                       "text": t, "text_md5": h})
    with open(a.out, "w") as f:
        for v in per.values():
            for r in v:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print({k: len(v) for k, v in per.items()}, file=sys.stderr)


# ---------------------------------------------------------------- gen
PROMPT = """You build a retrieval test set. Below is one passage from a personal document archive.
Write two search queries a person could type to find THIS passage, in the SAME language as the passage.
1. "exact": 3-7 words, a keyword-style query built from distinctive terms, names or numbers that appear in the passage.
2. "paraphrase": one natural-language question or sentence (8-20 words) describing what the passage is about,
   using different words: do NOT reuse the passage's rare or technical words, names, numbers or identifiers.
Reply with ONLY a JSON object: {{"exact": "...", "paraphrase": "..."}}

PASSAGE:
{text}"""


def _toks(t, minlen):
    return {w[:5] for w in re.findall(r"\w+", t.lower()) if len(w) >= minlen}


def _llm(base, key, model, text):
    body = json.dumps({"model": model, "temperature": 0.3, "max_tokens": 300,
                       "messages": [{"role": "user", "content": PROMPT.format(text=text)}]}).encode()
    req = urllib.request.Request(base + "/chat/completions", body,
                                 {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        c = json.load(r)["choices"][0]["message"]["content"] or ""
    m = re.search(r"\{.*\}", c, re.S)
    return json.loads(m.group(0))


def cmd_gen(a):
    base = a.base_url or os.environ.get("LLM_BASE_URL", "http://localhost:8083/v1")
    key = os.environ["LLM_API_KEY"]
    out = open(a.out, "w")
    n = bad = 0
    for line in open(a.samples):
        s = json.loads(line)
        ctoks = _toks(s["text"], 6)
        for attempt in range(3):
            try:
                q = _llm(base, key, a.model, s["text"])
                ex, pa = str(q["exact"]).strip(), str(q["paraphrase"]).strip()
            except Exception:
                continue
            if not ex or not pa:
                continue
            # paraphrase must not lean on the chunk's long words; exact must actually come from it
            if len(_toks(pa, 6) & ctoks) > 1:
                continue
            if len(_toks(ex, 4) & _toks(s["text"], 4)) < 2:
                continue
            for style, qq in (("exact", ex), ("paraphrase", pa)):
                out.write(json.dumps({"qid": f"{s['sid']}-{style[0]}", "sid": s["sid"], "style": style, "query": qq},
                                     ensure_ascii=False) + "\n")
            n += 1
            break
        else:
            bad += 1
        out.flush()
    print(f"chunks with queries: {n}, rejected: {bad}", file=sys.stderr)


# ---------------------------------------------------------------- run
def cmd_run(a):
    import psycopg2, psycopg2.extras, requests
    from pgvector.psycopg2 import register_vector
    conn = psycopg2.connect(host=os.environ["POSTGRES_HOST"], port=os.environ.get("POSTGRES_PORT", "5432"),
                            user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
                            dbname=os.environ["POSTGRES_DB"])
    conn.autocommit = True
    register_vector(conn)
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cur.execute("SET default_transaction_read_only = on; SET statement_timeout = '60s'")
    samples = {s["sid"]: s for s in map(json.loads, open(a.samples))}
    queries = [json.loads(l) for l in open(a.queries)]
    E_URL, E_KEY, E_MODEL = os.environ["EMBED_BASE_URL"], os.environ["EMBED_API_KEY"], os.environ["EMBED_MODEL"]
    RR_URL, RR_MODEL = os.environ["RERANK_URL"].rstrip("/"), os.environ.get("RERANK_MODEL", "reranker")
    RR_PATH, TOPN, LIMIT = os.environ.get("RERANK_PATH", "/rerank"), int(os.environ.get("RERANK_TOPN", "12")), a.limit
    scopes = USERS
    where = "payload->>'user_id' = ANY(%s)"
    srv = None
    if a.server:
        import importlib.util
        for kv in a.set:
            k, v = kv.split("=", 1); os.environ[k] = v
        sys.path.insert(0, "/app")
        sp = importlib.util.spec_from_file_location("srv_variant", a.server)
        srv = importlib.util.module_from_spec(sp); sp.loader.exec_module(srv)
        LIM = srv.candidate_limit(LIMIT)
        print(f"variant: set={a.set} cand_limit={LIM} topn={TOPN}", file=sys.stderr)

    def retry(fn):
        def w(*a, **k):
            for i in range(6):
                try:
                    return fn(*a, **k)
                except requests.exceptions.ConnectionError:
                    time.sleep(2 * (i + 1))
            return fn(*a, **k)
        return w

    @retry
    def embed(t):
        r = requests.post(f"{E_URL}/embeddings", json={"model": E_MODEL, "input": [t[:8000]]},
                          headers={"Authorization": f"Bearer {E_KEY}"}, timeout=60)
        r.raise_for_status()
        return r.json()["data"][0]["embedding"]

    def vec(emb):
        cur.execute(f"""SELECT id, payload, 1-(embedding <=> %s::vector) AS score FROM eri_rag WHERE {where}
                        ORDER BY embedding <=> %s::vector LIMIT %s""", [emb, scopes, emb, LIM if srv else LIMIT])
        return cur.fetchall()

    def fts(q):
        if srv:
            return srv.fts_candidates(cur, where, [scopes], q, LIM)
        cur.execute(f"""SELECT id, payload,
                GREATEST(ts_rank(to_tsvector('simple', payload->>'text'), websearch_to_tsquery('simple', %s)),
                         ts_rank(to_tsvector('italian', payload->>'text'), websearch_to_tsquery('italian', %s))) AS score
            FROM eri_rag WHERE {where}
              AND (to_tsvector('simple', payload->>'text') @@ websearch_to_tsquery('simple', %s)
                OR to_tsvector('italian', payload->>'text') @@ websearch_to_tsquery('italian', %s))
            ORDER BY score DESC LIMIT %s""", [q, q, scopes, q, q, LIMIT])
        return cur.fetchall()

    def rrf(v, f):
        if srv:
            return srv.rrf_merge(v, f)
        fused = {}
        for rank, r in enumerate(v):
            fused[r["id"]] = {"row": r, "rrf": 1 / (K_RRF + rank + 1)}
        for rank, r in enumerate(f):
            if r["id"] in fused:
                fused[r["id"]]["rrf"] += 1 / (K_RRF + rank + 1)
            else:
                fused[r["id"]] = {"row": r, "rrf": 1 / (K_RRF + rank + 1)}
        return sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)

    @retry
    def rerank(q, merged):
        if len(merged) < 2:
            return merged
        if srv:
            # server.rerank_merged swallows errors; call it strictly so failures are counted
            res = srv.rerank_merged(q, merged)
            return res
        docs = [m["row"]["payload"]["text"][:800] for m in merged[:TOPN]]
        rr = requests.post(f"{RR_URL}{RR_PATH}", timeout=60,
                           json={"model": RR_MODEL, "query": q, "documents": docs, "top_n": len(docs)})
        rr.raise_for_status()
        order = sorted(rr.json().get("results", []), key=lambda x: x.get("relevance_score", 0), reverse=True)
        if order:
            return [merged[o["index"]] for o in order if o.get("index") is not None] + merged[TOPN:]
        return merged

    def ranks(rows, s):
        """1-based first rank of a doc hit / chunk hit within the top LIMIT, else None."""
        dr = cr = None
        for i, r in enumerate(rows[:LIMIT], 1):
            p = r["payload"]
            same_txt = md5(p["text"]) == s["text_md5"]
            if cr is None and (r["id"] == s["chunk_id"] or same_txt):
                cr = i
            if dr is None and (same_txt or (p.get("user_id"), p.get("source"), p.get("doc_id")) ==
                               (s["user_id"], s["source"], s["doc_id"])):
                dr = i
        return dr, cr

    t0 = time.perf_counter()
    embed("warm"); rerank("warm", [{"row": {"payload": {"text": "a"}}}, {"row": {"payload": {"text": "b"}}}])
    out = open(a.out, "w")
    for q in queries:
        s = samples[q["sid"]]
        rec = {"qid": q["qid"], "sid": q["sid"], "style": q["style"], "passes": []}
        for _ in range(2):   # pass 0 = first touch, pass 1 = warm caches
            t = time.perf_counter(); e = embed(q["query"]); t_emb = time.perf_counter() - t
            t = time.perf_counter(); v = vec(e); t_vec = time.perf_counter() - t
            t = time.perf_counter(); f = fts(q["query"]); t_fts = time.perf_counter() - t
            merged = rrf(v, f)
            t = time.perf_counter()
            try:
                rr = rerank(q["query"], merged); rr_ok = True
            except Exception:
                rr, rr_ok = merged, False
            t_rr = time.perf_counter() - t
            rec["passes"].append({"t_emb": t_emb, "t_vec": t_vec, "t_fts": t_fts, "t_rr": t_rr, "rr_ok": rr_ok})
            rec["pool"] = len(merged)
            rec["ranks"] = {"fts": ranks(f, s), "vec": ranks(v, s),
                            "hybrid": ranks([m["row"] for m in merged], s), "rerank": ranks([m["row"] for m in rr], s)}
            rec["n"] = {"fts": len(f), "vec": len(v)}
        out.write(json.dumps(rec) + "\n"); out.flush()
    print(f"done {len(queries)} queries in {time.perf_counter() - t0:.0f}s", file=sys.stderr)


# ---------------------------------------------------------------- report
def pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def rr_of(rank):
    return 1.0 / rank if rank else 0.0


def metrics(recs, mode, lvl):
    i = 0 if lvl == "doc" else 1
    rk = [r["ranks"][mode][i] for r in recs]
    n = len(rk) or 1
    return {"R1": sum(1 for x in rk if x and x <= 1) / n, "R5": sum(1 for x in rk if x and x <= 5) / n,
            "R10": sum(1 for x in rk if x) / n, "MRR": sum(rr_of(x) for x in rk) / n}


def lat(recs, mode, warm=True):
    ps = []
    for r in recs:
        p = r["passes"][1 if warm else 0]
        base = {"fts": p["t_fts"], "vec": p["t_emb"] + p["t_vec"], "hybrid": p["t_emb"] + p["t_vec"] + p["t_fts"]}
        ps.append(base[mode] if mode in base else base["hybrid"] + p["t_rr"])
    return pct(ps, .5) * 1000, pct(ps, .95) * 1000


def boot(recs, ma, mb, lvl, B=2000, seed=1):
    i = 0 if lvl == "doc" else 1
    d = [rr_of(r["ranks"][ma][i]) - rr_of(r["ranks"][mb][i]) for r in recs]
    if not d:
        return 0, 0, 0
    rnd = random.Random(seed)
    m = [sum(d[rnd.randrange(len(d))] for _ in d) / len(d) for _ in range(B)]
    m.sort()
    return sum(d) / len(d), m[int(.025 * B)], m[int(.975 * B) - 1]


def cmd_report(a):
    samples = {s["sid"]: s for s in map(json.loads, open(a.samples))}
    recs = [json.loads(l) for l in open(a.results)]
    for r in recs:
        s = samples[r["sid"]]
        r["seg"] = {"stratum": s["stratum"], "style": r["style"], "lang": s["lang"],
                    "ocr": "ocr" if s["stratum"] == "nc_ocr" else "native"}
    out = []
    P = out.append

    def block(title, rs):
        if not rs:
            return
        P(f"\n### {title}  (n={len(rs)} queries)\n")
        for lvl in ("doc", "chunk"):
            P(f"| {lvl}-level | R@1 | R@5 | R@10 | MRR | p50 ms | p95 ms |\n|---|---|---|---|---|---|---|")
            for m in MODES:
                x = metrics(rs, m, lvl); l50, l95 = lat(rs, m)
                P(f"| {m} | {x['R1']:.2f} | {x['R5']:.2f} | {x['R10']:.2f} | {x['MRR']:.3f} | {l50:.0f} | {l95:.0f} |")
            P("")
        for ma, mb in (("hybrid", "fts"), ("hybrid", "vec"), ("rerank", "hybrid"), ("rerank", "fts")):
            d, lo, hi = boot(rs, ma, mb, "doc")
            flag = "*" if lo > 0 or hi < 0 else ""
            P(f"- dMRR(doc) {ma} - {mb}: {d:+.3f} [{lo:+.3f}, {hi:+.3f}]{flag}")

    block("ALL", recs)
    for dim in ("stratum", "style", "lang", "ocr"):
        for v in sorted({r["seg"][dim] for r in recs}):
            block(f"{dim} = {v}", [r for r in recs if r["seg"][dim] == v])
    for st in sorted({r["seg"]["stratum"] for r in recs}):
        for sty in ("exact", "paraphrase"):
            block(f"stratum = {st} x style = {sty}", [r for r in recs if r["seg"]["stratum"] == st and r["seg"]["style"] == sty])
    cold = [lat(recs, m, warm=False) for m in MODES]
    P("\n### Latency, first touch (cold caches) p50/p95 ms\n")
    P("| " + " | ".join(MODES) + " |\n|" + "---|" * len(MODES))
    P("| " + " | ".join(f"{c[0]:.0f}/{c[1]:.0f}" for c in cold) + " |")
    P(f"\nrerank failures (fallback to hybrid order): {sum(1 for r in recs for p in r['passes'] if not p['rr_ok'])}")
    txt = "\n".join(out)
    if a.md:
        open(a.md, "w").write(txt)
    print(txt)


def cmd_compare(a):
    samples = {s["sid"]: s for s in map(json.loads, open(a.samples))}
    B = {r["qid"]: r for r in map(json.loads, open(a.base))}
    V = {r["qid"]: r for r in map(json.loads, open(a.variant))}
    ids = [q for q in B if q in V]
    for q in ids:
        s = samples[B[q]["sid"]]
        B[q]["src"] = s["source"]; B[q]["style"] = B[q]["style"]
    out = []; P = out.append

    def lat_tot(r, warm=True):
        p = r["passes"][1 if warm else 0]
        return p["t_emb"] + p["t_vec"] + p["t_fts"] + p["t_rr"]

    def block(title, qs):
        if not qs:
            return
        P(f"\n### {title}  (n={len(qs)})\n")
        P("| mode | level | base R@1/5/10 MRR | %s R@1/5/10 MRR | dMRR [95%% CI] | lat p50/p95 base -> %s ms |\n|---|---|---|---|---|---|" % (a.name, a.name))
        for mode in ("fts", "hybrid", "rerank"):
            for lvl in ("doc", "chunk"):
                i = 0 if lvl == "doc" else 1
                rb = [B[q] for q in qs]; rv = [V[q] for q in qs]
                mb = metrics(rb, mode, lvl); mv = metrics(rv, mode, lvl)
                d = [rr_of(V[q]["ranks"][mode][i]) - rr_of(B[q]["ranks"][mode][i]) for q in qs]
                rnd = random.Random(1)
                m = sorted(sum(d[rnd.randrange(len(d))] for _ in d) / len(d) for _ in range(2000))
                lo, hi = m[int(.025 * 2000)], m[int(.975 * 2000) - 1]
                flag = "*" if lo > 0 or hi < 0 else ""
                l = ""
                if mode == "rerank" and lvl == "doc":
                    lb = [lat_tot(r) * 1000 for r in rb]; lv = [lat_tot(r) * 1000 for r in rv]
                    l = f"{pct(lb,.5):.0f}/{pct(lb,.95):.0f} -> {pct(lv,.5):.0f}/{pct(lv,.95):.0f}"
                P(f"| {mode} | {lvl} | {mb['R1']:.2f}/{mb['R5']:.2f}/{mb['R10']:.2f} {mb['MRR']:.3f} | "
                  f"{mv['R1']:.2f}/{mv['R5']:.2f}/{mv['R10']:.2f} {mv['MRR']:.3f} | {sum(d)/len(d):+.3f} [{lo:+.3f}, {hi:+.3f}]{flag} | {l} |")
        nb = sum(1 for q in qs if B[q]["n"]["fts"] == 0); nv = sum(1 for q in qs if V[q]["n"]["fts"] == 0)
        P(f"\nqueries with zero FTS rows: base {nb}, {a.name} {nv}; mean rerank pool: {sum(V[q].get('pool',0) for q in qs)/len(qs):.1f}")

    block("ALL", ids)
    for sty in ("exact", "paraphrase"):
        block(f"style = {sty}", [q for q in ids if B[q]["style"] == sty])
    for src in sorted({B[q]["src"] for q in ids}):
        block(f"source = {src}", [q for q in ids if B[q]["src"] == src])
    txt = "\n".join(out)
    print(txt)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample"); s.add_argument("--out", required=True)
    s.add_argument("--pct", type=float, default=3.0); s.add_argument("--seed", type=int, default=20261202)
    g = sub.add_parser("gen"); g.add_argument("--samples", required=True); g.add_argument("--out", required=True)
    g.add_argument("--model", default="local-nothink"); g.add_argument("--base-url")
    r = sub.add_parser("run"); r.add_argument("--samples", required=True); r.add_argument("--queries", required=True)
    r.add_argument("--out", required=True); r.add_argument("--limit", type=int, default=10)
    r.add_argument("--server"); r.add_argument("--set", action="append", default=[])
    c = sub.add_parser("compare"); c.add_argument("--samples", required=True)
    c.add_argument("--base", required=True); c.add_argument("--variant", required=True); c.add_argument("--name", default="variant")
    p = sub.add_parser("report"); p.add_argument("--samples", required=True); p.add_argument("--queries")
    p.add_argument("--results", required=True); p.add_argument("--md")
    a = ap.parse_args()
    {"sample": cmd_sample, "gen": cmd_gen, "run": cmd_run, "report": cmd_report, "compare": cmd_compare}[a.cmd](a)


if __name__ == "__main__":
    main()
