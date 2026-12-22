#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Cost of brain-assist's history-store access pattern on a given storage (WAL, one connection per operation).

  docker run --rm --network none -v <dir>:/db --entrypoint python <brain-assist image> /bench/sqlite_pattern.py /db [N]
Per operation, like assist/history/store.py: connect, PRAGMA foreign_keys=ON, `with c:` (commit) around
SELECT + INSERT + UPDATE, close. Also the same N operations on ONE persistent connection (the Python fix).
Prints p50/p95 ms per operation for both. The DB file is deleted at the end.
"""
import json, os, sqlite3, sys, time

d = sys.argv[1]; n = int(sys.argv[2]) if len(sys.argv) > 2 else 300
path = os.path.join(d, "bench_history.sqlite")


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


c = sqlite3.connect(path); c.execute("PRAGMA journal_mode=WAL")
c.execute("CREATE TABLE IF NOT EXISTS conv (id TEXT PRIMARY KEY, next_seq INT, n INT, updated REAL)")
c.execute("CREATE TABLE IF NOT EXISTS msg (id TEXT PRIMARY KEY, cid TEXT, seq INT, content TEXT, meta TEXT, ts REAL)")
c.execute("INSERT OR IGNORE INTO conv VALUES ('c1', 0, 0, 0)"); c.commit(); c.close()


def op(conn, i):
    with conn:
        s = conn.execute("SELECT next_seq FROM conv WHERE id='c1'").fetchone()[0]
        conn.execute("INSERT INTO msg VALUES (?,?,?,?,?,?)", (f"m{i}-{time.time_ns()}", "c1", s, "x" * 400, "{}" * 200, time.time()))
        conn.execute("UPDATE conv SET next_seq=?, n=n+1, updated=? WHERE id='c1'", (s + 1, time.time()))


per_op = []
for i in range(n):
    t = time.perf_counter()
    conn = sqlite3.connect(path, timeout=10); conn.execute("PRAGMA foreign_keys=ON")
    op(conn, i); conn.close()
    per_op.append((time.perf_counter() - t) * 1000)
pers = []
conn = sqlite3.connect(path, timeout=10); conn.execute("PRAGMA foreign_keys=ON")
for i in range(n):
    t = time.perf_counter(); op(conn, n + i); pers.append((time.perf_counter() - t) * 1000)
conn.close()
for s in ("", "-wal", "-shm"):
    try:
        os.remove(path + s)
    except OSError:
        pass
print(json.dumps({"storage": os.environ.get("LABEL", d), "n": n,
                  "connect_per_op": {"p50": pct(per_op, 50), "p95": pct(per_op, 95), "p99": pct(per_op, 99)},
                  "persistent_conn": {"p50": pct(pers, 50), "p95": pct(pers, 95), "p99": pct(pers, 99)}}))
