#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Sequential GET latency per route, keep-alive connection (like the app's HTTP client).

Usage: BENCH_TOKEN=... python3 http_bench.py BASE_URL ROUTES_FILE [N] [--label x] [--host-header h] [--rps 4]
  --rps caps the request rate (default 4/s). brain-assist rate-limits PER PERSON (600/min, ratelimit.py):
  a token of a real person shares that budget with their phone, so never go near it.
  ROUTES_FILE: one path per line ('#' comments). ONLY read-only GETs belong there.
Prints JSON {route: {n, status, p50, p95, p99, max, bytes}} plus load average at start/end.
Stdlib only, so it runs on the host or inside any ERI image (python3).
"""
import http.client, json, os, ssl, sys, time
from urllib.parse import urlsplit


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 2)


def loadavg():
    try:
        return open("/proc/loadavg").read().split()[:3]
    except OSError:
        return None


def conn_for(u):
    if u.scheme == "https":
        return http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=60, context=ssl.create_default_context())
    return http.client.HTTPConnection(u.hostname, u.port or 80, timeout=60)


def main():
    base, rfile = sys.argv[1].rstrip("/"), sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 30
    label = sys.argv[sys.argv.index("--label") + 1] if "--label" in sys.argv else base
    routes = [l.strip() for l in open(rfile) if l.strip() and not l.startswith("#")]
    u = urlsplit(base)
    hdr = {"Authorization": f"Bearer {os.environ.get('BENCH_TOKEN', '')}", "Accept": "application/json",
           "User-Agent": "rust-bench"}
    if "--host-header" in sys.argv:
        hdr["Host"] = sys.argv[sys.argv.index("--host-header") + 1]
    rps = float(sys.argv[sys.argv.index("--rps") + 1]) if "--rps" in sys.argv else 4.0
    c = conn_for(u)
    c.request("GET", u.path + "/health", headers=hdr); c.getresponse().read()   # open + warm the connection
    out = {"label": label, "load_start": loadavg(), "n": n, "routes": {}}
    for i in range(n):                       # interleave routes so a load spike hits all of them alike
        for r in routes:
            time.sleep(1.0 / rps)
            t = time.perf_counter()
            try:
                c.request("GET", u.path + r, headers=hdr)
                resp = c.getresponse(); body = resp.read(); st = resp.status
            except (http.client.HTTPException, OSError):
                c.close(); c = conn_for(u); st, body = 0, b""
            ms = (time.perf_counter() - t) * 1000
            d = out["routes"].setdefault(r, {"ms": [], "status": {}, "bytes": 0})
            if st != 429:
                d["ms"].append(ms)
            d["status"][st] = d["status"].get(st, 0) + 1; d["bytes"] = len(body)
    for r, d in out["routes"].items():
        v = d.pop("ms") or [0.0]
        d.update(p50=pct(v, 50), p95=pct(v, 95), p99=pct(v, 99), max=round(max(v), 1))
    out["load_end"] = loadavg()
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
