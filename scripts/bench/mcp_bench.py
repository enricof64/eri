#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Latency of an MCP server over streamable-http (read-only tools only).

Usage: MCP_TOKEN=... python3 mcp_bench.py URL [N] [--calls tool:jsonargs,...]
Default calls are read-only Brain tools. Prints p50/p95/p99 per operation, never tool output
(only response size). Each round = initialize + notifications/initialized + tools/list + calls,
so `initialize` measures a cold MCP session (what a client pays at connect).
"""
import json, os, sys, time, urllib.request

DEFAULT_CALLS = [("count_documents", {}), ("search_memories", {"query": "preferenze caffe", "limit": 5}),
                 ("search_documents", {"query": "fattura", "limit": 5})]


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 1)


def post(url, body, tok, sid=None):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
         "Authorization": f"Bearer {tok}"}
    if sid:
        h["Mcp-Session-Id"] = sid
    t = time.perf_counter()
    rq = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h, method="POST")
    with urllib.request.urlopen(rq, timeout=120) as r:
        data = r.read()
        sid = r.headers.get("Mcp-Session-Id") or sid
    return (time.perf_counter() - t) * 1000, sid, data


def main():
    url = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 10
    calls = DEFAULT_CALLS
    if "--calls" in sys.argv:
        spec = sys.argv[sys.argv.index("--calls") + 1]
        calls = [(c.split(":", 1)[0], json.loads(c.split(":", 1)[1]) if ":" in c else {}) for c in spec.split(";")]
    tok = os.environ["MCP_TOKEN"]
    res = {}
    sizes = {}
    for i in range(n):
        ms, sid, _ = post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "rust-bench", "version": "0"}}}, tok)
        res.setdefault("initialize", []).append(ms)
        try:
            post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, tok, sid)
        except Exception:  # noqa: BLE001  (202 with empty body on some servers)
            pass
        ms, _, d = post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, tok, sid)
        res.setdefault("tools/list", []).append(ms); sizes["tools/list"] = len(d)
        for j, (name, args) in enumerate(calls):
            ms, _, d = post(url, {"jsonrpc": "2.0", "id": 10 + j, "method": "tools/call",
                                  "params": {"name": name, "arguments": args}}, tok, sid)
            res.setdefault(name, []).append(ms); sizes[name] = len(d)
    out = {k: {"n": len(v), "p50": pct(v, 50), "p95": pct(v, 95), "p99": pct(v, 99), "bytes": sizes.get(k)} for k, v in res.items()}
    print(json.dumps({"url": url.split("//")[-1].split("/")[0], "ops": out}, indent=1))


if __name__ == "__main__":
    main()
