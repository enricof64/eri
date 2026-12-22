#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Are the slow tails of the app's light GETs caused by chat turns running in the same process?

Usage: python3 tail_vs_turns.py [--days 10]
Joins the Caddy access log (assist host, GET 2xx, light routes) with the turn windows of brain-assist
history ([created_at - total_ms, created_at] of every recorded assistant turn), and compares latency
of requests that arrived INSIDE a turn window with those OUTSIDE. Read only (copies the sqlite).
If inside >> outside, the tail is event-loop / GIL contention in one Python process (a design issue
a Rust gateway or a separate worker would remove), not network or DB.
"""
import bisect, gzip, glob, json, os, shutil, sqlite3, sys, tempfile, time

CADDY_LOGDIR = os.environ.get("BENCH_CADDY_LOGDIR", "/var/log/caddy"); HOST = os.environ.get("BENCH_CADDY_HOST", "app.example.org")
LIGHT = ("/v1/app/chat/prefs", "/v1/app/image-models", "/v1/models/registry", "/v1/history/categories",
         "/v1/app/settings", "/v1/news/prefs", "/v1/proactive/prefs", "/v1/app/notifications", "/v1/history",
         "/v1/me", "/v1/messaging/bridge-status", "/v1/gifs/status")


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 1)


def main():
    days = float(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 10
    since = time.time() - days * 86400
    tmp = tempfile.mkdtemp(); db = os.environ["BENCH_ASSIST_DB"]
    for s in ("", "-wal", "-shm"):
        if os.path.exists(db + s):
            shutil.copy2(db + s, os.path.join(tmp, "h" + s))
    c = sqlite3.connect(os.path.join(tmp, "h"))
    wins = []
    for meta, ts in c.execute("SELECT meta, created_at FROM messages WHERE role='assistant' AND created_at>=? "
                              "AND meta LIKE '%total_ms%'", (since,)):
        tr = (json.loads(meta) or {}).get("trace") or {}
        if tr.get("total_ms"):
            wins.append((ts - tr["total_ms"] / 1000, ts))
    shutil.rmtree(tmp, ignore_errors=True)
    wins.sort(); starts = [w[0] for w in wins]
    inside, outside = [], []
    files = sorted(glob.glob(CADDY_LOGDIR + "/access-*.log.gz")) + [CADDY_LOGDIR + "/access.log"]
    for p in files:
        if os.path.getmtime(p) < since:
            continue
        with (gzip.open if p.endswith(".gz") else open)(p, "rt", errors="replace") as fh:
            for line in fh:
                if HOST not in line or '"GET"' not in line:
                    continue
                try:
                    d = json.loads(line); r = d["request"]
                except Exception:
                    continue
                if r.get("host") != HOST or r["uri"].split("?")[0] not in LIGHT or d.get("status") != 200:
                    continue
                ts, ms = d["ts"], d["duration"] * 1000
                i = bisect.bisect_right(starts, ts) - 1
                hit = any(wins[j][0] <= ts <= wins[j][1] for j in range(max(0, i - 5), i + 1))
                (inside if hit else outside).append(ms)
    print(json.dumps({"turn_windows": len(wins), "inside": {"n": len(inside), "p50": pct(inside, 50), "p95": pct(inside, 95), "p99": pct(inside, 99)},
                      "outside": {"n": len(outside), "p50": pct(outside, 50), "p95": pct(outside, 95), "p99": pct(outside, 99)}}, indent=1))


if __name__ == "__main__":
    main()
