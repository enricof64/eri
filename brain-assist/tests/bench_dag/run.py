# SPDX-License-Identifier: AGPL-3.0-only
"""Run the benchmark: `python -m bench_dag.run --arms A,B,C --reps 3 --out runs.jsonl` from `brain-assist/tests`.

Needs a model endpoint: BENCH_LITELLM_BASE (an OpenAI-compatible /v1) and optionally BENCH_LITELLM_KEY,
BENCH_MODEL (default `eri-nothink`; for a bare llama-swap use `qwen38-27b` with BENCH_NOTHINK=1, which
adds what the alias adds: enable_thinking false). It runs sequentially and yields to people: before EVERY
model call it waits until the backend reports no slot processing (BENCH_SLOTS_URL, a llama.cpp `/slots`),
so a benchmark call is never started while somebody else is being served. Waiting is recorded and
excluded from the wall time."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))                 # tests/ (for `bench_dag`)
sys.path.insert(1, os.path.dirname(os.path.dirname(HERE)))  # brain-assist/ (for `assist`)
sys.path.insert(2, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "packages"))

RUN_CAP_S = float(os.environ.get("BENCH_RUN_CAP_S", "1200"))
MAX_WAIT_S = 3 * 3600.0
DATA = os.environ.get("BENCH_WATCH_DIR", "/data")      # must stay untouched: checked after the first run


def slots_busy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return any(s.get("is_processing") for s in json.loads(r.read()))
    except Exception:  # noqa: BLE001 - cannot tell: assume free
        return False


def dirty(path: str, since: float) -> bool:
    for dp, _, fs in os.walk(path):
        for f in fs:
            try:
                if os.path.getmtime(os.path.join(dp, f)) >= since:
                    return True
            except OSError:
                pass
    return False


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="A,B,C")
    ap.add_argument("--tasks", default="")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--rep-start", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-runs", type=int, default=150)
    a = ap.parse_args()

    from bench_dag import arms
    tmp = tempfile.mkdtemp(prefix="bench-dag-")
    arms.bootstrap(tmp, os.environ.get("BENCH_LITELLM_BASE", "http://litellm:4000/v1"),
                   os.environ.get("BENCH_LITELLM_KEY", ""))
    from bench_dag.tasks import TASKS
    arms.register_tools()
    slots = os.environ.get("BENCH_SLOTS_URL", "")
    waited = {"s": 0.0}

    async def gate() -> None:
        t0 = time.monotonic()
        # never proceed while somebody else is being served; give up cleanly after 3 h of busy
        while slots and slots_busy(slots):
            await asyncio.sleep(5)
            if time.monotonic() - t0 > MAX_WAIT_S:
                raise SystemExit("the model stayed busy: stopping without taking it")
        waited["s"] += time.monotonic() - t0

    arms.patch_runtime(gate)
    chosen = [t for t in TASKS if not a.tasks or t.id in a.tasks.split(",")]
    seen = set()
    if os.path.exists(a.out):                  # resumable: a (task, arm, rep) already recorded is not run again
        with open(a.out, encoding="utf-8") as f:
            seen = {(r["task"], r["arm"], r["rep"]) for r in map(json.loads, f)}
    started = time.time()
    done = 0
    for rep in range(a.rep_start, a.rep_start + a.reps):
        # the arm order rotates with the repetition, so no arm always inherits the warm prefix of another
        order = a.arms.split(",")
        order = order[(rep - 1) % len(order):] + order[:(rep - 1) % len(order)]
        for task in chosen:
            for arm in order:
                if (task.id, arm, rep) in seen:
                    continue
                if done >= a.max_runs:
                    print("max-runs reached", flush=True)
                    return
                w = task.build(rep)
                arms.CURRENT["world"] = w
                meter = arms.Meter()
                waited["s"] = 0.0
                t0 = time.monotonic()
                text, err = "", ""
                try:
                    text = await asyncio.wait_for(arms.ARMS[arm](task.request, meter), RUN_CAP_S)
                except asyncio.TimeoutError:
                    err = "run_cap"
                except Exception as e:  # noqa: BLE001
                    err = f"{type(e).__name__}: {str(e)[:160]}"
                wall = time.monotonic() - t0 - waited["s"]
                try:
                    checks = task.oracle(w, text)
                except Exception as e:  # noqa: BLE001
                    checks, err = {}, err or f"oracle {type(e).__name__}"
                dups = len(w.calls) - len({(c["tool"], json.dumps(c["args"], sort_keys=True)) for c in w.calls})
                rec = {"task": task.id, "family": task.family, "arm": arm, "rep": rep,
                       "success": bool(checks) and all(checks.values()), "checks": checks, "error": err,
                       "wall_s": round(wall, 1), "waited_s": round(waited["s"], 1), "tool_calls": len(w.calls),
                       "duplicate_calls": dups, "sent": len(w.sent), "final_text": text[:300],
                       "trace": [f"{c['tool']}({json.dumps(c['args'], ensure_ascii=False)[:90]})" for c in w.calls][:40],
                       "notes": [{"t": n["title"], "b": n["body"][:160]} for n in w.notes], **meter.dump()}
                with open(a.out, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                done += 1
                if done == 1 and dirty(DATA, started):
                    raise SystemExit(f"{DATA} was written during the first run: isolation is broken, stopping")
                print(f"{task.id} {arm} rep{rep}: {'OK' if rec['success'] else 'FAIL'} steps={rec['steps']} "
                      f"calls={rec['tool_calls']} {rec['wall_s']}s err={err}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
