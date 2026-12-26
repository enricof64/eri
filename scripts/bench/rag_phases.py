#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Phase-by-phase timing of eri-rag-api /v1/search, using the service's OWN code (read only).

Runs inside a throw-away container of the SAME image, sharing the live container's network
namespace (so it reaches Postgres/LiteLLM/llama-swap with the same names) - the live process is
not touched:

  docker run --rm -i --network container:eri-rag-api --env-file <600 env file> \
      -v $PWD:/bench:ro --entrypoint python <eri-rag-api image> /bench/rag_phases.py [N]

It re-runs the body of server.search() with timers (same SQL, same RRF, same rerank call),
only for the default user scope, and prints ONLY numbers (hit counts, ms), never document text.
Phases: pydantic (request validation) | embed (LiteLLM -> llama-swap bge-m3) | embed_direct
(llama-swap without LiteLLM: the difference is LiteLLM's proxy cost) | connect (psycopg2.connect +
register_vector: a NEW connection per request, as the service does) | vec (pgvector query+fetch) |
fts (2x tsvector query+fetch) | rrf (Python fusion) | rerank (HTTP to the cross-encoder) |
serialize (result dicts + json.dumps) | e2e (HTTP POST to the live service on 127.0.0.1:8771).
"""
import json, os, sys, time, urllib.request

sys.path.insert(0, "/app")
t_imp = time.perf_counter()
import server  # noqa: E402
import psycopg2.extras  # noqa: E402
import requests  # noqa: E402
IMPORT_MS = (time.perf_counter() - t_imp) * 1000


def rss():
    out = {}
    for line in open("/proc/self/status"):
        if line.startswith(("RssAnon", "RssFile", "VmRSS")):
            k, v = line.split(":"); out[k] = int(v.split()[0]) // 1024
    return out


QUERIES = ["fattura", "contratto di affitto", "assicurazione auto", "bolletta luce", "dichiarazione dei redditi",
           "garanzia lavatrice", "visita medica", "mutuo casa", "ricevuta pagamento", "manuale istruzioni",
           "impots", "facture electricite", "abbonamento telefono", "scadenza", "condominio",
           "codice fiscale", "passaporto", "tagliando", "preventivo", "bonifico"]


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 2)


def one(q, user, limit=8):
    T = {}
    t = time.perf_counter(); req = server.SearchRequest(query=q, user_id=user, limit=limit); T["pydantic"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter(); emb = server.embed(q); T["embed"] = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    r = requests.post(os.environ.get("BENCH_EMBED_DIRECT", "http://llama-swap:8080/v1/embeddings"),
                      json={"model": os.environ.get("BENCH_EMBED_DIRECT_MODEL", "bge-m3"), "input": [q]}, timeout=60)
    T["embed_direct"] = (time.perf_counter() - t) * 1000 if r.ok else None
    t = time.perf_counter(); conn = server.get_conn(); T["connect"] = (time.perf_counter() - t) * 1000
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        where, params = "payload->>'user_id' = ANY(%s)", [[user]]
        t = time.perf_counter()
        cur.execute(f"""SELECT id, payload, 1-(embedding <=> %s::vector) AS score FROM eri_rag WHERE {where}
                        ORDER BY embedding <=> %s::vector LIMIT %s""", [emb] + params + [emb, req.limit])
        vec = cur.fetchall(); T["vec"] = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        cur.execute(f"""SELECT id, payload, GREATEST(
                  ts_rank(to_tsvector('simple', payload->>'text'), websearch_to_tsquery('simple', %s)),
                  ts_rank(to_tsvector('italian', payload->>'text'), websearch_to_tsquery('italian', %s))) AS score
                FROM eri_rag WHERE {where}
                  AND (to_tsvector('simple', payload->>'text') @@ websearch_to_tsquery('simple', %s)
                    OR to_tsvector('italian', payload->>'text') @@ websearch_to_tsquery('italian', %s))
                ORDER BY score DESC LIMIT %s""", [q, q] + params + [q, q, req.limit])
        fts = cur.fetchall(); T["fts"] = (time.perf_counter() - t) * 1000
        cur.close()
    finally:
        conn.close()
    t = time.perf_counter()
    K, fused = 60, {}
    for rank, r in enumerate(vec):
        fused[r["id"]] = {"row": r, "rrf": 1 / (K + rank + 1), "vec_score": float(r["score"])}
    for rank, r in enumerate(fts):
        if r["id"] in fused:
            fused[r["id"]]["rrf"] += 1 / (K + rank + 1)
        else:
            fused[r["id"]] = {"row": r, "rrf": 1 / (K + rank + 1), "vec_score": None}
    merged = sorted(fused.values(), key=lambda x: x["rrf"], reverse=True)
    T["rrf"] = (time.perf_counter() - t) * 1000
    T["rerank"] = None
    if server.RERANK_URL and len(merged) > 1:
        t = time.perf_counter()
        docs = [m["row"]["payload"]["text"][:800] for m in merged[:12]]
        rr = requests.post(f"{server.RERANK_URL}{os.getenv('RERANK_PATH', '/rerank')}", timeout=30,
                           json={"model": os.getenv("RERANK_MODEL", "reranker"), "query": q, "documents": docs, "top_n": len(docs)})
        T["rerank"] = (time.perf_counter() - t) * 1000 if rr.ok else None
    t = time.perf_counter()
    body = json.dumps({"results": [{"text": m["row"]["payload"]["text"], "source": m["row"]["payload"].get("source"),
                                    "title": m["row"]["payload"].get("title"), "doc_id": m["row"]["payload"].get("doc_id"),
                                    **server._hit_position(m["row"]["payload"]), "score": m["vec_score"]} for m in merged[:limit]]})
    T["serialize"] = (time.perf_counter() - t) * 1000
    T["hits"] = (len(vec), len(fts), len(body))
    tok = os.environ.get("BRAIN_REST_TOKEN", "")
    t = time.perf_counter()
    try:
        rq = urllib.request.Request("http://127.0.0.1:8771/v1/search", method="POST",
                                    data=json.dumps({"query": q, "user_id": user, "limit": limit}).encode(),
                                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"})
        with urllib.request.urlopen(rq, timeout=60) as resp:
            resp.read(); T["e2e"] = (time.perf_counter() - t) * 1000
    except Exception as e:  # noqa: BLE001
        T["e2e"] = None; T["e2e_err"] = str(getattr(e, "code", type(e).__name__))
    return T


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else len(QUERIES)
    user = os.environ.get("BRAIN_DEFAULT_USER", "owner")
    rows = [one(QUERIES[i % len(QUERIES)], user) for i in range(n)]
    first, warm = rows[0], rows[1:]
    keys = ["pydantic", "embed", "embed_direct", "connect", "vec", "fts", "rrf", "rerank", "serialize", "e2e"]
    summ = {"import_ms": round(IMPORT_MS), "rss_after_import_mib": rss(), "n": n,
            "first_call": {k: (round(first[k], 2) if first.get(k) is not None else None) for k in keys},
            "e2e_err": [r.get("e2e_err") for r in rows if r.get("e2e_err")][:3],
            "hits_p50": [pct([r["hits"][i] for r in rows], 50) for i in range(3)]}
    for k in keys:
        v = [r[k] for r in warm if r.get(k) is not None]
        if v:
            summ[k] = {"p50": pct(v, 50), "p95": pct(v, 95), "max": round(max(v), 1)}
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
