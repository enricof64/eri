#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Production latency per route from Caddy JSON access logs (read only).

Usage: nice python3 caddy_latency.py [--hosts app.example.org,brain.example.org] [--days 10] [--min 20] [--json out.json]

Reads access.log + rotated access-*.log.gz, keeps the hosts given, normalises the path
(numbers, uuids, hex ids -> {id}; query string dropped), and prints count, p50, p95, p99 and
max of Caddy's `duration` (time from request received to response written by Caddy: upstream
work + upstream network + Caddy; for streamed responses it is the whole stream).
"""
import argparse, glob, gzip, json, os, re, sys, time

LOGDIR = os.environ.get("BENCH_CADDY_LOGDIR", "/var/log/caddy")
ID = re.compile(r"/(?:[0-9a-f]{8}-[0-9a-f-]{27,}|[0-9a-f]{16,}|\d+|[A-Za-z0-9_-]{22,})(?=/|$)")


def pct(xs, p):
    if not xs:
        return float("nan")
    xs = sorted(xs)
    k = (len(xs) - 1) * p / 100
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def files(days):
    cut = time.time() - days * 86400
    out = [p for p in glob.glob(os.path.join(LOGDIR, "access-*.log.gz")) if os.path.getmtime(p) >= cut]
    return sorted(out) + [os.path.join(LOGDIR, "access.log")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", default=os.environ.get("BENCH_CADDY_HOST", "app.example.org"))
    ap.add_argument("--days", type=float, default=10)
    ap.add_argument("--min", type=int, default=20)
    ap.add_argument("--status", default="2", help="status prefix to keep (2 = 2xx)")
    ap.add_argument("--json")
    a = ap.parse_args()
    hosts = set(a.hosts.split(","))
    cut = time.time() - a.days * 86400
    by = {}
    for path in files(a.days):
        op = gzip.open if path.endswith(".gz") else open
        with op(path, "rt", errors="replace") as fh:
            for line in fh:
                if '"handled request"' not in line:
                    continue
                try:
                    d = json.loads(line)
                    r = d["request"]
                except Exception:
                    continue
                if r.get("host", "").split(":")[0] not in hosts or d.get("ts", 0) < cut:
                    continue
                if not str(d.get("status", "")).startswith(a.status):
                    continue
                uri = r.get("uri", "").split("?")[0]
                key = f'{r["method"]} {r["host"].split(":")[0]}{ID.sub("/{id}", uri)}'
                by.setdefault(key, []).append(d.get("duration", 0) * 1000)
    rows = []
    for k, v in by.items():
        if len(v) >= a.min:
            rows.append((k, len(v), pct(v, 50), pct(v, 95), pct(v, 99), max(v)))
    rows.sort(key=lambda r: -r[1])
    print(f"{'route':70s} {'n':>6s} {'p50ms':>8s} {'p95ms':>8s} {'p99ms':>8s} {'maxms':>9s}")
    for r in rows:
        print(f"{r[0][:70]:70s} {r[1]:6d} {r[2]:8.1f} {r[3]:8.1f} {r[4]:8.1f} {r[5]:9.0f}")
    if a.json:
        json.dump([dict(route=r[0], n=r[1], p50=r[2], p95=r[3], p99=r[4], max=r[5]) for r in rows], open(a.json, "w"), indent=1)


if __name__ == "__main__":
    sys.exit(main())
