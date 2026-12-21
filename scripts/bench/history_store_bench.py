#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Cost of the REAL history store (assist/history/store.py) for one chat turn's bookkeeping, old vs new code.

  docker run --rm --network none -v <dir>:/db -v <worktree>/brain-assist:/app2:ro -v <bench>:/bench:ro \
      --entrypoint python <brain-assist image> /bench/history_store_bench.py /app2 /db [TURNS]
Imports SqliteStore from the given code dir (so the same image measures main and a branch) and runs, per turn,
the store calls of a chat turn (recorded by history.service / memory_end / turns): turn status, the two
messages, model update, context usage, the memory episode, turn status done. The turn-tail writes go inside
`deferred()` when the store has it (as the service does). Measures the time the CALLER's thread spends
(= event loop blocked) per turn. The DB file is deleted at the end. Prints JSON.
"""
import contextlib, json, os, sys, time, uuid

code, d = sys.argv[1], sys.argv[2]
turns = int(sys.argv[3]) if len(sys.argv) > 3 else 200
sys.path.insert(0, code)
from assist.history.store import SqliteStore  # noqa: E402

path = os.path.join(d, f"hsb-{uuid.uuid4().hex[:8]}.sqlite")
st = SqliteStore(path)


def later(what):
    cm = getattr(st, "deferred", None)
    return cm(what) if cm else contextlib.nullcontext()


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


conv = st.create_conversation("bench", "api")
cid = conv["id"]
st.execute("CREATE TABLE IF NOT EXISTS memory_episodes_probe (x INT)")  # warm the connection / migrations
per_turn = []
parent = None
for i in range(turns):
    t0 = time.perf_counter()
    with later("turn status"):
        st.set_turn_status(cid, "bench", f"t{i}", "streaming")
    st.get_conversation(cid)
    um = st.add_message(cid, "user", f"ciao, prova {i}", parent, channel="api", meta={"turn_id": f"t{i}"})
    am = st.add_message(cid, "assistant", "risposta fissa dello stub " * 4, um["id"], channel="api", meta={"timings": {}})
    st.update_conversation(cid, {"model": "stub"})
    if st.get_conversation(cid) is not None:
        with later("usage"):
            st.set_context_usage(cid, {"used": 100 + i, "window": 32768})
    now = time.time()
    with later("episode"):
        st.execute("UPDATE memory_episodes SET last=?, session_id=? WHERE id=(SELECT id FROM memory_episodes "
                   "WHERE conversation_id=? AND status='open' ORDER BY created DESC LIMIT 1)", (now, "s", cid))
        st.execute("INSERT INTO memory_episodes (id, conversation_id, session_id, user_id, token_name, role, channel, "
                   "from_seq, created, last, status) SELECT ?,?,?,?,?,?,?,?,?,?,'open' WHERE NOT EXISTS "
                   "(SELECT 1 FROM memory_episodes WHERE conversation_id=? AND status='open')",
                   (uuid.uuid4().hex, cid, "s", "bench", "t", None, "api", um["seq"], now, now, cid))
    with later("turn status"):
        st.set_turn_status(cid, "bench", f"t{i}", "done")
    per_turn.append((time.perf_counter() - t0) * 1000)
    parent = am["id"]
t = time.perf_counter()
flush = getattr(st, "close", None)
if flush:
    flush(30)
drain_ms = (time.perf_counter() - t) * 1000
n_msgs = st.execute("SELECT count(*) AS n FROM messages")[0]["n"]
if flush:
    flush(30)
for s in ("", "-wal", "-shm"):
    with contextlib.suppress(OSError):
        os.remove(path + s)
print(json.dumps({"code": code, "storage": os.environ.get("LABEL", d), "turns": turns, "messages": n_msgs,
                  "caller_ms_per_turn": {"p50": pct(per_turn, 50), "p95": pct(per_turn, 95), "p99": pct(per_turn, 99)},
                  "drain_ms": round(drain_ms, 1)}))
