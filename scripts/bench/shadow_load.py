#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Scenario benchmark against the SHADOW essential stack (project eribench), from inside its internal network.

  bash shadow/shadow_up.sh up
  docker compose -p eribench ... --profile bench run --rm bench /bench/shadow_load.py [ROUNDS] > results/x.json
(`make_bench.sh shadow` does both.)

Every scenario talks to the real ERI code with a model STUB behind it (0 ms by default), so what is measured is
ERI's own time: framework, auth, JSON, DB, orchestration. Scenarios (sequential, keep-alive per host):
  api_health      GET  eri-brain-api:8050/health                  (framework floor, no auth)
  rag_search      POST eri-rag-api:8771/v1/search                 (auth + embed stub + pgvector + FTS + RRF)
  mem_search      POST eri-brain-api:8050/v1/memories/search/      (mem0 path, embed stub)
  mcp_list        MCP  eri-mcp:8766/mcp tools/list                (FastMCP + auth, no backend)
  mcp_search      MCP  tools/call search_documents                (MCP -> rag)
  rag_search_corpus / mcp_search_corpus   the same two, with words of the synthetic corpus (seed_corpus.py)
  app_settings    GET  brain-assist:8000/v1/app/settings          (gateway: auth + small JSON)
  app_history     GET  brain-assist:8000/v1/history               (gateway + sqlite)
  chat_turn       POST brain-assist:8000/v1/chat/completions      (whole non-LLM chat path, stub answers at once)
  ingest_doc      POST eri-rag-api:8771/v1/ingest  (~8 KB text)   (chunk + embed stub + insert)
Output: JSON {scenario: {n, ok, p50, p95, p99, max}}, load average, rounds.
"""
import http.client, json, os, sys, time

TOK_ADMIN = os.environ["BRAIN_ADMIN_TOKEN"]
TOK_REST = os.environ["BRAIN_REST_TOKEN"]
USER = os.environ.get("BRAIN_DEFAULT_USER", "bench")
CONNS = {}


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 2)


def req(host, port, method, path, body=None, tok=None, extra=None):
    key = (host, port)
    c = CONNS.get(key) or http.client.HTTPConnection(host, port, timeout=120)
    CONNS[key] = c
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    h.update(extra or {})
    data = json.dumps(body).encode() if body is not None else None
    t = time.perf_counter()
    try:
        c.request(method, path, body=data, headers=h)
        r = c.getresponse(); out = r.read(); st = r.status; hdr = dict(r.getheaders())
        if r.getheader("Connection", "").lower() == "close":
            c.close(); CONNS.pop(key, None)
    except (http.client.HTTPException, OSError):
        c.close(); CONNS.pop(key, None); st, out, hdr = 0, b"", {}
    return (time.perf_counter() - t) * 1000, st, out, hdr


def mint_token():
    _, st, out, _ = req("eri-brain-api", 8050, "POST", "/v1/mcp-tokens/", {"name": f"bench{int(time.time())}", "expires_days": 1},
                         TOK_REST, {"X-Admin-Token": TOK_ADMIN})
    d = json.loads(out or b"{}")
    return d.get("token") or d.get("secret") or d.get("value"), st


DOC = ("Questo e' un documento di prova per il banco di misura. " * 8 + "\n") * 18   # ~8 KB  prompt-lang:allow


def main():
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    tok, st = mint_token()
    res, meta = {}, {"mint_status": st, "load_start": open("/proc/loadavg").read().split()[:3]}

    def rec(name, ms, ok):
        d = res.setdefault(name, {"ms": [], "ok": 0, "err": {}})
        d["ms"].append(ms)
        if ok is True:
            d["ok"] += 1
        else:
            d["err"][str(ok)] = d["err"].get(str(ok), 0) + 1

    # seed: some documents so search has something to rank
    for i in range(5):
        ms, st, _, _ = req("eri-rag-api", 8771, "POST", "/v1/ingest", {"text": DOC + f" numero {i}", "source": "bench",
                           "title": f"doc {i}", "doc_id": f"bench/seed-{i}", "user_id": USER}, TOK_REST)
    # MCP session
    sid = None
    if tok:
        _, st, _, hdr = req("eri-mcp", 8766, "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "rust-bench", "version": "0"}}}, tok)
        sid = hdr.get("mcp-session-id") or hdr.get("Mcp-Session-Id")
        req("eri-mcp", 8766, "POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, tok, {"Mcp-Session-Id": sid or ""})
    qs = ["documento di prova", "banco di misura", "numero 3", "prova", "misura documento"]
    # words that exist in the synthetic corpus of seed_corpus.py (IT/FR): they hit the FTS branches and rank real rows.
    # NEW scenario names (rag_search_corpus, mcp_search_corpus): the old ones keep their meaning for continuity.
    cqs = ["contratto di affitto", "fattura", "facture du mois dernier", "assicurazione auto", "taxe fonciere", "Alice Martin"]
    for i in range(rounds):
        q = qs[i % len(qs)]
        ms, st, _, _ = req("eri-brain-api", 8050, "GET", "/health"); rec("api_health", ms, st == 200 or st)
        ms, st, _, _ = req("eri-rag-api", 8771, "POST", "/v1/search", {"query": q, "user_id": USER, "limit": 8}, TOK_REST); rec("rag_search", ms, st == 200 or st)
        ms, st, _, _ = req("eri-brain-api", 8050, "POST", "/v1/memories/search/", {"query": q, "user_id": USER, "limit": 5}, TOK_REST); rec("mem_search", ms, st == 200 or st)
        if tok and sid:
            ms, st, _, _ = req("eri-mcp", 8766, "POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, tok, {"Mcp-Session-Id": sid}); rec("mcp_list", ms, st == 200 or st)
            ms, st, _, _ = req("eri-mcp", 8766, "POST", "/mcp", {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "search_documents", "arguments": {"query": q, "limit": 5}}}, tok, {"Mcp-Session-Id": sid}); rec("mcp_search", ms, st == 200 or st)
        if tok:
            ms, st, _, _ = req("brain-assist", 8000, "GET", "/v1/app/settings", None, tok); rec("app_settings", ms, st == 200 or st)
            ms, st, _, _ = req("brain-assist", 8000, "GET", "/v1/history", None, tok); rec("app_history", ms, st == 200 or st)
            ms, st, out, _ = req("brain-assist", 8000, "POST", "/v1/chat/completions", {"model": "eri", "stream": False,
                                 "messages": [{"role": "user", "content": f"ciao, prova {i}"}]}, tok); rec("chat_turn", ms, st == 200 or st)
        ms, st, _, _ = req("eri-rag-api", 8771, "POST", "/v1/ingest", {"text": DOC + f" giro {i}", "source": "bench",
                           "title": f"giro {i}", "doc_id": f"bench/run-{i}", "user_id": USER}, TOK_REST); rec("ingest_doc", ms, st == 200 or st)
        ms, st, _, _ = req("eri-rag-api", 8771, "POST", "/v1/search", {"query": cqs[i % len(cqs)], "user_id": USER, "limit": 8}, TOK_REST); rec("rag_search_corpus", ms, st == 200 or st)
        if tok and sid:
            ms, st, _, _ = req("eri-mcp", 8766, "POST", "/mcp", {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
                "name": "search_documents", "arguments": {"query": cqs[i % len(cqs)], "limit": 5}}}, tok, {"Mcp-Session-Id": sid}); rec("mcp_search_corpus", ms, st == 200 or st)
    out = {}
    for k, d in res.items():
        out[k] = {"n": len(d["ms"]), "ok": d["ok"], "err": d["err"], "p50": pct(d["ms"], 50), "p95": pct(d["ms"], 95),
                  "p99": pct(d["ms"], 99), "max": round(max(d["ms"]), 1)}
    meta["load_end"] = open("/proc/loadavg").read().split()[:3]
    meta["requests"] = sum(len(d["ms"]) for d in res.values())
    print(json.dumps({"meta": meta, "scenarios": out}, indent=1))


if __name__ == "__main__":
    main()
